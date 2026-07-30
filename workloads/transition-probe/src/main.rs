//! Position-independent transition timing probe.
//!
//! `a0 + 128` contains the shared-cell address in the benchmark capsule and
//! `a1` is the gate-supplied generation. The first `rdtime` measures the gap
//! since the predecessor's last publication; the steady loop then becomes the
//! timestamping predecessor for the next transition.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;

global_asm!(
    ".section .text.entry",
    ".globl _transition_probe_start",
    ".balign 4",
    "_transition_probe_start:",
    "    ld    t0, 128(a0)",
    "    rdtime t1",
    "    ld    t2, 0(t0)",
    "    sub   t3, t1, t2",
    "    sd    t3, 8(t0)",
    "    sd    a1, 16(t0)",
    "    li    t4, 1",
    "    sd    t4, 24(t0)",
    "1:",
    "    ld    t5, 48(t0)",
    "    ld    t4, 56(t0)",
    "    beq   t5, t4, 3f",
    "    sd    t5, 56(t0)",
    "    sd    zero, 32(t0)",
    "3:",
    "    rdtime t1",
    "    ld    t2, 0(t0)",
    "    sub   t3, t1, t2",
    "    ld    t4, 32(t0)",
    "    bgeu  t4, t3, 2f",
    "    sd    t3, 32(t0)",
    "2:",
    "    sd    t1, 0(t0)",
    "    ld    t5, 40(t0)",
    "    addi  t5, t5, 1",
    "    sd    t5, 40(t0)",
    "    j     1b",
);

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}
