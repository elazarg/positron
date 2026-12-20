//! Guest side of the RTC timing and actuator ownership experiments.
#![no_std]
#![no_main]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{read_unaligned, read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

mod federation;

const CAPACITY: usize = 64;
const ACCEPT: u64 = 1;
const WRONG_OWNER: u64 = 2;
const BAD_SEQUENCE: u64 = 3;
const EXPIRED: u64 = 4;

#[repr(C)]
struct Entry {
    sequence: u64,
    epoch: u64,
    value: u64,
}

#[repr(C)]
struct Journal {
    epoch: u64,
    sequence: u64,
    consumed: u64,
    outcome: u64,
    entries: [Entry; CAPACITY],
}

impl Journal {
    fn commit(&mut self, epoch: u64, sequence: u64, expires: u64, value: u64, now: u64) -> u64 {
        if epoch != self.epoch {
            return WRONG_OWNER;
        }
        if self.sequence.checked_add(1) != Some(sequence) {
            return BAD_SEQUENCE;
        }
        if expires <= now {
            return EXPIRED;
        }
        let slot = (sequence - 1) as usize % CAPACITY;
        self.entries[slot] = Entry {
            sequence,
            epoch,
            value,
        };
        self.sequence = sequence;
        ACCEPT
    }
}

#[repr(C)]
struct Proposal {
    ticket: AtomicU64,
    epoch: AtomicU64,
    sequence: AtomicU64,
    expires: AtomicU64,
    value: AtomicU64,
    ready: AtomicU64,
}

fn ticks() -> u64 {
    let now;
    unsafe { asm!("rdtime {}", out(reg) now, options(nomem, nostack)) }
    now
}

fn idle() -> ! {
    loop {
        core::hint::spin_loop();
    }
}

// The operator starts this bounded planner in its own PMP cell with the proposal
// fields in registers. Release publication follows the four payload stores.
#[no_mangle]
#[link_section = ".text.planner"]
unsafe extern "C" fn _propose(
    p: &Proposal,
    ticket: u64,
    epoch: u64,
    sequence: u64,
    expires: u64,
    value: u64,
) -> ! {
    p.epoch.store(epoch, Ordering::Relaxed);
    p.sequence.store(sequence, Ordering::Relaxed);
    p.expires.store(expires, Ordering::Relaxed);
    p.value.store(value, Ordering::Relaxed);
    p.ticket.store(ticket, Ordering::Release);
    idle()
}

// Capsule payload at +128: shared mailbox, actuator journal, withhold-ack flag.
// The loader seals the full capsule with the successor image. The stable cursor
// is checked again against the protected journal before processing proposals.
#[no_mangle]
#[link_section = ".text.entry"]
unsafe extern "C" fn _commit_loop(capsule: *const u8, generation: u64) -> ! {
    let field = |offset| read_unaligned(capsule.add(offset).cast::<u64>());
    let proposal = &*(field(128) as *const Proposal);
    if generation != 0 {
        if field(16) != generation {
            idle();
        }
        if field(144) != 0 {
            proposal.ready.store(generation + 1, Ordering::Release);
            idle();
        }
        asm!("ecall", inlateout("a0") generation => _, in("a7") 0x5058_4143_4b4e_4f57_u64);
    }
    let journal = &mut *(field(136) as *mut Journal);
    if journal.epoch != field(8) || journal.sequence.checked_add(1) != Some(field(36)) {
        idle();
    }
    journal.epoch = generation;
    proposal.ready.store(generation + 1, Ordering::Release);
    loop {
        let ticket = proposal.ticket.load(Ordering::Acquire);
        if ticket == journal.consumed {
            continue;
        }
        let outcome = journal.commit(
            proposal.epoch.load(Ordering::Relaxed),
            proposal.sequence.load(Ordering::Relaxed),
            proposal.expires.load(Ordering::Relaxed),
            proposal.value.load(Ordering::Relaxed),
            ticks(),
        );
        write_volatile(&mut journal.outcome, outcome);
        core::sync::atomic::fence(Ordering::Release);
        write_volatile(&mut journal.consumed, ticket);
    }
}

#[repr(C)]
struct Clock {
    claim: *mut u32,
    rtc: *mut u32,
    period: u64,
    due: u64,
    count: u64,
    journal: *mut Journal,
    delay_sample: u64,
    samples: [[u64; 4]; CAPACITY],
}

impl Clock {
    unsafe fn now(&self) -> u64 {
        let lo = read_volatile(self.rtc);
        let hi = read_volatile(self.rtc.add(1));
        ((hi as u64) << 32) | lo as u64
    }
    unsafe fn arm(&self) {
        write_volatile(self.rtc.add(3), (self.due >> 32) as u32);
        write_volatile(self.rtc.add(2), self.due as u32);
    }
}

#[no_mangle]
unsafe extern "C" fn rtc_start(clock: &mut Clock) {
    clock.due = clock.now() + clock.period;
    write_volatile(clock.rtc.add(4), 1);
    clock.arm();
}

#[no_mangle]
unsafe extern "C" fn rtc_sample(clock: &mut Clock) {
    let irq = read_volatile(clock.claim);
    if irq == 0 {
        return;
    }
    // An already pending alarm may be delivered after the last sample.
    // Release both devices without creating an unrecordable journal entry.
    if clock.count >= CAPACITY as u64 {
        write_volatile(clock.rtc.add(7), 0);
        write_volatile(clock.claim, irq);
        return;
    }
    let arrival = clock.now();
    write_volatile(clock.rtc.add(7), 0);
    let sample = clock.count as usize;
    let journal = &mut *clock.journal;
    // The simulated sensor alternates. The control law inverts its low bit.
    let output = (clock.count & 1) ^ 1;
    if clock.count == clock.delay_sample {
        while clock.now() < clock.due + clock.period + clock.period / 4 {
            core::hint::spin_loop();
        }
    }
    let outcome = journal.commit(
        0,
        journal.sequence + 1,
        clock.due + clock.period,
        output,
        clock.now(),
    );
    let done = clock.now();
    clock.samples[sample] = [clock.due, arrival, done, outcome];
    clock.count += 1;
    if clock.count < CAPACITY as u64 {
        let periods = 1 + done.saturating_sub(clock.due) / clock.period;
        clock.due += periods * clock.period;
        clock.arm();
    }
    write_volatile(clock.claim, irq);
}

// The interrupted context only waits. s0 is its permanent configuration pointer.
global_asm!(
    ".section .text.planner",
    ".balign 4",
    ".globl _planner_start",
    "_planner_start:",
    "j _propose",
    ".section .text.reflex",
    ".balign 4",
    ".globl _rtc_idle",
    "_rtc_idle:",
    "mv s0, a0",
    "call rtc_start",
    "li t0, 512",
    "csrs sie, t0",
    "csrsi sstatus, 2",
    "1: wfi",
    "j 1b",
    ".balign 4",
    ".globl _rtc_reflex",
    "_rtc_reflex:",
    "mv a0, s0",
    "call rtc_sample",
    "sret",
);

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    idle()
}
