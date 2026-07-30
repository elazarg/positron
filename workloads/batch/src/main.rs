//! A device-free, continuously measurable CPU batch load.
//!
//! Entry registers are the entire negotiated interface:
//! `a0 = progress`, `a1 = iterations per epoch`, `a2 = initial state`, and
//! `sp = stack top`. Each completed epoch publishes `{epochs, reduction}`.
//! There are no calls into the gate, devices, interrupts, or shared protocols.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::write_volatile;

const DEFAULT_ITERATIONS: u64 = 100_000;

global_asm!(
    ".section .text.entry",
    ".globl _batch_start",
    ".balign 4",
    "_batch_start:",
    "    call batch_start",
    "1:  wfi",
    "    j 1b",
);

#[unsafe(no_mangle)]
extern "C" fn batch_start(progress: u64, iterations: u64, initial_state: u64) -> ! {
    let work = if iterations == 0 {
        DEFAULT_ITERATIONS
    } else {
        iterations
    };
    let mut state = initial_state;
    let mut epochs = 0u64;
    loop {
        let mut reduction = state ^ epochs;
        for index in 0..work {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            reduction = reduction
                .rotate_left(7)
                .wrapping_add(state ^ index);
        }
        epochs = epochs.wrapping_add(1);
        unsafe {
            write_volatile((progress + 8) as *mut u64, reduction);
            asm!("fence rw, w", options(nostack));
            write_volatile(progress as *mut u64, epochs);
        }
    }
}

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}
