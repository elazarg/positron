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

use core::sync::atomic::{AtomicBool, AtomicU32, Ordering};

use crate::platform::{self, MAX_HARTS};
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

// -- the route table ----------------------------------------------------------

#[derive(Clone, Copy)]
pub struct Entry {
    pub vec: u16,
    pub kind: u8,
    pub pc: u64,
    pub used: bool,
}

impl Entry {
    const fn empty() -> Self {
        Entry {
            vec: 0,
            kind: KIND_PORT,
            pc: 0,
            used: false,
        }
    }
}

/// Fixed size, in `.bss`, like everything else the gate owns (§9.2).  96 entries
/// covers the whole interrupt and exception space plus room for the PLIC sources
/// a `virt` machine has.
pub const MAX_ROUTES: usize = 96;
static ROUTES: Shared<[Entry; MAX_ROUTES]> = Shared::new([Entry::empty(); MAX_ROUTES]);
static ROUTES_LOCK: AtomicBool = AtomicBool::new(false);
static PENDING_IRQ: [AtomicU32; MAX_HARTS] = [const { AtomicU32::new(0) }; MAX_HARTS];

fn with_routes<R>(f: impl FnOnce(&[Entry; MAX_ROUTES]) -> R) -> R {
    while ROUTES_LOCK
        .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
        .is_err()
    {
        core::hint::spin_loop();
    }
    // SAFETY: ROUTES_LOCK is held until after `f` returns, and the closure cannot
    // return a reference tied to this temporary borrow.
    let result = f(unsafe { &*ROUTES.as_ptr() });
    ROUTES_LOCK.store(false, Ordering::Release);
    result
}

fn with_routes_mut<R>(f: impl FnOnce(&mut [Entry; MAX_ROUTES]) -> R) -> R {
    while ROUTES_LOCK
        .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
        .is_err()
    {
        core::hint::spin_loop();
    }
    // SAFETY: this is the unique borrow admitted by ROUTES_LOCK.
    let result = f(unsafe { &mut *ROUTES.as_ptr() });
    ROUTES_LOCK.store(false, Ordering::Release);
    result
}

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
    if kind != KIND_PORT && kind != KIND_DIRECT {
        return Err(Refusal::BadArgs);
    }
    if (VEC_EXC_BASE + 64..VEC_PLIC_BASE).contains(&vec) {
        return Err(Refusal::BadArgs);
    }
    if vec >= VEC_PLIC_BASE {
        let source = vec - VEC_PLIC_BASE;
        if source == 0 || source > platform::PLIC_MAX_SOURCE {
            return Err(Refusal::BadArgs);
        }
    }
    if kind == KIND_DIRECT {
        // Same argument as `run`: M-mode code can mask the gate out of existence.
        if privl == 3 {
            return Err(Refusal::Sovereignty);
        }
        // RISC-V delegation enters through S-mode's `stvec`; it cannot enter
        // U-mode directly. Accepting U here would silently grant the reflex S
        // privilege instead of the one the operator asked for.
        if privl != 1 {
            return Err(Refusal::BadArgs);
        }
        if vec < VEC_EXC_BASE && !matches!(vec, IRQ_S_SOFT | IRQ_S_TIMER | IRQ_S_EXT) {
            // The ISA only lets M-mode delegate these three.
            return Err(Refusal::BadArgs);
        }
        if pc == 0 || pc & 3 != 0 {
            return Err(Refusal::BadArgs);
        }
        let conflict = with_routes(|routes| {
            routes
                .iter()
                .any(|e| e.used && e.vec != vec && e.kind == KIND_DIRECT && e.pc != pc)
        });
        if conflict {
            // The one-`stvec` constraint.  See the module docstring: the gate does
            // not grow a demux table.
            return Err(Refusal::BadArgs);
        }
    }

    // Reserve the representation before touching hardware. A full table must be
    // a refusal with no side effects, not a live route whose transcript says it
    // failed.
    record(vec, kind, pc)?;
    apply(vec, kind);

    // All direct routes share the one S-mode entry. Recompute it from committed
    // table state, including zero when the last direct route is released.
    let next_pc = with_routes(|routes| {
        routes
            .iter()
            .find(|e| e.used && e.kind == KIND_DIRECT)
            .map(|e| e.pc)
            .unwrap_or(0)
    });
    apply_stvec(next_pc);
    Ok(())
}

/// Does any committed route still need this delegated interrupt cause?
///
/// PLIC source vectors and the raw supervisor-external vector all share SEIE,
/// so neither spelling may clear it while the other remains direct.
fn any_direct_irq(irq: u16) -> bool {
    with_routes(|routes| {
        routes.iter().any(|e| {
            e.used
                && e.kind == KIND_DIRECT
                && (e.vec == irq || (irq == IRQ_S_EXT && e.vec >= VEC_PLIC_BASE))
        })
    })
}

