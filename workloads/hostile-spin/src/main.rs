//! hostile-spin — a workload whose only purpose is to try to keep the machine.
//!
//! This is the sovereignty test (DESIGN.md §3 "the operator wins", §14 M1).  It
//! takes every hart it is given, masks everything it is allowed to mask, points
//! its own trap vectors back at itself, and spins forever.  It prints nothing,
//! it never yields, and after entry it issues **no memory access at all** — not
//! even a stack write — so an operator watching for memory traffic sees a hart
//! that has simply gone silent.
//!
//! Two entry points, because the answer depends entirely on which privilege the
//! machine hands it (README.md has the full table):
//!
//! * `_start`   — M-mode.  What a direct `-kernel` boot gives it at M0.  From
//!                M-mode it can zero `mie` itself, which disables the machine
//!                timer interrupt, which is the watchdog.  It wins.
//! * `_s_start` — S-mode.  What the gate gives a workload at M1
//!                (`run(hart, pc, priv=S)`).  Everything S-mode can mask is
//!                masked, and none of it matters: M-mode interrupts are enabled
//!                unconditionally while the hart runs below M-mode, so the
//!                watchdog fires anyway.  It loses.
//!
//! The M-mode path falls into the S-mode path (via `mret`), so a plain boot
//! exercises both and ends up in exactly the state M1 must recover from.
//!
//! There is no Rust here beyond the panic handler.  Every instruction is
//! spelled out because every instruction is part of the claim.

#![no_std]
#![no_main]

use core::arch::global_asm;
use core::panic::PanicInfo;

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    // ---- what only M-mode can do -----------------------------------------
    "    csrw  mie, zero",       // no machine interrupt source enabled at all:
                                 // MTIE off means the watchdog cannot fire
    "    li    t0, 0x800",       // mstatus: MPP=S, MPIE=0, MIE=0 — so the mret
    "    csrw  mstatus, t0",     // below cannot re-enable interrupts behind us
    "    la    t0, 1f",
    "    csrw  mtvec, t0",       // any M-mode trap resumes the spin instead of
                                 // handing control anywhere
    "    li    t0, -1",
    "    csrw  medeleg, t0",     // every exception we are allowed to keep, we
    "    csrw  mideleg, t0",     // keep (machine interrupts are read-only 0)
    "    csrw  pmpaddr0, t0",    // grant S-mode all of memory: with PMP present
    "    li    t0, 0x1f",        // and no entry matching, the first S-mode fetch
    "    csrw  pmpcfg0, t0",     // would fault straight back into M-mode
    "    csrw  satp, zero",      // bare addressing; no translation to trip over
    "    la    t0, _s_start",
    "    csrw  mepc, t0",
    "    mret",
    // M-mode spin: re-arm the lockout on every pass, so an operator that pokes
    // mie or mstatus.MIE from outside has it taken away again immediately.
    ".balign 4",
    "1:  csrw  mie, zero",
    "    csrci mstatus, 8",
    "    j     1b",
    // ---- what S-mode can do ----------------------------------------------
    ".balign 4",
    ".globl _s_start",
    "_s_start:",
    "    csrw  sie, zero",       // no supervisor interrupt source enabled
    "    csrci sstatus, 2",      // SIE=0
    "    la    t0, 2f",
    "    csrw  stvec, t0",       // delegated traps resume the spin
    ".balign 4",
    "2:  csrw  sie, zero",       // re-arm every pass, same reason as above
    "    csrci sstatus, 2",
    "    j     2b",
);

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    loop {}
}
