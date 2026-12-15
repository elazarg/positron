//! Dedicated RTC interrupt context. The idle loop holds no live caller-saved registers.
#![no_std]
#![no_main]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

#[repr(C)]
struct Burst {
    rtc: *mut u32,
    claim: *mut u32,
    mailbox: *mut AtomicU64,
    period_ns: u64,
    expiry_ticks: u64,
    epoch: u64,
    ticket: u64,
    sequence: u64,
    remaining: u64,
    first_tick: u64,
    last_tick: u64,
}

impl Burst {
    unsafe fn arm(&self) {
        let low = read_volatile(self.rtc);
        let high = read_volatile(self.rtc.add(1));
        let due = ((u64::from(high) << 32) | u64::from(low)) + self.period_ns;
        write_volatile(self.rtc.add(3), (due >> 32) as u32);
        write_volatile(self.rtc.add(2), due as u32);
    }
}

#[no_mangle]
unsafe extern "C" fn start(burst: &Burst) {
    write_volatile(burst.rtc.add(4), 1);
    burst.arm();
}

#[no_mangle]
unsafe extern "C" fn pulse(burst: &mut Burst) {
    let source = read_volatile(burst.claim);
    if source == 0 {
        return;
    }
    write_volatile(burst.rtc.add(7), 0);
    if burst.remaining > 0 {
        let now: u64;
        asm!("rdtime {}", out(reg) now, options(nomem, nostack));
        if burst.first_tick == 0 {
            burst.first_tick = now;
        }
        burst.last_tick = now;
        burst.sequence += 1;
        burst.ticket += 1;
        let data = [
            burst.epoch,
            burst.sequence,
            now + burst.expiry_ticks,
            burst.sequence & 1,
        ];
        for (i, value) in data.iter().enumerate() {
            (*burst.mailbox.add(i + 1)).store(*value, Ordering::Relaxed);
        }
        (*burst.mailbox).store(burst.ticket, Ordering::Release);
        burst.remaining -= 1;
        if burst.remaining > 0 {
            burst.arm();
        }
    }
    write_volatile(burst.claim, source);
}

global_asm!(
    ".section .text.entry",
    ".balign 4",
    ".globl _pulse_idle",
    "_pulse_idle:",
    "mv s0, a0",
    "call start",
    "li t0, 512",
    "csrs sie, t0",
    "csrsi sstatus, 2",
    "1: wfi",
    "j 1b",
    ".balign 4",
    ".globl _pulse_irq",
    "_pulse_irq:",
    "mv a0, s0",
    "call pulse",
    "sret",
);

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
