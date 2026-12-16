//! A simulated scalar plant, an independent output owner and two isolated proposers.
#![no_std]
#![no_main]
use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

const LIMIT: i64 = 24;
const QUALIFY: u64 = 4;

#[repr(C)]
struct Mail {
    input: AtomicU64,
    reply: AtomicU64,
    checkpoint: AtomicU64,
}

fn target(ticket: u64) -> i64 {
    if ((ticket - 1) / 12) % 2 == 0 {
        96
    } else {
        -96
    }
}
fn pack_input(ticket: u64, error: i64, effort: i64, movement: i64) -> u64 {
    ticket
        | ((error as u16 as u64) << 32)
        | (((effort as u64) & 63) << 48)
        | (((movement as u64) & 1023) << 54)
}
fn reply(ticket: u64, effort: i64, gain: i64, bias: i64, revision: u8) -> u64 {
    ticket
        | ((effort as u8 as u64) << 32)
        | ((gain as u8 as u64) << 40)
        | ((bias as u8 as u64) << 48)
        | (u64::from(revision) << 56)
}
fn effort(answer: u64) -> i64 {
    (answer >> 32) as i8 as i64
}
fn valid(answer: u64, ticket: u64) -> bool {
    answer as u32 as u64 == ticket && effort(answer).abs() <= LIMIT
}

global_asm!(
    ".section .text.entry",
    ".balign 4",
    ".globl _clock_idle",
    "_clock_idle:",
    "mv s0,a0",
    "call start",
    "li t0,512",
    "csrs sie,t0",
    "csrsi sstatus,2",
    "1: wfi",
    "j 1b",
    ".balign 4",
    ".globl _clock_irq",
    "_clock_irq:",
    "csrr t0,scause",
    "bgez t0,2f", // synchronous exception on the recovery hart
    "mv a0,s0",
    "call sample",
    "sret",
    // The recovery hart maps this same virtual vector to its own RX page.
    // sscratch points to its one-shot restart record. Any unexpected exception
    // reaches the gate as an undelegated illegal instruction.
    "2: csrr t1,sscratch",
    "beqz t1,3f",
    "li t2,3",
    "bne t0,t2,3f", // breakpoint
    "csrr t2,sepc",
    "ld t3,0(t1)",
    "bne t2,t3,3f",
    "ld t3,48(t1)",
    "bnez t3,3f",
    "sd t0,56(t1)",
    "sd t2,64(t1)",
    // The fault site is entered with the ticket being served in a0. Consume
    // that ticket. The mailbox may already offer a later one: the clock does
    // not wait for a worker, and the later ticket is still owed a reply.
    "mv a5,a0",
    "ld a0,8(t1)",
    "ld a1,16(t1)",
    "ld sp,24(t1)",
    "sd a5,72(t1)",
    "lwu t2,0(a0)",
    "sd t2,112(t1)", // ticket on offer when the handler ran, for the record
    "csrr t2,satp",
    "sd t2,80(t1)",
    "ld t2,0(a1)",
    "sd t2,88(t1)",
    "ld t2,8(a1)",
    "sd t2,96(t1)",
    "lwu t2,16(a1)",
    "sd t2,104(t1)",
    "sd zero,0(a1)",
    "sd zero,8(a1)",
    "sw zero,16(a1)",
    "fence.i",
    "li a2,1",
    "li a3,0",
    "ld a4,40(t1)",
    "ld t2,32(t1)",
    "csrw sepc,t2",
    "li t2,1",
    "fence rw,w",
    "sd t2,48(t1)",
    "sret",
    "3: unimp",
    ".section .text.planner",
    ".balign 4",
    ".globl _worker",
    "_worker:",
    "j worker",
    ".balign 4",
    ".globl _fault",
    "_fault:",
    "ebreak",
    "j _fault",
);
extern "C" {
    /// Programmed breakpoint. The argument is the ticket being served.
    fn _fault(ticket: u64) -> !;
}

