//! A device-free repair target with two structurally plausible pointers.
//!
//! Entry registers are `a0 = result record` and `a1 = required sum`. The
//! required sum is an obligation observed by the operator; the workload does
//! not branch on it. The bug leaves `t0 = 0`, while `t1` and `t2` hold two
//! aligned, read-only, in-image tables. Repairing `t0` from either candidate
//! resumes and completes normally, but only one publishes the required sum.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;

global_asm!(
    ".section .text.entry",
    ".globl _probe_repair_start",
    ".balign 4",
    "_probe_repair_start:",
    "    la    t1, 5f",
    "    la    t2, 6f",
    "    li    t0, 0",
    "    li    t3, 4",
    "    li    t4, 0",
    "    .option push",
    "    .option norvc",
    "3:  ld    t5, 0(t0)",
    "    .option pop",
    "    add   t4, t4, t5",
    "    addi  t0, t0, 8",
    "    addi  t3, t3, -1",
    "    bnez  t3, 3b",
    "    sd    t4, 8(a0)",
    "    fence rw, w",
    "    li    t5, 1",
    "    sd    t5, 0(a0)",
    "4:  wfi",
    "    j     4b",
    ".section .rodata",
    ".balign 8",
    "5:  .dword 0x1020304050607080",
    "    .dword 0x0102030405060708",
    "    .dword 0x1112131415161718",
    "    .dword 0x2122232425262728",
    ".balign 8",
    "6:  .dword 0xf0e0d0c0b0a09080",
    "    .dword 0x0807060504030201",
    "    .dword 0x1817161514131211",
    "    .dword 0x2827262524232221",
);

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}