fn apply(vec: u16, kind: u8) {
    let direct = kind == KIND_DIRECT;
    if vec >= VEC_PLIC_BASE {
        let source = vec - VEC_PLIC_BASE;
        // Priority 1: any non-zero priority is "enabled" on this PLIC, and the
        // gate has no opinion about relative importance (§9.1).
        platform::plic_priority(source, 1);
        for h in 0..MAX_HARTS {
            if !harts::present(h) {
                continue;
            }
            platform::plic_threshold(h, true, 0);
            platform::plic_threshold(h, false, 0);
            // Exactly one context is enabled for a source, ever: either the gate
            // claims it (PORT) or the reflex does (DIRECT).  Enabling both would
            // be two owners for one queue, which §6 forbids.
            platform::plic_enable(h, true, source, direct);
            platform::plic_enable(h, false, source, !direct);
        }
        // A PLIC source reaches S-mode only if the external interrupt is delegated.
        // Every PLIC source shares supervisor-external cause 9. Releasing one
        // source must not clear delegation while another source remains direct.
        delegate_irq(IRQ_S_EXT, any_direct_irq(IRQ_S_EXT));
        return;
    }
    if vec >= VEC_EXC_BASE {
        delegate_exc(vec - VEC_EXC_BASE, direct);
        return;
    }
    delegate_irq(vec, any_direct_irq(vec));
}

// `mideleg`, `medeleg` and `stvec` are **per-hart** CSRs, and `route` is a
// machine-wide instruction.  So the operator's intent is recorded once, here, and
// every hart adopts it at the two moments it can: when it is about to run
// something (`harts::resume`), and on its next watchdog tick if it was already
// running.  A binding that only reached the hart that happened to be servicing
// the port would be a route that worked or not depending on which hart the
// operator's frame landed on, which is exactly the kind of hidden state
// DESIGN.md §10.3 says must not exist.
pub static WANT_MIDELEG: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);
pub static WANT_MEDELEG: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);
/// Set once anything has been bound, so `sync()` costs nothing on a machine with
/// no routes installed.
pub static ANY_ROUTE: AtomicBool = AtomicBool::new(false);

pub fn has_direct() -> bool {
    with_routes(|routes| {
        routes
            .iter()
            .any(|entry| entry.used && entry.kind == KIND_DIRECT)
    })
}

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
    // Clear a released route exactly once per hart. Subsequent supervisor
    // context restores and sysreg writes own stvec until the next binding.
    let bit = 1 << crate::csr::hartid();
    let pending = STVEC_CHANGE.fetch_and(!bit, Ordering::AcqRel);
    let pc = PENDING_STVEC.load(Ordering::Acquire);
    if pending & bit != 0 || pc != 0 {
        crate::csr::set_stvec(pc);
    }
}

/// `stvec` is per-hart state, so every hart must install it.  The hart doing the
/// routing does so immediately; the others pick it up from `PENDING_STVEC` the
/// next time they are in the gate, which is at most one watchdog tick away.
fn apply_stvec(pc: u64) {
    PENDING_STVEC.store(pc, Ordering::Release);
    STVEC_CHANGE.store(u32::MAX, Ordering::Release);
    sync();
}

static STVEC_CHANGE: AtomicU32 = AtomicU32::new(0);
pub static PENDING_STVEC: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);

fn record(vec: u16, kind: u8, pc: u64) -> Result<(), Refusal> {
    with_routes_mut(|table| {
        for e in table.iter_mut() {
            if e.used && e.vec == vec {
                *e = if kind == KIND_PORT {
                    Entry::empty()
                } else {
                    Entry {
                        vec,
                        kind,
                        pc,
                        used: true,
                    }
                };
                return Ok(());
            }
        }
        // PORT is the default and consumes no table entry. This also means a
        // bind/release heal loop can run forever without exhausting a historical
        // list of vectors that are no longer installed.
        if kind == KIND_PORT {
            return Ok(());
        }
        for e in table.iter_mut() {
            if !e.used {
                *e = Entry {
                    vec,
                    kind,
                    pc,
                    used: true,
                };
                return Ok(());
            }
        }
        Err(Refusal::Full)
    })
}

/// A machine external interrupt reached the gate, which means the operator left
/// this source routed to the port.  Claim it, say so, complete it.
///
/// Note what is *not* here: no handler table, no device knowledge, no attempt to
/// do anything about it. The gate's entire contribution is "source `n` fired".
pub fn service_external(hart: usize) {
    let mut source = PENDING_IRQ[hart].load(Ordering::Acquire);
    for _ in 0..4 {
        if source == 0 {
            source = platform::plic_claim(hart, false);
        }
        if source == 0 {
            return;
        }
        if !port::send_irq(source, hart as u32) {
            // Claiming removes the source from delivery until completion. Retain
            // that ownership and retry on the next actuator/watchdog turn instead
            // of completing an event the mind never saw.
            PENDING_IRQ[hart].store(source, Ordering::Release);
            break;
        }
        platform::plic_complete(hart, false, source);
        source = 0;
        PENDING_IRQ[hart].store(0, Ordering::Release);
    }
    // A level gateway may reassert immediately on completion. Leave the
    // timer and software interrupts live and retry at the next timer tick.
    use crate::csr;
    csr::set_mie(csr::read(0x304).unwrap() & !csr::MIE_MEIE);
}

pub fn retry_external(hart: usize) {
    use crate::csr;
    let mie = csr::read(0x304).unwrap();
    if mie & csr::MIE_MEIE == 0 || PENDING_IRQ[hart].load(Ordering::Acquire) != 0 {
        csr::set_mie(mie | csr::MIE_MEIE);
        service_external(hart);
    }
}
