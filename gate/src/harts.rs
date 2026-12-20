//! The hart table, the parking loop, and `run`/`park`.
//!
//! DESIGN.md §4: "Parked harts sit in `wfi`; `run`/`park` are IPIs." That is
//! exactly what this file is, and it is the piece with the strongest correctness
//! obligation in the gate: **the gate must never lose a hart.** Every path here
//! is written so that if it is wrong, the watchdog still lands and the operator
//! still gets the machine back.
//!
//! One statically sized table, `[HartCtl; MAX_HARTS]`, in `.bss`, fixed at link
//! time — anti-requirement §9.2 forbids the gate from allocating for anyone,
//! including itself at run time.
//!
//! ## Why the gate refuses to run anything at M-mode
//!
//! This is the most consequential decision in the file, so it is argued rather
//! than asserted.
//!
//! The sovereignty invariant is mechanical, and its mechanism is the M-mode timer
//! interrupt (see `clint.rs`). Code running *at* M-mode can clear `mstatus.MIE`
//! and zero `mie`, and after that no timer, no IPI and no trap will ever return
//! control to the gate. The machine would be gone, and "the operator wins" would
//! be false.
//!
//! Under the **recoverable constitution** — DESIGN.md §11, the only one used
//! before M5 — the gate therefore refuses to place a hart at M-mode, and answers
//! `Nak::SOVEREIGNTY`. This is not a policy about workloads. It *is* the
//! constitution, which §11 defines as "a configuration of the gate, fixed at gate
//! build time", and it is the one place the gate is permitted an opinion.
//!
//! Nothing is lost by it. Reflexes run at S-mode and reach the metal just as fast
//! (§5.1); `route` delegates interrupts straight to S-mode; `sysreg` gives the
//! mind M-mode *register* access without any M-mode *code* existing. The
//! `Constitution` constant below is where an `Absolute` build (§11) would relax
//! this, and it is left unimplemented on purpose: a build that can renounce
//! rescue must be a deliberate act, not a flag someone flipped.

use core::arch::asm;
use core::mem::offset_of;
use core::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};

use crate::platform::MAX_HARTS;
use crate::{clint, csr, port};

// -- states ---------------------------------------------------------------

pub const ST_ABSENT: u32 = 0;
pub const ST_PARKED: u32 = 1;
pub const ST_RUNNING: u32 = 2;
/// A context that took a trap with no installed route.  Preserved exactly, not
/// killed: DESIGN.md §7 says a fault becomes a conversation, and this is the
/// state the conversation happens in.
pub const ST_FROZEN: u32 = 3;

pub const CMD_NONE: u32 = 0;
pub const CMD_RUN: u32 = 1;
pub const CMD_PARK: u32 = 2;
pub const CMD_SYSREG: u32 = 3;
const CMD_STARTING: u32 = 4;

const SYSREG_PENDING: u32 = 0;
const SYSREG_EXECUTING: u32 = 1;
const SYSREG_OK: u32 = 2;
const SYSREG_BAD_ARGS: u32 = 3;
const SYSREG_SOVEREIGNTY: u32 = 4;
const SYSREG_CANCELLED: u32 = 5;
const SYSREG_RUNNING: u32 = 6;

/// Which guarantees survive a wrong operator (DESIGN.md §11).
#[derive(PartialEq, Eq)]
pub enum Constitution {
    Recoverable,
    // Constitutional and Absolute are §11 futures.  Absent rather than stubbed:
    // an unimplemented arm that silently behaves like `Recoverable` would be a
    // machine claiming a constitution it does not have.
}

pub const CONSTITUTION: Constitution = Constitution::Recoverable;

// -- the table ------------------------------------------------------------

