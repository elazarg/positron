//! `ecall-reflex` — the operator deciding that this machine should have a syscall.
//!
//! DESIGN.md §7, on syscalls and ABIs:
//!
//! > **None.** There is no fixed interface between a workload and "the OS" — there
//! > is a **negotiation**. An app states its needs; the operator wires exactly that.
//!
//! So a syscall is not a facility this platform provides. It is a reflex an
//! operator installs, for a stated reason, and can remove. This is the smallest
//! honest instance of one: an S-mode handler bound to the `ecall from S-mode`
//! exception, which counts calls and returns.
//!
//! ## What it proves, and why this shape
//!
//! M1's exit criterion (PLAN.md §2) asks for a reflex that runs "with the gate off
//! the path" — the claim in DESIGN.md §4 that `route(vec, (pc, priv))` compiles to
//! `medeleg`/`mideleg` plus PLIC configuration and then the *hardware* delivers
//! the event, with no gate code executing per event.
//!
//! An exception makes that claim easiest to check honestly, because there is no
//! device in the way: after `route(16+9, DIRECT(here, S))` the gate has set one
//! bit in `medeleg` and written `stvec`, and every subsequent `ecall` goes
//! CPU → `stvec` → this code → `sret`, at hardware speed. The counter below climbs
//! by millions per second while the gate's transcript shows nothing but watchdog
//! ticks. If the gate were forwarding, the rate would be bounded by the port.
//!
//! (The literal "UART echo reflex" of the milestone text is not what this is, and
//! that is a platform limitation rather than a design one: QEMU `virt` has exactly
//! one 16550 and the gate's *port* is that UART. A reflex owning its receive FIFO
//! would eat the operator's own frames. `recipes/README.md` records this.)
//!
//! ## Calling convention — chosen here, not imposed anywhere
//!
//! `a7` selects the operation, `a0` returns. Operation 0 returns the call count;
//! anything else returns `-1`. That is the whole ABI, it exists only because this
//! reflex says so, and the next workload may negotiate a different one.
//!
//! ## What it may clobber
//!
//! `t0`–`t2` only, and it saves nothing: it is entered from a context the same
//! operator installed, and the M1 demonstration's caller loop is written not to
//! keep anything in those registers across an `ecall`. A reflex serving code the
//! operator did *not* write would have to save and restore, and would be longer.
//! Being able to make that trade per reflex is the point of not having a kernel.

#![no_std]
#![no_main]

use core::arch::global_asm;
use core::panic::PanicInfo;

global_asm!(
    ".section .text.reflex",
    ".globl _reflex",
    ".balign 4",
    "_reflex:",
    // Where am I?  `auipc` gives this instruction's own address, so the reflex
    // needs no relocation and the operator may poke it anywhere.
    "    auipc t0, 0",
    // COUNTER lives at a fixed offset from the entry point.  The operator knows
    // that offset from the sidecar and can `peek` the count at any time without
    // the reflex having to report anything.
    "    ld    t1, {counter}(t0)",
    "    addi  t1, t1, 1",
    "    sd    t1, {counter}(t0)",
    // Answer the call.  a7 == 0 asks for the count; anything else is not an
    // operation this machine has.
    "    bnez  a7, 1f",
    "    mv    a0, t1",
    "    j     2f",
    "1:  li    a0, -1",
    // Step over the `ecall` itself: `sepc` points *at* the instruction that
    // trapped, and returning to it would trap forever.
    "2:  csrr  t2, sepc",
    "    addi  t2, t2, 4",
    "    csrw  sepc, t2",
    "    sret",
    counter = const 0x100,
);

global_asm!(
    // A caller, for the demonstration: enable nothing, trust nothing, just call.
    // Poked at a second address by the operator and entered with `run`.
    ".section .text.caller",
    ".globl _caller",
    ".balign 4",
    "_caller:",
    "    li    a7, 0",
    "3:  ecall",
    "    j     3b",
);

/// The counter, at offset 0x100 from `_reflex`.
///
/// A plain word in RAM that the operator reads with `peek`. There is no channel,
/// no ring and no protocol, because none is needed: DESIGN.md §7 says an
/// abstraction exists only where the operator built one, and a counter that the
/// mind can read directly does not need to be wrapped in anything.
#[used]
#[no_mangle]
#[link_section = ".data.reflex"]
static COUNTER: [u64; 1] = [0];

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    loop {}
}
