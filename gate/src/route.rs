//! `route(vec, target)` — binding a vector, and then getting out of the way.
//!
//! DESIGN.md §4: "`route(vec, (pc, priv))` compiles to `mideleg`/`medeleg` + PLIC
//! configuration: delegated interrupts enter reflexes **directly at hardware
//! speed, with the gate not on the path**. The gate is not a microkernel
//! forwarding messages; it sees only what defaults to it."
//!
//! That last sentence is the acceptance test for this file. After a successful
//! `route(..., DIRECT)`, no code here executes when the interrupt arrives.
//!
//! ## The one-`stvec` constraint
//!
//! RISC-V gives a hart exactly one `stvec`. Two `DIRECT` routes with different
//! entry points therefore cannot both be satisfied, and the gate refuses the
//! second with `Nak::BAD_ARGS` instead of inventing a dispatch table.
//!
//! That refusal is deliberate and it is where falsification #1 would begin. A
//! demultiplexer that reads `scause` and branches is four instructions — but it is
//! four instructions of *policy about who gets what*, living in the trusted base,
//! growing a table indexed by a name the gate invented (§9.4). Demultiplexing is
//! a reflex's job. The gate binds; the reflex sorts.

use core::ptr::{read_volatile, write_volatile};
use core::sync::atomic::{AtomicBool, Ordering};

use crate::platform::{MAX_HARTS, PLIC};
use crate::{harts, port, Shared};

// -- the vector namespace, mirrored from harness/protocol/schema.py -----------

pub const VEC_EXC_BASE: u16 = 16;
pub const VEC_PLIC_BASE: u16 = 256;

pub const IRQ_S_SOFT: u16 = 1;
pub const IRQ_M_SOFT: u16 = 3;
pub const IRQ_S_TIMER: u16 = 5;
pub const IRQ_M_TIMER: u16 = 7;
pub const IRQ_S_EXT: u16 = 9;

pub const KIND_PORT: u8 = 0;
pub const KIND_DIRECT: u8 = 1;

// -- PLIC ---------------------------------------------------------------------

const PLIC_PRIORITY: usize = 0x0000;
const PLIC_ENABLE: usize = 0x2000;
const PLIC_CONTEXT: usize = 0x20_0000;
const PLIC_MAX_SOURCE: u16 = 1023;

/// On QEMU `virt` the PLIC has two contexts per hart: M-mode then S-mode.
#[inline]
fn context(hart: usize, supervisor: bool) -> usize {
    2 * hart + supervisor as usize
}

fn plic_enable(hart: usize, supervisor: bool, source: u16, on: bool) {
    let ctx = context(hart, supervisor);
    let word = (PLIC + PLIC_ENABLE + 0x80 * ctx + 4 * (source as usize / 32)) as *mut u32;
    let bit = 1u32 << (source % 32);
    unsafe {
        let cur = read_volatile(word);
        write_volatile(word, if on { cur | bit } else { cur & !bit });
    }
}

fn plic_priority(source: u16, prio: u32) {
    unsafe { write_volatile((PLIC + PLIC_PRIORITY + 4 * source as usize) as *mut u32, prio) }
}

fn plic_threshold(hart: usize, supervisor: bool, value: u32) {
    let ctx = context(hart, supervisor);
    unsafe { write_volatile((PLIC + PLIC_CONTEXT + 0x1000 * ctx) as *mut u32, value) }
}

fn plic_claim(hart: usize, supervisor: bool) -> u32 {
    let ctx = context(hart, supervisor);
    unsafe { read_volatile((PLIC + PLIC_CONTEXT + 0x1000 * ctx + 4) as *const u32) }
}

fn plic_complete(hart: usize, supervisor: bool, source: u32) {
    let ctx = context(hart, supervisor);
    unsafe { write_volatile((PLIC + PLIC_CONTEXT + 0x1000 * ctx + 4) as *mut u32, source) }
}

// -- the route table ----------------------------------------------------------

#[derive(Clone, Copy)]
pub struct Entry {
    pub vec: u16,
    pub kind: u8,
    pub privl: u8,
    pub pc: u64,
    pub used: bool,
}

impl Entry {
    const fn empty() -> Self {
        Entry { vec: 0, kind: KIND_PORT, privl: 1, pc: 0, used: false }
    }
}