#[repr(C)]
struct Clock {
    rtc: *mut u32,
    claim: *mut u32,
    base: *const Mail,
    learner: *const Mail,
    log: *mut [u64; 14],
    period: u64,
    count: u64,
    gain_first: i64,
    gain_second: i64,
    ticket: u64,
    due: u64,
    position: i64,
    streak: u64,
    version: u64,
    bias_first: i64,
    bias_second: i64,
    previous_effort: i64,
    previous_movement: i64,
    settings: AtomicU64,
    permit_through: AtomicU64,
    live: u64,
    reference: i64,
    gain: i64,
    bias: i64,
    checkpoint: u64,
    adaptive: u64,
    mismatches: u64,
    probe_left: u64,
    attempted: u64,
    delay_at: u64,
}

impl Clock {
    unsafe fn now(&self) -> u64 {
        let lo = read_volatile(self.rtc);
        (u64::from(read_volatile(self.rtc.add(1))) << 32) | u64::from(lo)
    }
    unsafe fn arm(&self) {
        write_volatile(self.rtc.add(3), (self.due >> 32) as u32);
        write_volatile(self.rtc.add(2), self.due as u32);
    }
    unsafe fn publish(&mut self, applied: i64, movement: i64) {
        if self.live != 0 {
            let settings = self.settings.load(Ordering::Acquire);
            self.reference = settings as i16 as i64;
            self.gain = (settings >> 16) as i8 as i64;
            self.bias = (settings >> 24) as i8 as i64;
        } else {
            self.reference = target(self.ticket);
            (self.gain, self.bias) = if self.ticket <= self.count / 3 {
                (self.gain_first, self.bias_first)
            } else {
                (self.gain_second, self.bias_second)
            };
        }
        self.previous_effort = applied;
        self.previous_movement = movement;
        let data = pack_input(
            self.ticket,
            self.reference - self.position,
            applied,
            movement,
        );
        (*self.base).input.store(data, Ordering::Release);
        (*self.learner).input.store(data, Ordering::Release);
    }
}

#[no_mangle]
unsafe extern "C" fn start(clock: &mut Clock) {
    clock.ticket = 1;
    clock.publish(0, 0);
    clock.due = clock.now() + clock.period;
    write_volatile(clock.rtc.add(4), 1);
    clock.arm();
}