/// One hart's entire visible state.
///
/// `#[repr(C)]` because `trap.rs` reaches into it from assembly by byte offset.
/// The offsets are computed with `offset_of!` and passed to `global_asm!` as
/// constants, so the layout cannot drift away from the code that indexes it.
#[repr(C, align(64))]
pub struct HartCtl {
    /// x0..x31 as the trap stub saved them.  `regs[0]` is never restored.
    regs: [AtomicU64; 32],
    pc: AtomicU64,
    /// Privilege to enter on the next `run`, and the privilege the frozen context
    /// was at.  Encoded as the ISA encodes it: 0=U, 1=S, 3=M.
    privl: AtomicU64,
    cause: AtomicU64,
    tval: AtomicU64,
    epc: AtomicU64,
    /// Per-hart CSR state captured on entry from S/U mode.  Reading these while
    /// another hart serialises the snapshot would read the *servicing* hart.
    snap_mstatus: AtomicU64,
    snap_mie: AtomicU64,
    snap_mip: AtomicU64,
    snap_satp: AtomicU64,
    stack: AtomicU64,
    /// Where to resume if an exception happens *while the gate is touching an
    /// address the operator supplied*.  Zero means "no fixup: a fault here is a
    /// real fault and the context freezes".
    ///
    /// This is the mechanism that keeps `peek` of an unmapped address from being
    /// fatal.  Without it, the fault lands in gate code inside the port's critical
    /// section, the servicing hart freezes, the lock is never released, and the
    /// machine is gone — from the single most ordinary thing an operator does
    /// (DESIGN.md §8 step 1: probing an address you are not yet sure about).
    fixup: AtomicU64,
    /// A distinct M-mode trap frame. Gate-internal faults and nested M-mode
    /// interrupts must never overwrite the parked/running cargo image above.
    gate_regs: [AtomicU64; 32],
    gate_pc: AtomicU64,
    pub state: AtomicU32,
    pub cmd: AtomicU32,
    pub present: AtomicU32,
    /// Set by a hart that froze; cleared by the actuator loop once it has told
    /// the mind.  A frozen hart must never be forgotten silently.
    pub reported: AtomicU32,
    /// Cross-hart `sysreg` mailbox. Plain fields are published by `cmd`'s
    /// Release store and consumed after its Acquire load; status publishes the
    /// result in the other direction.
    sysreg_num: AtomicU64,
    sysreg_value: AtomicU64,
    sysreg_result: AtomicU64,
    sysreg_write: AtomicU32,
    pub sysreg_status: AtomicU32,
    /// Bumped each time this hart enters lower privilege; `run` waits on it.
    resumes: AtomicU32,
    /// Zero selects the ordinary gate-protected world.  Nonzero is the checked
    /// `pmpcell` setting installed on this hart before its next `mret`.
    pmpcell: AtomicU64,
    /// Optional checked, non-executable I/O cell installed beside `pmpcell`.
    pmpio: AtomicU64,
    /// Optional checked, non-executable cell retained across world rollback.
    pmpshared: AtomicU64,
    /// A failed repair is different from a resumable cargo trap. Keep this
    /// latch independent of elections, saved states, and further PMP writes.
    pmp_failed: AtomicBool,
}

macro_rules! field_accessors {
    ($($get:ident, $set:ident, $field:ident);+ $(;)?) => {
        $(
            pub fn $get(&self) -> u64 {
                self.$field.load(Ordering::Relaxed)
            }
            pub fn $set(&self, value: u64) {
                self.$field.store(value, Ordering::Relaxed);
            }
        )+
    };
}

impl HartCtl {
    pub const fn new() -> Self {
        HartCtl {
            regs: [const { AtomicU64::new(0) }; 32],
            pc: AtomicU64::new(0),
            privl: AtomicU64::new(1),
            cause: AtomicU64::new(0),
            tval: AtomicU64::new(0),
            epc: AtomicU64::new(0),
            snap_mstatus: AtomicU64::new(0),
            snap_mie: AtomicU64::new(0),
            snap_mip: AtomicU64::new(0),
            snap_satp: AtomicU64::new(0),
            stack: AtomicU64::new(0),
            fixup: AtomicU64::new(0),
            gate_regs: [const { AtomicU64::new(0) }; 32],
            gate_pc: AtomicU64::new(0),
            state: AtomicU32::new(ST_ABSENT),
            cmd: AtomicU32::new(CMD_NONE),
            present: AtomicU32::new(0),
            reported: AtomicU32::new(0),
            sysreg_num: AtomicU64::new(0),
            sysreg_value: AtomicU64::new(0),
            sysreg_result: AtomicU64::new(0),
            sysreg_write: AtomicU32::new(0),
            sysreg_status: AtomicU32::new(SYSREG_PENDING),
            resumes: AtomicU32::new(0),
            pmpcell: AtomicU64::new(0),
            pmpio: AtomicU64::new(0),
            pmpshared: AtomicU64::new(0),
            pmp_failed: AtomicBool::new(false),
        }
    }

    pub fn regs(&self) -> [u64; 32] {
        core::array::from_fn(|i| self.regs[i].load(Ordering::Relaxed))
    }

    pub fn set_regs(&self, regs: [u64; 32]) {
        for (slot, value) in self.regs.iter().zip(regs) {
            slot.store(value, Ordering::Relaxed);
        }
    }

    pub fn reg(&self, index: usize) -> u64 {
        self.regs[index].load(Ordering::Relaxed)
    }

    pub fn set_reg(&self, index: usize, value: u64) {
        self.regs[index].store(value, Ordering::Relaxed);
    }

    field_accessors! {
        pc, set_pc, pc;
        privl, set_privl, privl;
        cause, set_cause, cause;
        tval, set_tval, tval;
        epc, set_epc, epc;
        snap_mstatus, set_snap_mstatus, snap_mstatus;
        snap_mie, set_snap_mie, snap_mie;
        snap_mip, set_snap_mip, snap_mip;
        snap_satp, set_snap_satp, snap_satp;
        fixup, set_fixup, fixup;
        gate_pc, set_gate_pc, gate_pc;
        pmpcell, set_pmpcell, pmpcell;
        pmpio, set_pmpio, pmpio;
        pmpshared, set_pmpshared, pmpshared;
    }

