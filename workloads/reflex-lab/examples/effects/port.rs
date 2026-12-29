//! Planner breakpoints for disposable experiments and the final proposal.
use core::arch::{asm, global_asm};

global_asm!(
    ".section .text.entry",
    ".globl _lab_start",
    "_lab_start: call {entry}",
    ".option push",
    ".option norvc",
    ".globl _ready",
    "_ready: ebreak",
    "ret",
    ".globl _observe",
    "_observe: ebreak",
    "ret",
    ".globl _selected",
    "_selected: ebreak",
    "ret",
    ".option pop",
    entry = sym super::entry,
);

extern "C" {
    pub fn _ready() -> u64;
    pub fn _observe(question: u64, known: u64, value: u64) -> u64;
    pub fn _selected(
        code: *const u32,
        known: u64,
        value: u64,
        table: u64,
        services: u64,
        extra: u64,
    );
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    unsafe { asm!("ebreak", options(noreturn)) }
}