/// Fixed size, in `.bss`, like everything else the gate owns (§9.2).  96 entries
/// covers the whole interrupt and exception space plus room for the PLIC sources
/// a `virt` machine has.
pub const MAX_ROUTES: usize = 96;
static ROUTES: Shared<[Entry; MAX_ROUTES]> = Shared::new([Entry::empty(); MAX_ROUTES]);

/// The single S-mode entry point every DIRECT route shares.  0 means unset.
static STVEC_PC: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);

pub enum Refusal {
    BadArgs,
    Sovereignty,
    Full,
}

pub fn set(vec: u16, kind: u8, pc: u64, privl: u8) -> Result<(), Refusal> {
    // The gate's own comeback is not routable, at any privilege, ever.  Without
    // the machine timer it has no watchdog; without its own software interrupt it
    // cannot summon a hart.  §3: "Nothing installable can lock the operator out."
    if vec == IRQ_M_TIMER || vec == IRQ_M_SOFT {
        return Err(Refusal::Sovereignty);
    }
    if kind == KIND_DIRECT {
        // Same argument as `run`: M-mode code can mask the gate out of existence.
        if privl == 3 {
            return Err(Refusal::Sovereignty);
        }
        if vec < VEC_EXC_BASE && !matches!(vec, IRQ_S_SOFT | IRQ_S_TIMER | IRQ_S_EXT) {
            // The ISA only lets M-mode delegate these three.
            return Err(Refusal::BadArgs);
        }
        if vec >= VEC_PLIC_BASE && vec - VEC_PLIC_BASE > PLIC_MAX_SOURCE {
            return Err(Refusal::BadArgs);
        }
        if pc & 3 != 0 {
            return Err(Refusal::BadArgs);
        }
        let cur = STVEC_PC.load(Ordering::Acquire);
        if cur != 0 && cur != pc {
            // The one-`stvec` constraint.  See the module docstring: the gate does
            // not grow a demux table.
            return Err(Refusal::BadArgs);
        }
        STVEC_PC.store(pc, Ordering::Release);
        apply_stvec(pc);
    }

    apply(vec, kind, pc, privl)?;
    record(vec, kind, pc, privl)?;

    // Routing the last DIRECT vector back to the port releases `stvec`.
    //
    // Without this, the first DIRECT route pinned the machine's single S-mode
    // entry point for the rest of its life: the operator could hand every vector
    // back to the port and still not install a reflex anywhere else. That breaks
    // the heal loop DESIGN.md §5.3 describes — "reflex faults -> mind diagnoses ->
    // patches -> reinstalls" — for any repair that *moves* the reflex rather than
    // patching it where it sits, and M3's exit criterion is an autonomous heal.
    //
    // The one-`stvec` argument justifies refusing two *simultaneous* entry points.
    // It never justified refusing to ever change the one.
    if !any_direct() {
        STVEC_PC.store(0, Ordering::Release);
        PENDING_STVEC.store(0, Ordering::Release);
    }
    Ok(())
}

/// Is any vector still bound directly into a reflex?
fn any_direct() -> bool {
    ROUTES
        .get()
        .iter()
        .any(|e| e.used && e.kind == KIND_DIRECT)
}

fn apply(vec: u16, kind: u8, pc: u64, _privl: u8) -> Result<(), Refusal> {
    let direct = kind == KIND_DIRECT;
    if vec >= VEC_PLIC_BASE {
        let source = vec - VEC_PLIC_BASE;
        // Priority 1: any non-zero priority is "enabled" on this PLIC, and the
        // gate has no opinion about relative importance (§9.1).
        plic_priority(source, 1);
        for h in 0..MAX_HARTS {
            if !harts::present(h) {
                continue;
            }
            plic_threshold(h, true, 0);
            plic_threshold(h, false, 0);
            // Exactly one context is enabled for a source, ever: either the gate
            // claims it (PORT) or the reflex does (DIRECT).  Enabling both would
            // be two owners for one queue, which §6 forbids.
            plic_enable(h, true, source, direct);
            plic_enable(h, false, source, !direct);
        }
        // A PLIC source reaches S-mode only if the external interrupt is delegated.
        delegate_irq(IRQ_S_EXT, direct);
        return Ok(());
    }
    if vec >= VEC_EXC_BASE {
        delegate_exc(vec - VEC_EXC_BASE, direct);
        return Ok(());
    }
    delegate_irq(vec, direct);
    let _ = pc;
    Ok(())
}