    pub fn set_stack(&self, value: u64) {
        self.stack.store(value, Ordering::Relaxed);
    }

    pub fn fail_pmp(&self) {
        self.pmp_failed.store(true, Ordering::Release);
        self.state.store(ST_FROZEN, Ordering::Release);
    }
}

static HARTS: [HartCtl; MAX_HARTS] = [const { HartCtl::new() }; MAX_HARTS];

/// Watchdog period currently installed, in microseconds.  Shared because every
/// hart re-arms its own timer from it inside the timer trap.
pub static TICK_US: AtomicU32 = AtomicU32::new(clint::TICK_DEFAULT_US);

/// Per-hart watchdog trap entries since boot.
///
/// `TICKS` is useful telemetry, but it is not elapsed time: on four running
/// harts it advances roughly four times per period. The backstop therefore uses
/// `port::LAST_HEARD` as a clock sample, so "100 ticks" remains ten seconds at the
/// default period independent of hart count or a change of watchdog period.
pub static TICKS: AtomicU64 = AtomicU64::new(0);

/// The watchdog period this machine last emitted a heartbeat for.  Any hart may
/// emit; this is what keeps a four-hart machine from sending four.
pub static TICK_EPOCH: AtomicU64 = AtomicU64::new(0);

/// Set once the boot hart has claimed the port for the first time.
///
/// Without it the initial election is a race every hart enters at once, and *which*
/// hart ends up serving the port varies from boot to boot. That is harmless to the
/// gate but makes the opening event and port ownership needlessly variable. The
/// boot hart takes the first turn; every later turn is contested honestly.
pub static BOOT_DONE: AtomicU32 = AtomicU32::new(0);

/// Bit per hart currently sitting in the actuator loop.
///
/// `run` naming the hart that is servicing the port cannot resume from inside the
/// verb — the reply has not been sent yet — so the request is left in the mailbox
/// for the loop to collect. That only works if the servicing hart *is* in the
/// loop: a hart servicing the port from a timer trap is on its way back to
/// somebody else's code and would never look. Without this distinction the verb
/// would report success and nothing would happen.
pub static ACTUATOR: AtomicU64 = AtomicU64::new(0);

/// How many silent ticks before the gate parks everything and waits.  At the
/// default 100 ms period this is 10 seconds.
///
/// Mirrors `schema.UNREACHABLE_TICKS`, and it has to: the mind derives its
/// keepalive interval from this number times the period it was told, so the two
/// sides agreeing is what keeps the backstop from firing on an operator that is
/// merely thinking.
pub const UNREACHABLE_TICKS: u64 = 100;

#[inline]
pub fn watchdog_epoch() -> u64 {
    let period = TICK_US.load(Ordering::Relaxed);
    clint::mtime() / clint::us_to_ticks(period).max(1)
}

pub fn ctl(hart: usize) -> &'static HartCtl {
    &HARTS[hart]
}

pub fn present(hart: usize) -> bool {
    hart < MAX_HARTS && ctl(hart).present.load(Ordering::Acquire) != 0
}

pub fn count() -> usize {
    (0..MAX_HARTS).filter(|&h| present(h)).count()
}

// Offsets the trap stub needs.  Exported as consts so `global_asm!` can name
// them and the assembly cannot go stale.
pub const OFF_REGS: usize = offset_of!(HartCtl, regs);
pub const OFF_PC: usize = offset_of!(HartCtl, pc);
pub const OFF_STACK: usize = offset_of!(HartCtl, stack);
pub const OFF_FIXUP: usize = offset_of!(HartCtl, fixup);
pub const OFF_GATE_REGS: usize = offset_of!(HartCtl, gate_regs);
pub const OFF_GATE_PC: usize = offset_of!(HartCtl, gate_pc);

// -- per-hart bring-up ----------------------------------------------------

/// Claim a hart for the gate: give it a stack, a trap vector, and a mailbox.
///
/// Called by every hart on itself, after the boot hart has zeroed `.bss` — see
/// the `BSS_READY` handshake in `main.rs`. Doing it on itself rather than having
/// the boot hart do it for everyone means `mscratch` and `mtvec`, which are
/// per-hart CSRs, are written by the only hart that can write them.
pub fn init_self(stack_top: u64) -> bool {
    let hart = csr::hartid();
    let c = ctl(hart);
    c.set_stack(stack_top);
    csr::set_mscratch(c as *const HartCtl as u64);
    csr::set_mtvec(crate::trap::stub_addr());
    if !crate::pmp::lock() {
        return false;
    }
    c.present.store(1, Ordering::Release);
    true
}

