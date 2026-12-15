//! One pre-authorized, one-way transfer between two named nodes. The trusted
//! operator transports messages. Loss, duplication and delay are in scope.
//! The journal and the mission identity live outside rollbackable world RAM.
use super::{idle, ticks, Journal, ACCEPT};
use core::arch::{asm, global_asm};
use core::ptr::{read_unaligned, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

const WAITING: u64 = 0;
const OWNED: u64 = 1;
const RELEASED: u64 = 2;
const REFUSED: u64 = 5;

#[repr(C)]
struct Endpoint {
    // Initialized once per boot. Phase, resource epoch and commit sequence
    // survive local code replacement in the fenced I/O cell.
    mission: u64,
    node: u64,
    phase: u64,
    world: u64,
    journal: Journal,
}

#[repr(C)]
struct Mail {
    ticket: AtomicU64,
    operation: AtomicU64,
    data: [AtomicU64; 6],
    answer: [AtomicU64; 6],
    ready: AtomicU64,
    completed: AtomicU64,
    outcome: AtomicU64,
}

impl Endpoint {
    fn receipt(&self) -> [u64; 6] {
        // Mission identifies this particular simulated resource transfer.
        [
            self.mission,
            1,
            2,
            self.journal.epoch,
            self.journal.epoch + 1,
            self.journal.sequence,
        ]
    }

    fn handle(&mut self, op: u64, data: [u64; 6], mail: &Mail) -> u64 {
        match op {
            1 if self.phase == OWNED => {
                self.journal
                    .commit(data[0], data[1], data[2], data[3], ticks())
            }
            2 if self.node == 1 && (self.phase == OWNED || self.phase == RELEASED) => {
                // Retire before publishing. On retry exactly the same receipt
                // is reproduced because RELEASED can never commit again.
                self.phase = RELEASED;
                for (word, value) in mail.answer.iter().zip(self.receipt()) {
                    word.store(value, Ordering::Relaxed);
                }
                ACCEPT
            }
            3 if self.node == 2 && self.phase == WAITING => {
                let [mission, source, dest, old_epoch, new_epoch, last] = data;
                if mission != self.mission
                    || (source, dest) != (1, 2)
                    || old_epoch != self.journal.epoch
                    || old_epoch.checked_add(1) != Some(new_epoch)
                    || last == u64::MAX
                {
                    return REFUSED;
                }
                self.journal.epoch = new_epoch;
                self.journal.sequence = last;
                self.phase = OWNED;
                ACCEPT
            }
            _ => REFUSED,
        }
    }
}

global_asm!(
    ".section .text.planner",
    ".balign 4",
    ".globl _federate_start",
    "_federate_start:",
    "j federate"
);

#[no_mangle]
unsafe extern "C" fn federate(capsule: *const u8, generation: u64) -> ! {
    let field = |offset| read_unaligned(capsule.add(offset).cast::<u64>());
    if generation != 0 {
        if field(16) != generation {
            idle();
        }
        asm!("ecall", inlateout("a0") generation => _, in("a7") 0x5058_4143_4b4e_4f57_u64);
    }
    let mail = &*(field(128) as *const Mail);
    let endpoint = &mut *(field(136) as *mut Endpoint);
    if endpoint.world != field(8) || endpoint.journal.sequence.checked_add(1) != Some(field(36)) {
        idle();
    }
    endpoint.world = generation;
    mail.ready.store(generation + 1, Ordering::Release);
    loop {
        let ticket = mail.ticket.load(Ordering::Acquire);
        if ticket == endpoint.journal.consumed {
            continue;
        }
        let data = core::array::from_fn(|i| mail.data[i].load(Ordering::Relaxed));
        let result = endpoint.handle(mail.operation.load(Ordering::Relaxed), data, mail);
        write_volatile(&mut endpoint.journal.consumed, ticket);
        mail.outcome.store(result, Ordering::Relaxed);
        mail.completed.store(ticket, Ordering::Release);
    }
}