// `mideleg`, `medeleg` and `stvec` are **per-hart** CSRs, and `route` is a
// machine-wide instruction.  So the operator's intent is recorded once, here, and
// every hart adopts it at the two moments it can: when it is about to run
// something (`harts::resume`), and on its next watchdog tick if it was already
// running.  A binding that only reached the hart that happened to be servicing
// the port would be a route that worked or not depending on which hart the
// operator's frame landed on, which is exactly the kind of hidden state
// DESIGN.md §10.3 says must not exist.
pub static WANT_MIDELEG: core::sync::atomic::AtomicU64 =
    core::sync::atomic::AtomicU64::new(0);
pub static WANT_MEDELEG: core::sync::atomic::AtomicU64 =
    core::sync::atomic::AtomicU64::new(0);
/// Set once anything has been bound, so `sync()` costs nothing on a machine with
/// no routes installed.
pub static ANY_ROUTE: AtomicBool = AtomicBool::new(false);

fn delegate_irq(irq: u16, on: bool) {
    let bit = 1u64 << irq;
    let cur = WANT_MIDELEG.load(Ordering::Acquire);
    let next = if on { cur | bit } else { cur & !bit };
    WANT_MIDELEG.store(next, Ordering::Release);
    ANY_ROUTE.store(true, Ordering::Release);
    crate::csr::set_mideleg(next);
}

fn delegate_exc(code: u16, on: bool) {
    if code >= 64 {
        return;
    }
    let bit = 1u64 << code;
    let cur = WANT_MEDELEG.load(Ordering::Acquire);
    let next = if on { cur | bit } else { cur & !bit };
    WANT_MEDELEG.store(next, Ordering::Release);
    ANY_ROUTE.store(true, Ordering::Release);
    crate::csr::set_medeleg(next);
}

/// Adopt every binding the operator has made.  Called by each hart from
/// `harts::resume` (so a freshly started reflex is never one tick behind) and from
/// the timer trap (so an already-running hart catches up).
pub fn sync() {
    if !ANY_ROUTE.load(Ordering::Acquire) {
        return;
    }
    crate::csr::set_mideleg(WANT_MIDELEG.load(Ordering::Acquire));
    crate::csr::set_medeleg(WANT_MEDELEG.load(Ordering::Acquire));
    let want = PENDING_STVEC.load(Ordering::Acquire);
    if want != 0 {
        crate::csr::set_stvec(want);
    }
}

/// `stvec` is per-hart state, so every hart must install it.  The hart doing the
/// routing does so immediately; the others pick it up from `PENDING_STVEC` the
/// next time they are in the gate, which is at most one watchdog tick away.
fn apply_stvec(pc: u64) {
    crate::csr::set_stvec(pc);
    PENDING_STVEC.store(pc, Ordering::Release);
}

pub static PENDING_STVEC: core::sync::atomic::AtomicU64 =
    core::sync::atomic::AtomicU64::new(0);



fn record(vec: u16, kind: u8, pc: u64, privl: u8) -> Result<(), Refusal> {
    let table = ROUTES.get();
    for e in table.iter_mut() {
        if e.used && e.vec == vec {
            *e = Entry { vec, kind, privl, pc, used: true };
            return Ok(());
        }
    }
    for e in table.iter_mut() {
        if !e.used {
            *e = Entry { vec, kind, privl, pc, used: true };
            return Ok(());
        }
    }
    Err(Refusal::Full)
}

pub fn lookup(vec: u16) -> Option<Entry> {
    ROUTES.get().iter().copied().find(|e| e.used && e.vec == vec)
}

/// A machine external interrupt reached the gate, which means the operator left
/// this source routed to the port.  Claim it, say so, complete it.
///
/// Note what is *not* here: no handler table, no device knowledge, no attempt to
/// do anything about it. The gate's entire contribution is "source `n` fired".
pub fn service_external(hart: usize) {
    loop {
        let source = plic_claim(hart, false);
        if source == 0 {
            return;
        }
        port::send_irq(source, hart as u32);
        plic_complete(hart, false, source);
    }
}