// -- the parking loop -----------------------------------------------------

/// Where a hart waits.  The only place in the gate that sleeps.
///
/// `mie` is set to the software interrupt **only**, and the timer is disarmed.
/// That combination is load-bearing in a way worth spelling out: `wfi` returns
/// when `mip & mie` is non-zero, so leaving `mtimecmp` expired with `MTIE` set
/// would make `wfi` return immediately, forever, and a "parked" hart would spin
/// at full speed. A parked hart also needs no comeback — it is already the
/// gate's.
///
/// `mstatus.MIE` is cleared so the IPI *wakes* the hart without *trapping* it:
/// the hart then reads its own mailbox rather than going the long way round
/// through the trap handler to do the same thing.
pub fn park_loop(state: u32) -> ! {
    // This is a non-returning handoff after releasing all borrows and locks.
    // In particular, a self-park inside a port verb must discard its trap and
    // decoder frames before this hart can run the actuator.
    unsafe {
        asm!("mv sp, a1", "j {entry}", entry = sym parked,
             in("a0") state, in("a1") ctl(csr::hartid()).stack.load(Ordering::Relaxed),
             options(noreturn))
    }
}

pub fn take_run(c: &HartCtl) -> bool {
    c.cmd
        .compare_exchange(CMD_RUN, CMD_STARTING, Ordering::AcqRel, Ordering::Acquire)
        .is_ok()
}

extern "C" fn parked(state: u32) -> ! {
    let hart = csr::hartid();
    let c = ctl(hart);
    c.state.store(state, Ordering::Release);
    // If nobody is left holding the port, this hart takes it.  DESIGN.md §3
    // enumerates exactly what the gate keeps for itself — "one timer, one trap
    // vector, the port device, and its own write-protected memory range" — and a
    // hart is not on that list.  Making that true means the actuator loop has to
    // be wherever the last idle hart is, not permanently on hart 0: otherwise a
    // fault on hart 0, or an operator that simply *used* hart 0, would leave the
    // UART unpolled and the machine unreachable with every hart still alive.
    if try_become_actuator() {
        crate::actuator_loop();
    }
    loop {
        clint::disarm(hart);
        csr::set_mstatus(csr::mstatus() & !csr::MSTATUS_MIE);
        csr::set_mie(csr::MIE_MSIE);
        // Clear the wakeup *before* inspecting the mailbox. If a sender
        // published a command just before this iteration, clearing its IPI is
        // harmless because the command is now observed below. If it publishes
        // after the inspection, MSIP remains pending and the following WFI
        // returns. Clearing immediately before WFI, as this loop once did,
        // admitted a lost-wakeup race that could strand a PMP sysreg command.
        clint::clear_ipi(hart);
        if take_run(c) {
            resume(hart);
        }
        service_sysreg(c);
        // Woken because the hart that served the port was given to cargo.
        if try_become_actuator() {
            crate::actuator_loop();
        }
        csr::wfi();
    }
}

/// Resume the hart we are already executing on.  Used by the actuator loop when
/// the operator delegated the very hart that was servicing the port.
pub fn resume_self() -> ! {
    let hart = csr::hartid();
    ACTUATOR.fetch_and(!(1u64 << hart), Ordering::AcqRel);
    // Hand the port to a hart that is still idle.  Without this the parked
    // harts slept on, and the port was served only from this hart's timer
    // trap: about thirty heartbeats for one verb.
    for other in 0..MAX_HARTS {
        if other != hart
            && matches!(
                ctl(other).state.load(Ordering::Acquire),
                ST_PARKED | ST_FROZEN
            )
        {
            clint::send_ipi(other);
        }
    }
    resume(hart)
}

/// Try to become the hart that serves the port.  Exactly one can win.
///
/// A compare-exchange rather than a set, because at boot every hart reaches its
/// parking loop at roughly the same moment the boot hart reaches the actuator
/// loop, and a plain `fetch_or` let *all four* into it — contending for the port
/// lock, none of them parked, and none of them keeping a timer armed, so the
/// heartbeat stopped. One winner, decided by the hardware.
///
/// The winner is also marked `PARKED`: a hart sitting in the actuator loop is the
/// gate's, and saying so is what makes `park` of it a no-op instead of a
/// permanent `BUSY`.
pub fn try_become_actuator() -> bool {
    let hart = csr::hartid();
    if BOOT_DONE.load(Ordering::Acquire) == 0 && hart != crate::platform::BOOT_HART {
        return false;
    }
    if ACTUATOR
        .compare_exchange(0, 1u64 << hart, Ordering::AcqRel, Ordering::Acquire)
        .is_ok()
    {
        ctl(hart).state.store(ST_PARKED, Ordering::Release);
        true
    } else {
        false
    }
}

