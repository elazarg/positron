//! `rtc-tick` — a *device* interrupt entering installed code, with the gate off
//! the path.
//!
//! This is the recipe `recipes/README.md` named as the proper way to close M1's
//! one substitution. `ecall-reflex` demonstrates hardware delegation using an
//! exception, which isolates the property cleanly but routes nothing through the
//! interrupt controller. This one binds PLIC source 11 — the `google,goldfish-rtc`
//! that QEMU's `virt` machine has anyway — so the whole path is exercised:
//!
//! ```text
//!   RTC alarm fires -> PLIC -> mideleg(SEIE) -> stvec -> here -> sret
//! ```
//!
//! and the gate executes nothing per interrupt. It is also the first thing in the
//! tree to test `route.rs`'s PLIC arm at all: until this existed, `route(vec_plic(n),
//! DIRECT)` was code in the trusted base that had never been run.
//!
//! ## What the operator has to do first
//!
//! The reflex is deliberately incurious. It does not enumerate anything, does not
//! know what a device tree is, and does not compute its own PLIC context. The mind
//! reads the addresses out of the device tree, does the arithmetic, and pokes the
//! answers into the config block below — which is what DESIGN.md §7's syscall row
//! means by "the operator wires exactly that".
//!
//! In particular `CLAIM` is a *precomputed address*, not a context number: the
//! PLIC's claim register for hart *h* in S-mode is
//! `plic + 0x200000 + 0x1000*(2h + 1) + 4`, and that arithmetic belongs in the mind.
//!
//! ## What it may clobber
//!
//! `t0`–`t6` and `a0`–`a1`, and it saves nothing. It is entered from an idle loop
//! the same operator installed (`_rtc_idle` below), which keeps nothing in those
//! registers across a `wfi`. A reflex interrupting code the operator did *not*
//! write would have to save and restore, and would be longer. Being able to make
//! that trade per reflex is the point of not having a kernel.
//!
//! ## Assurance: `tested`
//!
//! It ran in the workshop and did what it was supposed to. Not proved, not
//! isolated: a bug here is a bug in S-mode code that the gate can still park and
//! freeze, which is the recoverability the gate actually guarantees.

#![no_std]
#![no_main]

use core::arch::global_asm;
use core::panic::PanicInfo;

// Goldfish RTC register offsets (QEMU `hw/rtc/goldfish_rtc.c`). Time is in
// nanoseconds; reading TIME_LOW latches TIME_HIGH, so the low half must be read
// first. Writing ALARM_LOW is what arms it.
const TIME_LOW: usize = 0x00;
const TIME_HIGH: usize = 0x04;
const ALARM_LOW: usize = 0x08;
const ALARM_HIGH: usize = 0x0C;
const CLEAR_INTERRUPT: usize = 0x1C;

global_asm!(
    ".section .text.reflex",
    ".globl _rtc_reflex",
    ".balign 4",
    "_rtc_reflex:",
    "    auipc t0, 0",                  // t0 = &_rtc_reflex; no relocation needed
    "    ld    t1, {cfg}+0(t0)",        // PLIC claim/complete address (precomputed)
    "    ld    t2, {cfg}+8(t0)",        // RTC base
    // Claim. The PLIC hands back the source id and masks it until we complete.
    "    lw    t3, 0(t1)",
    // Tell the RTC to drop the line, or it will re-assert the moment we complete.
    "    sw    zero, {clr}(t2)",
    // The whole payload of this reflex: one increment. A counter in RAM the
    // operator reads with `peek` needs no ring, no channel and no protocol.
    "    ld    t4, {cfg}+24(t0)",
    "    addi  t4, t4, 1",
    "    sd    t4, {cfg}+24(t0)",
    // Re-arm: next = now + period. `lwu`, not `lw` — RV64 sign-extends `lw`, and a
    // timestamp with the top bit set would come back negative and arm the alarm in
    // the past, which is an interrupt storm rather than a tick.
    "    lwu   a0, {tlo}(t2)",          // reading LOW latches HIGH
    "    lwu   a1, {thi}(t2)",
    "    slli  a1, a1, 32",
    "    or    a0, a0, a1",
    "    ld    t5, {cfg}+16(t0)",       // period, ns
    "    add   a0, a0, t5",
    "    srli  a1, a0, 32",
    "    sw    a1, {ahi}(t2)",          // HIGH first: writing LOW is what arms it
    "    sw    a0, {alo}(t2)",
    // Complete, and return to whatever was interrupted.
    "    sw    t3, 0(t1)",
    "    sret",
    cfg = const 0x100,
    clr = const CLEAR_INTERRUPT,
    tlo = const TIME_LOW,
    thi = const TIME_HIGH,
    alo = const ALARM_LOW,
    ahi = const ALARM_HIGH,
);

global_asm!(
    // The context the reflex interrupts. It enables the interrupts S-mode can
    // enable — and *only* S-mode's: `sie.SEIE` and `sstatus.SIE`. `mie` is M-mode's
    // and this code could not reach it if it wanted to, which is the same fact the
    // sovereignty demonstration rests on.
    ".section .text.idle",
    ".globl _rtc_idle",
    ".balign 4",
    "_rtc_idle:",
    "    csrsi sstatus, 2",             // SIE
    "    li    t0, 0x200",              // SEIE
    "    csrs  sie, t0",
    "1:  wfi",
    "    j     1b",
);

/// The config block, at offset 0x100 from `_rtc_reflex`:
///
/// | offset | field | who fills it in |
/// |---|---|---|
/// | +0x00 | PLIC claim/complete address for this hart's S-mode context | the mind |
/// | +0x08 | RTC base address | the mind, from the device tree |
/// | +0x10 | period, nanoseconds | the mind |
/// | +0x18 | tick counter | this reflex |
///
/// Four words the operator pokes and one it reads. There is no negotiation
/// protocol because none is needed, which is DESIGN.md §7's point about
/// abstractions existing only where somebody built one.
#[used]
#[no_mangle]
#[link_section = ".data.reflex"]
static CONFIG: [u64; 4] = [0; 4];

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    loop {}
}