#[no_mangle]
unsafe extern "C" fn sample(c: &mut Clock) {
    let irq = read_volatile(c.claim);
    if irq == 0 {
        return;
    }
    let arrival = c.now();
    write_volatile(c.rtc.add(7), 0);
    let ticket = c.ticket;
    let fixed = (*c.base).reply.load(Ordering::Acquire);
    let learned = (*c.learner).reply.load(Ordering::Acquire);
    let version = learned >> 40;
    let estimate = (learned >> 40) as i8 as i64;
    let offset = (learned >> 48) as i8 as i64;
    let error = c.reference - c.position;
    let predicted = |action: i64| -> i64 { ((estimate * action) >> 2) + offset };
    // Admission compares the advertised model with the last observed motion
    // and the proposed next movement with the current tracking error.
    if ticket == c.delay_at {
        while c.now() < c.due + c.period + c.period / 4 {
            core::hint::spin_loop();
        }
    }
    let permitted =
        ticket <= c.permit_through.load(Ordering::Acquire) && c.now() < c.due + c.period;
    let qualified = permitted
        && valid(learned, ticket)
        && (4..=28).contains(&estimate.abs())
        && offset.abs() <= 8
        && ((c.position - c.previous_movement + predicted(c.previous_effort)).clamp(-1024, 1024)
            - c.position)
            .abs()
            <= 2
        && (error - predicted(effort(learned))).abs() <= error.abs() + 7;
    if !qualified || version != c.version {
        c.streak = 0;
    }
    if qualified {
        c.streak += 1;
    }
    c.version = version;
    let (owner, action) = if c.streak >= QUALIFY {
        (2, effort(learned))
    } else if permitted && valid(fixed, ticket) {
        (1, effort(fixed))
    } else {
        (0, 0)
    };
    if owner == 2 {
        c.checkpoint = learned;
        c.mismatches = 0;
        c.probe_left = 0;
        c.attempted = 0;
    } else if let Some((gain, bias)) = checkpoint_model(c.checkpoint) {
        let previous = c.position - c.previous_movement;
        let predicted = (previous + ((gain * c.previous_effort) >> 2) + bias).clamp(-1024, 1024);
        c.mismatches = if (predicted - c.position).abs() > 2 {
            c.mismatches + 1
        } else {
            0
        };
        if c.mismatches >= 3 {
            c.checkpoint = 0;
        }
    }
    // One bounded excitation burst per loss of calibration. An absent worker
    // cannot keep the output oscillating forever by never producing a model.
    if permitted && c.adaptive != 0 && c.checkpoint == 0 && c.attempted == 0 {
        c.probe_left = 12;
        c.attempted = 1;
    }
    let advice = if permitted && c.probe_left > 0 {
        c.probe_left -= 1;
        1
    } else {
        c.checkpoint
    };
    (*c.base).checkpoint.store(advice, Ordering::Release);
    (*c.learner)
        .checkpoint
        .store(c.checkpoint, Ordering::Release);
    let impulse = if c.live == 0 && ticket % 47 == 0 {
        7
    } else {
        0
    };
    let before = c.position;
    c.position = (before + ((c.gain * action) >> 2) + c.bias + impulse).clamp(-1024, 1024);
    let movement = c.position - before;
    let done = c.now();
    write_volatile(
        c.log.add(((ticket - 1) % 512) as usize),
        [
            ticket,
            c.due,
            arrival,
            done,
            before as u64,
            c.position as u64,
            c.gain as u64,
            fixed,
            learned,
            owner,
            action as u64,
            c.reference as u64,
            c.bias as u64,
            permitted as u64,
        ],
    );
    if ticket < c.count {
        c.ticket += 1;
        c.publish(action, movement);
        // Keep the absolute release grid, including when one release is late.
        c.due += c.period;
        c.arm();
    }
    write_volatile(c.claim, irq);
}

fn rounded(num: i64, den: i64) -> i64 {
    (num + num.signum() * (den.abs() / 2)) / den
}

/// Median of pairwise slopes, then median residual. Restrict estimation
/// to independently excited inputs and demand six agreeing observations.
fn identify(history: &[(i64, i64); 8]) -> Option<(i64, i64)> {
    let mut slopes = [0; 28];
    let mut n = 0;
    for (i, &(u, y)) in history.iter().enumerate() {
        for &(v, z) in &history[..i] {
            if (u - v).abs() >= 4 {
                slopes[n] = rounded(4 * (y - z), u - v);
                n += 1;
            }
        }
    }
    if n < 3 {
        return None;
    }
    slopes[..n].sort_unstable();
    let gain = slopes[n / 2];
    let mut residuals = history.map(|(u, y)| y - ((gain * u) >> 2));
    residuals.sort_unstable();
    let bias = residuals[4];
    if !(4..=28).contains(&gain.abs())
        || bias.abs() > 8
        || residuals.iter().filter(|r| (**r - bias).abs() <= 1).count() < 6
    {
        return None;
    }
    Some((gain, bias))
}

fn checkpoint_model(word: u64) -> Option<(i64, i64)> {
    let gain = (word >> 40) as i8 as i64;
    let bias = (word >> 48) as i8 as i64;
    if (4..=28).contains(&gain.abs()) && bias.abs() <= 8 {
        Some((gain, bias))
    } else {
        None
    }
}