/// Is this hart the one currently serving the port from the actuator loop?
pub fn in_actuator(hart: usize) -> bool {
    ACTUATOR.load(Ordering::Acquire) & (1u64 << hart) != 0
}

/// A bit per running hart, for the `tick` event.  The mind gets to see which
/// harts are executing without asking eight times.
pub fn running_mask() -> u64 {
    let mut m = 0u64;
    for h in 0..MAX_HARTS {
        if present(h) && ctl(h).state.load(Ordering::Acquire) == ST_RUNNING {
            m |= 1 << h;
        }
    }
    m
}

/// Enter the context in `ctl` at the privilege it asks for.  Never returns.
fn resume(hart: usize) -> ! {
    let c = ctl(hart);
    let mut ms = csr::mstatus();
    ms &= !csr::MSTATUS_MPP_MASK;
    ms |= (c.privl() & 3) << csr::MSTATUS_MPP_SHIFT;
    ms |= csr::MSTATUS_MPIE;
    csr::set_mstatus(ms);
    csr::set_mepc(c.pc());
    // Adopt every binding the operator made while this hart was parked.  Doing it
    // here rather than only on the next tick is what makes `route` then `run` work
    // in that order, which is the order an operator naturally uses.
    crate::route::sync();
    // The comeback must be live *before* the context runs, not after.  `MEIE` is
    // included so a device source the operator routed to the port can actually
    // reach the gate; a parked hart deliberately does *not* enable it, because a
    // pending external interrupt would make its `wfi` return forever.
    // `mie` also physically carries delegated supervisor-enable bits. The NIC
    // reflex, for example, sets `sie.SEIE`, which appears as bit 9 here. Replacing
    // the register with the gate's three M-mode bits on every resume silently
    // disabled that reflex after the first park. Retain the captured context and
    // force only the constitutional M timer/IPI/external enables on.
    csr::set_mie(c.snap_mie() | csr::MIE_MSIE | csr::MIE_MTIE | csr::MIE_MEIE);
    clint::arm(hart, TICK_US.load(Ordering::Relaxed));
    c.state.store(ST_RUNNING, Ordering::Release);
    // Keep the command observable until the running state is published.
    c.cmd.store(CMD_NONE, Ordering::Release);
    c.resumes.fetch_add(1, Ordering::Release);
    // `poke` may have installed or repaired instructions while this hart was
    // parked. RISC-V does not make data writes visible to instruction fetch
    // without a local FENCE.I, and QEMU correctly retains the old translated
    // block otherwise. Every `run` is the target hart's synchronization point:
    // by executing the fence here, the port's ordinary poke-then-run contract
    // also works for code that this hart executed before it was parked.
    unsafe { asm!("sfence.vma", "fence.i", options(nostack)) };
    unsafe { crate::trap::restore_and_mret() }
}

// -- the verbs' half ------------------------------------------------------

/// How long the gate waits for a hart to answer an IPI before saying so.
///
/// Bounded, and it reports `Nak::BUSY` rather than lying about having parked
/// something: an operator who is told "busy" can try again or investigate; an
/// operator who is told "parked" about a hart that is still running has been
/// given a false picture of its own machine.
///
/// One second of the platform's own timebase.  This was a literal ten million
/// ticks, which is one second on QEMU and ten on the 1 MHz PolarFire clock.
const HANDSHAKE_US: u32 = 1_000_000;

fn wait_until(done: impl Fn() -> bool) -> bool {
    let deadline = clint::mtime().wrapping_add(clint::us_to_ticks(HANDSHAKE_US));
    while clint::mtime() < deadline {
        if done() {
            return true;
        }
        core::hint::spin_loop();
    }
    false
}

fn wait_parked(hart: usize) -> bool {
    wait_until(|| {
        matches!(
            ctl(hart).state.load(Ordering::Acquire),
            ST_PARKED | ST_FROZEN
        )
    })
}

pub enum Refusal {
    BadArgs,
    BadHart,
    Running,
    Sovereignty,
    Busy,
}