unsafe fn compile(code: *mut u32, gain: i64, bias: i64) {
    // (error - bias) * reciprocal in Q8. All immediates fit signed 12 bits.
    let immediate = |value: i64| ((value as u32) & 0xfff) << 20;
    let instructions = [
        immediate(-bias) | 0x50513,             // addi a0,a0,-bias
        immediate(rounded(1024, gain)) | 0x293, // addi t0,zero,reciprocal
        0x02550533,                             // mul a0,a0,t0
        0x40855513,                             // srai a0,a0,8
        0x00008067,                             // ret
    ];
    for (i, word) in instructions.iter().enumerate() {
        write_volatile(code.add(i), *word);
    }
    asm!("fence.i", options(nostack));
}

#[no_mangle]
unsafe extern "C" fn worker(
    mail: &Mail,
    code: *mut u32,
    learner: u64,
    fault_at: u64,
    boot: u64,
    consumed: u64,
) -> ! {
    let mut seen = consumed;
    let mut fitted = None;
    let mut history = [(0, 0); 8];
    let mut samples = 0usize;
    let mut revision = (boot as u8) << 6;
    // Restore semantic state only. The worker always emits fresh instructions
    // into its private cell and earns a new lease after restarting.
    let saved = mail.checkpoint.load(Ordering::Acquire);
    if learner != 0 {
        if let Some((gain, bias)) = checkpoint_model(saved) {
            compile(code, gain, bias);
            fitted = Some((gain, bias));
            revision = revision.wrapping_add(1);
        }
    }
    loop {
        let data = mail.input.load(Ordering::Acquire);
        let ticket = data as u32 as u64;
        if ticket == 0 || ticket == seen {
            core::hint::spin_loop();
            continue;
        }
        seen = ticket;
        let error = (data >> 32) as i16 as i64;
        let action = ((data << 10) as i64) >> 58;
        let movement = (data as i64) >> 54;
        if learner == 0 {
            // Fixture temporarily withdraws the fixed worker too.
            if fault_at != 0 && (fault_at + 2..=fault_at + 3).contains(&ticket) {
                continue;
            }
            let advice = mail.checkpoint.load(Ordering::Acquire);
            let fallback = match checkpoint_model(advice) {
                Some((gain, bias)) => ((error - bias) * rounded(1024, gain)) >> 8,
                None if advice == 1 => {
                    if ticket % 2 == 0 {
                        4
                    } else {
                        -4
                    }
                }
                None => error >> 3,
            };
            mail.reply.store(
                reply(
                    ticket,
                    fallback.clamp(-LIMIT, LIMIT),
                    0,
                    0,
                    if advice == 1 { 2 } else { 1 },
                ),
                Ordering::Release,
            );
            continue;
        }
        // A worker polls and is not guaranteed to observe every ticket, so the
        // programmed fault fires on the first ticket it sees at or after
        // `fault_at`. A restarted worker is entered with `fault_at` zero.
        if fault_at != 0 && ticket >= fault_at {
            _fault(ticket);
        }
        history[samples % 8] = (action, movement);
        samples += 1;
        if samples >= 8 {
            if let Some(model) = identify(&history) {
                if fitted != Some(model) {
                    compile(code, model.0, model.1);
                    fitted = Some(model);
                    revision = revision.wrapping_add(1);
                }
            }
        }
        let Some((gain, bias)) = fitted else {
            continue;
        };
        let policy: extern "C" fn(i64) -> i64 = core::mem::transmute(code);
        let output = policy(error).clamp(-LIMIT, LIMIT);
        // Negative controls exercise independent freshness and magnitude checks.
        let tag = if fault_at != 0 && ticket == 37 {
            ticket - 1
        } else {
            ticket
        };
        let output = if fault_at != 0 && ticket == 89 {
            100
        } else {
            output
        };
        mail.reply
            .store(reply(tag, output, gain, bias, revision), Ordering::Release);
    }
}

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