fn csr_access(c: &HartCtl, num: u16, write: bool, value: u64) -> Result<u64, Refusal> {
    if num == 0x105 {
        crate::route::sync();
    }
    if num == crate::pmp::CELL_CSR || num == crate::pmp::IO_CSR || num == crate::pmp::SHARED_CSR {
        let old_cell = c.pmpcell();
        let old_io = c.pmpio();
        let old_shared = c.pmpshared();
        if !write {
            return Ok(match num {
                crate::pmp::CELL_CSR => old_cell,
                crate::pmp::IO_CSR => old_io,
                _ => old_shared,
            });
        }
        if c.state.load(Ordering::Acquire) == ST_RUNNING {
            return Err(Refusal::Running);
        }
        if (num == crate::pmp::CELL_CSR && value == 0 && (old_io != 0 || old_shared != 0))
            || ((num == crate::pmp::IO_CSR || num == crate::pmp::SHARED_CSR)
                && value != 0
                && old_cell == 0)
        {
            return Err(Refusal::BadArgs);
        }
        let (cell, io, shared) = match num {
            crate::pmp::CELL_CSR => (value, old_io, old_shared),
            crate::pmp::IO_CSR => (old_cell, value, old_shared),
            _ => (old_cell, old_io, value),
        };
        if !crate::pmp::install(cell, io, shared) {
            // PMP fields are WARL. If this machine rounded the requested cell,
            // restore the exact layout that was already accepted before refusing;
            // no lower-privilege instruction runs between these two writes.
            if !crate::pmp::install(old_cell, old_io, old_shared) {
                // The prior authority could not be re-established.  Do not let
                // this hart execute lower privilege under an unknown layout.
                c.fail_pmp();
            }
            return Err(Refusal::BadArgs);
        }
        match num {
            crate::pmp::CELL_CSR => c.set_pmpcell(value),
            crate::pmp::IO_CSR => c.set_pmpio(value),
            _ => c.set_pmpshared(value),
        }
        return Ok(value);
    }
    if !write {
        return crate::csr::read(num).ok_or(Refusal::BadArgs);
    }
    match crate::csr::write(num, value) {
        Ok(v) => Ok(v),
        Err(crate::csr::WriteError::Sovereignty) => Err(Refusal::Sovereignty),
        Err(crate::csr::WriteError::Unknown | crate::csr::WriteError::ReadOnly) => {
            Err(Refusal::BadArgs)
        }
    }
}

/// Execute a pending cross-hart CSR operation on the hart whose CSR bank it
/// names.  Called from both the parked mailbox loop and the running trap path.
pub fn service_sysreg(c: &HartCtl) -> bool {
    if c.cmd.load(Ordering::Acquire) != CMD_SYSREG {
        return false;
    }
    if c.sysreg_status
        .compare_exchange(
            SYSREG_PENDING,
            SYSREG_EXECUTING,
            Ordering::AcqRel,
            Ordering::Acquire,
        )
        .is_err()
    {
        // The requester timed out before this hart took the IPI.  Remove the
        // cancelled command without performing a mutation after its refusal.
        if c.sysreg_status.load(Ordering::Acquire) == SYSREG_CANCELLED {
            let _ =
                c.cmd
                    .compare_exchange(CMD_SYSREG, CMD_NONE, Ordering::AcqRel, Ordering::Acquire);
            return true;
        }
        return false;
    }
    c.cmd.store(CMD_NONE, Ordering::Release);
    let outcome = csr_access(
        c,
        c.sysreg_num.load(Ordering::Relaxed) as u16,
        c.sysreg_write.load(Ordering::Relaxed) != 0,
        c.sysreg_value.load(Ordering::Relaxed),
    );
    let status = match outcome {
        Ok(v) => {
            c.sysreg_result.store(v, Ordering::Relaxed);
            SYSREG_OK
        }
        Err(Refusal::Sovereignty) => SYSREG_SOVEREIGNTY,
        Err(Refusal::Running) => SYSREG_RUNNING,
        Err(_) => SYSREG_BAD_ARGS,
    };
    c.sysreg_status.store(status, Ordering::Release);
    true
}

/// `sysreg(hart, id, rw, value)`: execute against the named hart, not whichever
/// hart happened to win the port lock.
pub fn sysreg(hart: usize, num: u16, write: bool, value: u64) -> Result<u64, Refusal> {
    if !present(hart) {
        return Err(Refusal::BadHart);
    }
    if num == crate::port::DROPS_CSR {
        return if write {
            Err(Refusal::Sovereignty)
        } else {
            Ok(crate::port::DROPPED.load(Ordering::Relaxed))
        };
    }
    if (num == crate::pmp::CELL_CSR || num == crate::pmp::IO_CSR || num == crate::pmp::SHARED_CSR)
        && write
        && ctl(hart).state.load(Ordering::Acquire) == ST_RUNNING
    {
        return Err(Refusal::Running);
    }
    if hart == csr::hartid() {
        return csr_access(ctl(hart), num, write, value);
    }

    let c = ctl(hart);
    c.sysreg_num.store(num as u64, Ordering::Relaxed);
    c.sysreg_value.store(value, Ordering::Relaxed);
    c.sysreg_write.store(write as u32, Ordering::Relaxed);
    c.sysreg_status.store(SYSREG_PENDING, Ordering::Relaxed);
    if c.cmd
        .compare_exchange(CMD_NONE, CMD_SYSREG, Ordering::Release, Ordering::Acquire)
        .is_err()
    {
        return Err(Refusal::Busy);
    }
    clint::send_ipi(hart);

    let deadline = clint::mtime().wrapping_add(clint::us_to_ticks(HANDSHAKE_US));
    loop {
        match c.sysreg_status.load(Ordering::Acquire) {
            SYSREG_OK => return Ok(c.sysreg_result.load(Ordering::Relaxed)),
            SYSREG_BAD_ARGS => return Err(Refusal::BadArgs),
            SYSREG_SOVEREIGNTY => return Err(Refusal::Sovereignty),
            SYSREG_RUNNING => return Err(Refusal::Running),
            SYSREG_EXECUTING => {}
            SYSREG_PENDING if clint::mtime() >= deadline => {
                if c.sysreg_status
                    .compare_exchange(
                        SYSREG_PENDING,
                        SYSREG_CANCELLED,
                        Ordering::AcqRel,
                        Ordering::Acquire,
                    )
                    .is_ok()
                {
                    let _ = c.cmd.compare_exchange(
                        CMD_SYSREG,
                        CMD_NONE,
                        Ordering::AcqRel,
                        Ordering::Acquire,
                    );
                    return Err(Refusal::Busy);
                }
            }
            _ => {}
        }
        core::hint::spin_loop();
    }
}

/// A fully validated run command published in the target mailbox but not kicked.
///
/// Port dispatch stages this while holding the transition mutation lease, then
/// drops the lease before the target executes. A local constructor may invoke
/// `become` as its first instruction without racing the lease; conversely an
/// activation that wins between stage and kick sees `CMD_RUN` and refuses.
pub struct StagedRun {
    hart: usize,
    requester: usize,
    resumes: u32,
}

pub fn stage_run(
    hart: usize,
    pc: u64,
    privl: u64,
    sets: &[(u16, u64)],
) -> Result<StagedRun, Refusal> {
    if !present(hart) {
        return Err(Refusal::BadHart);
    }
    if privl == 3 && CONSTITUTION == Constitution::Recoverable {
        return Err(Refusal::Sovereignty);
    }
    if privl != 0 && privl != 1 && privl != 3 {
        return Err(Refusal::BadHart);
    }
    let me = csr::hartid();
    let c = ctl(hart);
    if c.pmp_failed.load(Ordering::Acquire) {
        return Err(Refusal::Sovereignty);
    }
    if c.cmd.load(Ordering::Acquire) != CMD_NONE {
        return Err(Refusal::Busy);
    }
    if c.state.load(Ordering::Acquire) == ST_RUNNING {
        return Err(Refusal::Running);
    }
    // Validate the complete candidate before changing even one saved register.
    // A malformed or out-of-cell RUN is a refusal, and a refused operation must
    // leave the parked context byte-for-byte available to the operator.
    if sets.iter().any(|&(reg, _)| reg > 32) {
        return Err(Refusal::BadHart);
    }
    let next_pc = sets
        .iter()
        .rev()
        .find(|&&(reg, _)| reg == 32)
        .map(|&(_, value)| value)
        .unwrap_or(pc);
    if !sets.iter().any(|&(reg, _)| reg == 32) && next_pc == 0 {
        return Err(Refusal::BadHart);
    }
    let pmpcell = c.pmpcell();
    if pmpcell != 0 && !crate::pmp::contains(pmpcell, next_pc) {
        return Err(Refusal::BadArgs);
    }
    for &(reg, val) in sets {
        match reg {
            0 => {} // x0 is hardwired; a mind that sets it is not corrected, just ignored
            1..=31 => c.set_reg(reg as usize, val),
            32 => c.set_pc(val),
            _ => unreachable!(),
        }
    }
    // A `run` frame must name a pc. Without this check the hart would launch at
    // whatever `c.pc` held — zero on a fresh hart — and start executing the reset
    // vector's neighbourhood. An operator that forgot the pc deserves a refusal.
    if !sets.iter().any(|&(r, _)| r == 32) {
        if pc == 0 {
            return Err(Refusal::BadHart);
        }
        c.set_pc(pc);
    }
    c.set_privl(privl);
    c.reported.store(0, Ordering::Release);
    let resumes = c.resumes.load(Ordering::Acquire);
    c.cmd.store(CMD_RUN, Ordering::Release);
    Ok(StagedRun {
        hart,
        requester: me,
        resumes,
    })
}

pub fn commit_run(staged: StagedRun) -> Result<(), Refusal> {
    let hart = staged.hart;
    let c = ctl(hart);
    if hart == staged.requester {
        if ACTUATOR.load(Ordering::Acquire) & (1 << hart) != 0 {
            // In the actuator loop: leave it in the mailbox and let the loop pick
            // it up on its way round.  See `main::actuator`.
            return Ok(());
        }
        // Servicing from a trap, on the way back into a context this verb would
        // have to abandon.  Say busy rather than pretend.
        c.cmd.store(CMD_NONE, Ordering::Release);
        return Err(Refusal::Busy);
    }
    clint::send_ipi(hart);
    // Wait for the resume itself, not for a sample of `RUNNING`.  Code that
    // faults on its first instruction is running and frozen again before this
    // loop looks, and the operator was told BUSY about a run that happened.
    let resumed = || c.resumes.load(Ordering::Acquire) != staged.resumes;
    if wait_until(resumed) {
        return Ok(());
    }
    // A refused run must not remain armed and start later. If the target
    // consumed the command concurrently, give it one last bounded chance to
    // resume before reporting the outcome.
    if c.cmd
        .compare_exchange(CMD_RUN, CMD_NONE, Ordering::AcqRel, Ordering::Acquire)
        .is_err()
        && wait_until(resumed)
    {
        Ok(())
    } else {
        Err(Refusal::Busy)
    }
}

/// Internal transition paths already hold the transition lock for their whole
/// operation, so they can use the combined form.
pub fn run(hart: usize, pc: u64, privl: u64, sets: &[(u16, u64)]) -> Result<(), Refusal> {
    commit_run(stage_run(hart, pc, privl, sets)?)
}

/// What `park` decided.  `SelfAfterReply` exists because a hart cannot park
/// itself from inside a verb — the reply has not been sent yet — but refusing
/// outright would make `park` of a delegated hart that is also the one servicing
/// the port impossible *forever*, which is a hole in "the operator wins".
pub enum Parked {
    Done,
    SelfAfterReply,
}

/// `park(hart)`.  Returns once the hart is the gate's again.
pub fn park(hart: usize) -> Result<Parked, Refusal> {
    if !present(hart) {
        return Err(Refusal::BadHart);
    }
    let c = ctl(hart);
    let s = c.state.load(Ordering::Acquire);
    if s == ST_PARKED || s == ST_FROZEN {
        return Ok(Parked::Done);
    }
    if hart == csr::hartid() {
        if in_actuator(hart) {
            // Already the gate's: it is running the actuator loop, not a workload.
            return Ok(Parked::Done);
        }
        // Delegated, and servicing the port from its own timer trap.  The caller
        // sends the snapshot first and then parks us.
        return Ok(Parked::SelfAfterReply);
    }
    c.cmd.store(CMD_PARK, Ordering::Release);
    clint::send_ipi(hart);
    // The IPI is the fast path.  The watchdog is the *guarantee*: even a hart
    // that has masked everything S-mode can mask takes the machine timer,
    // because `mie` is M-mode's and S-mode cannot reach it.
    if wait_parked(hart) {
        Ok(Parked::Done)
    } else {
        // A refused park must not remain armed and take effect later. If the
        // target consumed the command concurrently, give that in-flight park
        // one final bounded chance to publish its state.
        if c.cmd
            .compare_exchange(CMD_PARK, CMD_NONE, Ordering::AcqRel, Ordering::Acquire)
            .is_err()
            && wait_parked(hart)
        {
            return Ok(Parked::Done);
        }
        Err(Refusal::Busy)
    }
}

/// Record a frozen context and stop fetching.  Called from the trap handler.
pub fn freeze(hart: usize, cause: u64, tval: u64, epc: u64) -> ! {
    let c = ctl(hart);
    c.set_cause(cause);
    c.set_tval(tval);
    c.set_epc(epc);
    c.reported.store(1, Ordering::Release);
    park_loop(ST_FROZEN)
}

/// Park every hart and keep waiting — the unreachable-operator backstop (§3).
///
/// "if the operator is unreachable for N ticks, all harts park and the machine
/// waits."  This is the only thing in the gate that acts without being asked,
/// and it is the constitution rather than a policy: its entire content is
/// *stop*, which is the one action that cannot prefer one workload to another.
///
/// The hart that notices the silence is included.  It is usually a running
/// hart inside its own timer trap, and it used to be skipped: a machine whose
/// only running hart was hostile then never stopped at all.  Its own mailbox
/// is honoured on the way out of the trap that called this; once parked it
/// takes the port if nobody holds it, which is what lets the operator return.
pub fn park_everything() {
    let me = csr::hartid();
    for h in 0..MAX_HARTS {
        if present(h)
            && ctl(h).state.load(Ordering::Acquire) == ST_RUNNING
            && ctl(h)
                .cmd
                .compare_exchange(CMD_NONE, CMD_PARK, Ordering::AcqRel, Ordering::Acquire)
                .is_ok()
        {
            if h != me {
                clint::send_ipi(h);
            }
        }
    }
}

/// Tell the mind about any hart that froze.  Called from the actuator loop.
pub fn drain_reports() {
    for h in 0..MAX_HARTS {
        if !present(h) {
            continue;
        }
        let c = ctl(h);
        // Cleared only once the frame is actually on the wire.  A frozen hart the
        // mind was never told about is the one failure this loop must not have.
        if c.reported.load(Ordering::Acquire) != 0 && port::send_trap(h, c) {
            c.reported.store(0, Ordering::Release);
        }
    }
}
