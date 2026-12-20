//! Stage-II transactional world replacement.
//!
//! A descriptor is deliberately narrow: one successor hart, one PMP-confined
//! power-of-two RAM cell, one opaque capsule inside that cell, and no delegated
//! device route. It carries two further cells, either of which may be zero:
//!
//! * a non-executable **I/O cell**, whose device meaning stays opaque to the
//!   gate and which is withheld from the successor until it acknowledges;
//! * a non-executable **shared cell**, whose authority transfers with the world
//!   but whose bytes sit outside the rollbackable recovery/successor RAM
//!   partition, giving trusted cargo a physical home for commit cursors without
//!   teaching the gate what they mean.
//!
//! There is exactly one descriptor layout. The gate accepts one `version` value
//! and one length, and refuses everything else: a trusted base that can be
//! talked into an older parse is a trusted base with two parsers.

use core::sync::atomic::{AtomicBool, Ordering};

use crate::platform::MAX_HARTS;
use crate::{clint, csr, harts, pmp, port, route, trap, Shared};

const RUNNING: u32 = 0;
const PREPARED: u32 = 1;
const PROVISIONAL: u32 = 2;
const ACKNOWLEDGED: u32 = 3;

const DESCRIPTOR_VERSION: u16 = 1;
const DESCRIPTOR_LEN: usize = 112;
const DESCRIPTOR_IO_CELL: usize = 96;
const DESCRIPTOR_SHARED_CELL: usize = 104;
const ACTIVATE_MAX_LEN: usize = 8 + DESCRIPTOR_LEN;
const CELL_MAX_SHIFT: u32 = 24;
const DEADLINE_MIN_US: u32 = 1_000;
const DEADLINE_MAX_US: u32 = 10_000_000;
const LOCAL_LOCK_WAIT_US: u32 = 10_000;
pub const LOCAL_BECOME_MAGIC: u64 = 0x5058_4245_434f_4d45;
/// Successor-only acknowledgement aperture: `a0=generation`, `a7=PXACKNOW`.
pub const LOCAL_ACK_MAGIC: u64 = 0x5058_4143_4b4e_4f57;

#[derive(Clone, Copy)]
struct Descriptor {
    generation: u64,
    cell: u64,
    io_cell: u64,
    shared_cell: u64,
    pc: u64,
    sp: u64,
    capsule_addr: u64,
    capsule_len: u32,
    cell_hash: [u8; 32],
    deadline_us: u32,
    hart: usize,
    privl: u64,
}

impl Descriptor {
    const fn empty() -> Self {
        Descriptor {
            generation: 0,
            cell: 0,
            io_cell: 0,
            shared_cell: 0,
            pc: 0,
            sp: 0,
            capsule_addr: 0,
            capsule_len: 0,
            cell_hash: [0; 32],
            deadline_us: 0,
            hart: 0,
            privl: 0,
        }
    }

    fn parse(body: &[u8]) -> Result<(u64, Self), Refusal> {
        if body.len() < 8 + DESCRIPTOR_LEN {
            return Err(Refusal::BadArgs(body.len() as u64));
        }
        let raw = &body[8..];
        let version = port::get16(raw, 0);
        if version != DESCRIPTOR_VERSION {
            return Err(Refusal::BadArgs(version as u64));
        }
        if raw.len() != DESCRIPTOR_LEN
            || port::get16(raw, 2) as usize != DESCRIPTOR_LEN
            || port::get32(raw, 4) != 0
            || raw[59] != 0
            || port::get32(raw, 60) != 0
        {
            return Err(Refusal::BadArgs(0));
        }
        let mut cell_hash = [0u8; 32];
        cell_hash.copy_from_slice(&raw[64..96]);
        let descriptor = Descriptor {
            generation: port::get64(raw, 8),
            cell: port::get64(raw, 16),
            io_cell: port::get64(raw, DESCRIPTOR_IO_CELL),
            shared_cell: port::get64(raw, DESCRIPTOR_SHARED_CELL),
            pc: port::get64(raw, 24),
            sp: port::get64(raw, 32),
            capsule_addr: port::get64(raw, 40),
            capsule_len: port::get32(raw, 48),
            deadline_us: port::get32(raw, 52),
            hart: port::get16(raw, 56) as usize,
            privl: raw[58] as u64,
            cell_hash,
        };
        Ok((port::get64(body, 0), descriptor))
    }

    fn validate(&self, expected_generation: u64) -> Result<(u64, u64), Refusal> {
        if self.generation != expected_generation {
            return Err(Refusal::Stale(self.generation));
        }
        if !harts::present(self.hart) || self.hart == csr::hartid() {
            return Err(Refusal::BadArgs(self.hart as u64));
        }
        if self.privl != 0 && self.privl != 1 {
            return Err(Refusal::BadArgs(self.privl));
        }
        if self.pc & 3 != 0
            || self.sp & 15 != 0
            || !(DEADLINE_MIN_US..=DEADLINE_MAX_US).contains(&self.deadline_us)
        {
            return Err(Refusal::BadArgs(self.pc));
        }
        let shift = (self.cell & 0x3f) as u32;
        if shift > CELL_MAX_SHIFT {
            return Err(Refusal::BadArgs(self.cell));
        }
        let (start, end) = pmp::ram_range(self.cell).ok_or(Refusal::BadArgs(self.cell))?;
        let mut prior = [(start, end); 3];
        let mut count = 1;
        for setting in [self.io_cell, self.shared_cell] {
            if setting == 0 {
                continue;
            }
            let shift = (setting & 0x3f) as u32;
            if shift > CELL_MAX_SHIFT {
                return Err(Refusal::BadArgs(setting));
            }
            let range = if setting == self.shared_cell {
                pmp::ram_range(setting)
            } else {
                pmp::cell_range(setting)
            }
            .ok_or(Refusal::BadArgs(setting))?;
            if prior[..count]
                .iter()
                .any(|&(old_start, old_end)| old_start < range.1 && range.0 < old_end)
            {
                return Err(Refusal::BadArgs(setting));
            }
            prior[count] = range;
            count += 1;
        }
        let capsule_end = self
            .capsule_addr
            .checked_add(self.capsule_len as u64)
            .ok_or(Refusal::BadArgs(self.capsule_addr))?;
        let pc_inside = start <= self.pc && self.pc < end;
        let stack_inside = start < self.sp && self.sp <= end;
        let capsule_inside = start <= self.capsule_addr && capsule_end <= end;
        if !pc_inside || !stack_inside || self.capsule_len == 0 || !capsule_inside {
            return Err(Refusal::BadArgs(start));
        }
        if route::has_direct() {
            // The descriptor carries no route continuation. Silently inheriting
            // one would be hidden cross-world state.
            return Err(Refusal::BadArgs(1));
        }
        Ok((start, end))
    }
}

#[derive(Clone, Copy)]
struct SavedHart {
    valid: bool,
    state: u32,
    regs: [u64; 32],
    pc: u64,
    privl: u64,
    cause: u64,
    tval: u64,
    epc: u64,
    snap_mstatus: u64,
    snap_mie: u64,
    snap_mip: u64,
    snap_satp: u64,
    pmpcell: u64,
    pmpio: u64,
    pmpshared: u64,
    reported: u32,
}

impl SavedHart {
    const fn empty() -> Self {
        SavedHart {
            valid: false,
            state: harts::ST_PARKED,
            regs: [0; 32],
            pc: 0,
            privl: 1,
            cause: 0,
            tval: 0,
            epc: 0,
            snap_mstatus: 0,
            snap_mie: 0,
            snap_mip: 0,
            snap_satp: 0,
            pmpcell: 0,
            pmpio: 0,
            pmpshared: 0,
            reported: 0,
        }
    }
}

/// Who may invoke the local `become` aperture for the prepared identity.
///
/// The operator names one constructor hart; the grant binds to the PMP world
/// that hart holds at that moment and to a lifetime.  A capability is a small
/// sequential number, not a secret, so without this any confined job could
/// guess it and seize a prepared transition.  What the grant does not bind is
/// the constructor's code: the operator chose what runs in the cell it named.
#[derive(Clone, Copy)]
struct Grant {
    hart: usize,
    world: [u64; 3],
    expiry: u64,
}

/// Remote-only preparation: no hart may `become` locally.
const NO_GRANT: Grant = Grant {
    hart: usize::MAX,
    world: [0; 3],
    expiry: 0,
};

fn world_of(hart: usize) -> [u64; 3] {
    let c = harts::ctl(hart);
    [c.pmpcell(), c.pmpio(), c.pmpshared()]
}

// Save the bank of the one hart that will actually change worlds, including
// parked contexts whose last sysreg writes postdate the trap snapshot. stvec
// goes first so a pending route release is synchronized before reading sie.
const SUPERVISOR: [u16; 10] = [
    0x105, 0x100, 0x104, 0x106, 0x140, 0x141, 0x142, 0x143, 0x144, 0x180,
];
type Supervisor = [u64; SUPERVISOR.len()];

fn supervisor_bank(hart: usize, write: Option<Supervisor>) -> Result<Supervisor, Refusal> {
    let mut bank = write.unwrap_or_default();
    for (slot, csr) in bank.iter_mut().zip(SUPERVISOR) {
        *slot = harts::sysreg(hart, csr, write.is_some(), *slot)
            .map_err(|_| Refusal::Busy(hart as u64))?;
    }
    Ok(bank)
}

struct State {
    phase: u32,
    grant: Grant,
    current_generation: u64,
    /// Generation installed at the last complete context handoff.
    authority: u64,
    next_generation: u64,
    next_capability: u64,
    successor_generation: u64,
    capability: u64,
    descriptor: Descriptor,
    deadline: u64,
    saved: [SavedHart; MAX_HARTS],
    supervisor: Option<(usize, Supervisor)>,
}

impl State {
    const fn new() -> Self {
        State {
            phase: RUNNING,
            grant: NO_GRANT,
            current_generation: 0,
            authority: 0,
            next_generation: 1,
            next_capability: 1,
            successor_generation: 0,
            capability: 0,
            descriptor: Descriptor::empty(),
            deadline: 0,
            saved: [SavedHart::empty(); MAX_HARTS],
            supervisor: None,
        }
    }
}

static STATE: Shared<State> = Shared::new(State::new());
static LOCK: AtomicBool = AtomicBool::new(false);

struct Guard;
impl Guard {
    fn try_take() -> Result<Self, Refusal> {
        LOCK.compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
            .map(|_| Guard)
            .map_err(|_| Refusal::Busy(0))
    }

    /// Every hart's actuator loop takes this lock for a moment to poll the
    /// transition deadline. One unlucky compare-exchange must not refuse an
    /// operator's verb or turn a valid successor's call into a fault, so a
    /// taker waits a bounded time. The bound keeps a port verb and a local
    /// ecall that wait on each other from deadlocking.
    fn take() -> Result<Self, Refusal> {
        let deadline = clint::mtime().wrapping_add(clint::us_to_ticks(LOCAL_LOCK_WAIT_US));
        loop {
            if let Ok(guard) = Self::try_take() {
                return Ok(guard);
            }
            if clint::mtime() >= deadline {
                return Err(Refusal::Busy(0));
            }
            // A local constructor may be saving the actuator's CSRs while a
            // port request for a read waits for this same lease.
            let me = csr::hartid();
            if harts::in_actuator(me) {
                harts::service_sysreg(harts::ctl(me));
            }
            core::hint::spin_loop();
        }
    }

    /// The transition state is mutable only while this unique lease is held.
    fn state(&mut self) -> &mut State {
        // SAFETY: `Guard::try_take` is the only constructor and `LOCK` admits one
        // live guard. The returned borrow cannot outlive that guard.
        unsafe { &mut *STATE.as_ptr() }
    }
}
impl Drop for Guard {
    fn drop(&mut self) {
        LOCK.store(false, Ordering::Release);
    }
}

pub enum Refusal {
    /// A local `become` from a context the operator's grant does not name.
    Unauthorized(u64),
    BadState(u64),
    BadArgs(u64),
    Stale(u64),
    HashMismatch(u64),
    AccessFault(u64),
    Busy(u64),
}

/// Allocate the next identity.  `constructor` is `(hart, lifetime_us)` for a
/// local grant, or `None` when only the port may activate.
pub fn prepare(constructor: Option<(usize, u32)>) -> Result<(u64, u64), Refusal> {
    let mut guard = Guard::take()?;
    let state = guard.state();
    if state.phase != RUNNING && state.phase != PREPARED {
        return Err(Refusal::BadState(state.phase as u64));
    }
    let grant = match constructor {
        None => NO_GRANT,
        // The constructor must already be confined: the grant names the world
        // it holds now, and an unconfined hart has no world to split.
        Some((hart, lifetime_us))
            if harts::present(hart)
                && lifetime_us >= DEADLINE_MIN_US
                && pmp::cell_range(harts::ctl(hart).pmpcell()).is_some() =>
        {
            Grant {
                hart,
                world: world_of(hart),
                expiry: clint::mtime().wrapping_add(clint::us_to_ticks(lifetime_us)),
            }
        }
        Some((hart, _)) => return Err(Refusal::BadArgs(hart as u64)),
    };
    let generation = state.next_generation;
    let capability = state.next_capability;
    let next_generation = generation
        .checked_add(1)
        .ok_or(Refusal::BadState(generation))?;
    let next_capability = capability
        .checked_add(1)
        .ok_or(Refusal::BadState(capability))?;
    state.next_generation = next_generation;
    state.next_capability = next_capability;
    state.successor_generation = generation;
    state.capability = capability;
    state.grant = grant;
    state.phase = PREPARED;
    Ok((generation, capability))
}

/// Lease held by an ordinary mutating verb through its actual machine change.
///
/// Checking the phase and then dropping the transition lock before `poke` or
/// `run` leaves a race with local `become` on another hart.
pub struct Mutation(Guard);

impl Mutation {
    pub fn status(&mut self, num: u16) -> Option<u64> {
        match num {
            0x7c4 => Some(self.0.state().phase as u64),
            0x7c5 => Some(self.0.state().authority),
            _ => None,
        }
    }
}

/// Serialize the cross-hart mailbox with context save and restore, including
/// port reads which remain legal through every transition phase.
pub fn inspection() -> Result<Mutation, Refusal> {
    Guard::take().map(Mutation)
}

pub fn ordinary_mutation() -> Result<Mutation, Refusal> {
    let mut guard = Guard::take()?;
    let phase = guard.state().phase;
    if phase == RUNNING || phase == PREPARED {
        Ok(Mutation(guard))
    } else {
        Err(Refusal::BadState(phase as u64))
    }
}

fn park_and_capture(
    state: &mut State,
    descriptor: &Descriptor,
    local_caller: Option<usize>,
) -> Result<(), Refusal> {
    let mut prior = [harts::ST_ABSENT; MAX_HARTS];
    for (hart, slot) in prior.iter_mut().enumerate() {
        if harts::present(hart) {
            if harts::ctl(hart).cmd.load(Ordering::Acquire) != harts::CMD_NONE {
                return Err(Refusal::Busy(hart as u64));
            }
            *slot = harts::ctl(hart).state.load(Ordering::Acquire);
        }
    }
    validate_live_ownership(&prior, descriptor, local_caller)?;
    for (hart, &old_state) in prior.iter().enumerate() {
        if old_state == harts::ST_RUNNING {
            if local_caller == Some(hart) {
                continue;
            }
            match harts::park(hart) {
                Ok(harts::Parked::Done)
                    if harts::ctl(hart).state.load(Ordering::Acquire) == harts::ST_PARKED => {}
                _ => {
                    for (resume, &resume_state) in prior.iter().enumerate() {
                        if resume_state == harts::ST_RUNNING
                            && harts::ctl(resume).state.load(Ordering::Acquire) == harts::ST_PARKED
                        {
                            let (pc, privl) = {
                                let c = harts::ctl(resume);
                                (c.pc(), c.privl())
                            };
                            let _ = harts::run(resume, pc, privl, &[]);
                        }
                    }
                    return Err(Refusal::Busy(hart as u64));
                }
            }
        }
    }
    for (hart, &old_state) in prior.iter().enumerate() {
        if old_state == harts::ST_ABSENT {
            state.saved[hart] = SavedHart::empty();
            continue;
        }
        let c = harts::ctl(hart);
        state.saved[hart] = SavedHart {
            valid: true,
            state: old_state,
            regs: c.regs(),
            pc: c.pc(),
            privl: c.privl(),
            cause: c.cause(),
            tval: c.tval(),
            epc: c.epc(),
            snap_mstatus: c.snap_mstatus(),
            snap_mie: c.snap_mie(),
            snap_mip: c.snap_mip(),
            snap_satp: c.snap_satp(),
            pmpcell: c.pmpcell(),
            pmpio: c.pmpio(),
            pmpshared: c.pmpshared(),
            reported: c.reported.load(Ordering::Acquire),
        };
    }
    Ok(())
}

/// An 8-aligned staging buffer for `__gate_copy`.
///
/// `trap::access_width` picks the transfer width from the operator's address and
/// the length, so a doubleword-wide *read* of operator memory is also a
/// doubleword-wide *store* into whatever the gate handed it as a destination.  A
/// bare `[u8; N]` local is 1-aligned by type: QEMU emulates the misaligned store
/// and nothing is ever noticed, but the U54 cores on the BeagleV-Fire target trap
/// on it, and the trap would surface as a spurious `AccessFault` rollback of a
/// transition that was fine.  `port::TxBuf` is aligned for exactly this reason.
#[repr(C, align(8))]
struct Scratch<const N: usize>([u8; N]);

fn hash_range(start: u64, end: u64) -> Result<[u8; 32], Refusal> {
    let mut at = start;
    let mut hash = crate::sha256::Sha256::new();
    let mut scratch = Scratch([0u8; 256]);
    while at < end {
        let n = ((end - at) as usize).min(scratch.0.len());
        let width = trap::access_width(at, n);
        let got = unsafe { trap::__gate_copy(scratch.0.as_mut_ptr() as u64, at, n, width) };
        if got != n {
            return Err(Refusal::AccessFault(at + got as u64));
        }
        hash.update(&scratch.0[..n]);
        at += n as u64;
    }
    Ok(hash.finish())
}

fn check_recovery(
    caller: usize,
    descriptor_addr: u64,
    descriptor_len: usize,
    recovery_cell: u64,
) -> Result<(), Refusal> {
    let caller_ctl = harts::ctl(caller);
    let caller_cell = caller_ctl.pmpcell();
    let (recovery_start, recovery_end) =
        pmp::ram_range(recovery_cell).ok_or(Refusal::BadArgs(recovery_cell))?;
    let descriptor_end = descriptor_addr
        .checked_add(descriptor_len as u64)
        .ok_or(Refusal::BadArgs(descriptor_addr))?;
    let pc_inside = recovery_start <= caller_ctl.pc() && caller_ctl.pc() < recovery_end;
    let stack_inside = recovery_start < caller_ctl.reg(2) && caller_ctl.reg(2) <= recovery_end;
    let descriptor_inside = recovery_start <= descriptor_addr && descriptor_end <= recovery_end;
    if !pc_inside
        || !stack_inside
        || !descriptor_inside
        || !pmp::contains(caller_cell, recovery_start)
        || !pmp::contains(caller_cell, recovery_end - 1)
    {
        return Err(Refusal::BadArgs(recovery_cell));
    }
    Ok(())
}

fn validate_live_ownership(
    prior: &[u32; MAX_HARTS],
    descriptor: &Descriptor,
    caller: Option<usize>,
) -> Result<(), Refusal> {
    let cell = caller.map_or(descriptor.cell, |h| harts::ctl(h).pmpcell());
    let successor_authority = [cell, descriptor.io_cell, descriptor.shared_cell];
    for (hart, &status) in prior.iter().enumerate() {
        if caller == Some(hart) || status != harts::ST_RUNNING {
            continue;
        }
        let world = world_of(hart);
        if pmp::ram_range(world[0]).is_none() {
            return Err(Refusal::BadArgs(hart as u64));
        }
        for (slot, other) in world.into_iter().enumerate() {
            if other == 0 {
                continue;
            }
            let (other_start, other_end) =
                pmp::cell_range(other).ok_or(Refusal::BadArgs(hart as u64))?;
            for (next, owned) in successor_authority.into_iter().enumerate() {
                if owned == 0 {
                    continue;
                }
                // The port can transfer this target's existing exact auxiliary
                // grants. Never treat live executable RAM as staging space.
                if caller.is_none()
                    && hart == descriptor.hart
                    && next != 0
                    && next == slot
                    && owned == other
                {
                    continue;
                }
                let (owned_start, owned_end) =
                    pmp::cell_range(owned).ok_or(Refusal::BadArgs(owned))?;
                if other_start < owned_end && owned_start < other_end {
                    return Err(Refusal::BadArgs(hart as u64));
                }
            }
        }
    }
    Ok(())
}

fn write_pmp_world(hart: usize, cell: u64, io_cell: u64, shared_cell: u64) -> Result<(), Refusal> {
    harts::sysreg(hart, pmp::SHARED_CSR, true, 0).map_err(|_| Refusal::BadArgs(shared_cell))?;
    harts::sysreg(hart, pmp::IO_CSR, true, 0).map_err(|_| Refusal::BadArgs(io_cell))?;
    harts::sysreg(hart, pmp::CELL_CSR, true, cell).map_err(|_| Refusal::BadArgs(cell))?;
    if io_cell != 0 {
        harts::sysreg(hart, pmp::IO_CSR, true, io_cell).map_err(|_| Refusal::BadArgs(io_cell))?;
    }
    if shared_cell != 0 {
        harts::sysreg(hart, pmp::SHARED_CSR, true, shared_cell)
            .map_err(|_| Refusal::BadArgs(shared_cell))?;
    }
    Ok(())
}

fn install_pmp_world(
    hart: usize,
    cell: u64,
    io_cell: u64,
    shared_cell: u64,
) -> Result<(), Refusal> {
    let ctl = harts::ctl(hart);
    let old = (ctl.pmpcell(), ctl.pmpio(), ctl.pmpshared());
    if let Err(refusal) = write_pmp_world(hart, cell, io_cell, shared_cell) {
        if write_pmp_world(hart, old.0, old.1, old.2).is_err() {
            // The hart is kept out of lower privilege until an operator can
            // inspect/reset it; continuing under a partially known PMP layout
            // would turn a refused transition into an authority change.
            ctl.fail_pmp();
        }
        return Err(refusal);
    }
    Ok(())
}

fn restore_predecessor(state: &mut State, local_caller: Option<usize>) -> Result<(), Refusal> {
    // A previous retry may have resumed part of the predecessor before another
    // hart failed. Re-establish a fully quiescent boundary on every attempt.
    for hart in 0..MAX_HARTS {
        if !state.saved[hart].valid || local_caller == Some(hart) {
            continue;
        }
        if harts::ctl(hart).state.load(Ordering::Acquire) == harts::ST_RUNNING {
            match harts::park(hart) {
                Ok(harts::Parked::Done) => {}
                _ => return Err(Refusal::Busy(hart as u64)),
            }
        }
    }

    if let Some((target, bank)) = state.supervisor {
        supervisor_bank(target, Some(bank))?;
    }
    // No lower-privilege instruction may run while authority and context are
    // being restored. This includes a local caller currently executing its ecall
    // trap in M-mode.
    for hart in 0..MAX_HARTS {
        let saved = state.saved[hart];
        if !saved.valid {
            continue;
        }
        harts::ctl(hart)
            .state
            .store(harts::ST_PARKED, Ordering::Release);
        install_pmp_world(hart, saved.pmpcell, saved.pmpio, saved.pmpshared)
            .map_err(|_| Refusal::BadArgs(hart as u64))?;
    }

    for hart in 0..MAX_HARTS {
        let saved = state.saved[hart];
        if !saved.valid {
            continue;
        }
        let c = harts::ctl(hart);
        c.set_regs(saved.regs);
        c.set_pc(saved.pc);
        c.set_privl(saved.privl);
        c.set_cause(saved.cause);
        c.set_tval(saved.tval);
        c.set_epc(saved.epc);
        c.set_snap_mstatus(saved.snap_mstatus);
        c.set_snap_mie(saved.snap_mie);
        c.set_snap_mip(saved.snap_mip);
        c.set_snap_satp(saved.snap_satp);
        c.reported.store(saved.reported, Ordering::Release);
        c.state.store(
            if saved.state == harts::ST_FROZEN {
                harts::ST_FROZEN
            } else {
                harts::ST_PARKED
            },
            Ordering::Release,
        );
    }
    for hart in 0..MAX_HARTS {
        let saved = state.saved[hart];
        if saved.valid
            && saved.state == harts::ST_RUNNING
            && local_caller != Some(hart)
            && harts::run(hart, saved.pc, saved.privl, &[]).is_err()
        {
            // Bring back any predecessor harts already resumed during this
            // attempt. Saved images remain intact, so the next timeout poll
            // can retry from a quiescent boundary.
            for prior in 0..hart {
                if state.saved[prior].valid
                    && state.saved[prior].state == harts::ST_RUNNING
                    && local_caller != Some(prior)
                    && harts::ctl(prior).state.load(Ordering::Acquire) == harts::ST_RUNNING
                {
                    let _ = harts::park(prior);
                }
            }
            return Err(Refusal::Busy(hart as u64));
        }
    }
    if let Some(hart) = local_caller {
        harts::ctl(hart)
            .state
            .store(harts::ST_RUNNING, Ordering::Release);
    }
    for saved in &mut state.saved {
        *saved = SavedHart::empty();
    }
    state.phase = RUNNING;
    state.authority = state.current_generation;
    state.supervisor = None;
    state.successor_generation = 0;
    state.capability = 0;
    state.grant = NO_GRANT;
    state.descriptor = Descriptor::empty();
    state.deadline = 0;
    Ok(())
}

fn stage_successor(descriptor: Descriptor) -> Result<harts::StagedRun, Refusal> {
    let hart = descriptor.hart;
    supervisor_bank(hart, Some(Supervisor::default()))?;
    let (cell_start, _) =
        pmp::cell_range(descriptor.cell).ok_or(Refusal::BadArgs(descriptor.cell))?;
    install_pmp_world(
        hart,
        descriptor.cell,
        // Device authority is the transaction's irreversible-effect boundary.
        // The provisional successor gets sealed RAM and shared semantic state,
        // but not MMIO. Its local acknowledgement installs this already
        // validated range atomically before returning to lower privilege.
        0,
        descriptor.shared_cell,
    )?;
    let c = harts::ctl(hart);
    c.set_regs([0; 32]);
    c.set_reg(2, descriptor.sp);
    c.set_reg(10, descriptor.capsule_addr);
    c.set_reg(11, descriptor.generation);
    c.set_reg(12, descriptor.capsule_len as u64);
    c.set_reg(13, cell_start);
    c.set_pc(descriptor.pc);
    c.set_privl(descriptor.privl);
    c.set_cause(0);
    c.set_tval(0);
    c.set_epc(0);
    c.set_snap_mstatus(0);
    c.set_snap_mie(0);
    c.set_snap_mip(0);
    c.set_snap_satp(0);
    harts::stage_run(hart, descriptor.pc, descriptor.privl, &[])
        .map_err(|_| Refusal::Busy(hart as u64))
}

fn activate_locked(
    state: &mut State,
    body: &[u8],
    local_caller: Option<usize>,
) -> Result<(), Refusal> {
    let (capability, descriptor) = Descriptor::parse(body)?;
    if state.phase != PREPARED {
        return Err(Refusal::BadState(state.phase as u64));
    }
    if capability != state.capability {
        return Err(Refusal::Stale(capability));
    }
    let (start, end) = descriptor.validate(state.successor_generation)?;
    park_and_capture(state, &descriptor, local_caller)?;
    let got = match hash_range(start, end) {
        Ok(got) => got,
        Err(refusal) => {
            restore_predecessor(state, local_caller)?;
            return Err(refusal);
        }
    };
    if got != descriptor.cell_hash {
        restore_predecessor(state, local_caller)?;
        return Err(Refusal::HashMismatch(port::get64(&got, 0)));
    }
    state.supervisor = match supervisor_bank(descriptor.hart, None) {
        Ok(bank) => Some((descriptor.hart, bank)),
        Err(refusal) => {
            restore_predecessor(state, local_caller)?;
            return Err(refusal);
        }
    };
    state.descriptor = descriptor;
    state.phase = PROVISIONAL;
    state.deadline = clint::mtime().wrapping_add(clint::us_to_ticks(descriptor.deadline_us));
    if let Some(hart) = local_caller {
        harts::ctl(hart)
            .state
            .store(harts::ST_PARKED, Ordering::Release);
    }
    // Hold the lease through the target's resume confirmation. A port ack
    // cannot make a launch irreversible before it has happened.
    if let Err(refusal) = stage_successor(descriptor).and_then(|staged| {
        harts::commit_run(staged).map_err(|_| Refusal::Busy(descriptor.hart as u64))
    }) {
        restore_predecessor(state, local_caller)?;
        return Err(refusal);
    }
    state.authority = descriptor.generation;
    if let Some(hart) = local_caller {
        // Success never returns through the ecall. If the provisional world
        // later times out, however, the predecessor must continue *after* the
        // consumed invocation rather than replaying its now-stale capability.
        state.saved[hart].pc = state.saved[hart].pc.wrapping_add(4);
        state.saved[hart].epc = state.saved[hart].epc.wrapping_add(4);
    }
    Ok(())
}

pub fn activate(body: &[u8]) -> Result<(), Refusal> {
    let mut guard = Guard::take()?;
    if !harts::in_actuator(csr::hartid()) {
        return Err(Refusal::Busy(csr::hartid() as u64));
    }
    activate_locked(guard.state(), body, None)
}

pub fn activate_local(
    capability: u64,
    descriptor_addr: u64,
    descriptor_len: usize,
    recovery_cell: u64,
) -> Result<(), Refusal> {
    let caller = csr::hartid();
    {
        // Bounded wait, as for `ack_local`: the actuator's timeout poll holds
        // this lease for an instant on every turn, and losing one
        // compare-exchange to it must not freeze an authorized constructor.
        let mut guard = Guard::take()?;
        // Authority first, before anything the caller supplied is read.  A
        // refusal here changes nothing: the prepared identity and its grant
        // stay exactly as the operator left them.
        let grant = guard.state().grant;
        if grant.hart != caller || grant.world != world_of(caller) {
            return Err(Refusal::Unauthorized(caller as u64));
        }
        if clint::mtime() >= grant.expiry {
            return Err(Refusal::Stale(capability));
        }
        if descriptor_len != DESCRIPTOR_LEN {
            return Err(Refusal::BadArgs(descriptor_len as u64));
        }
        // Check the entire source range before any M-mode load.
        check_recovery(caller, descriptor_addr, descriptor_len, recovery_cell)?;
        // 8-aligned, so the descriptor lands at `body.0[8..]` — also 8-aligned —
        // whatever width `access_width` picks.  See `Scratch`.
        let mut body = Scratch([0u8; ACTIVATE_MAX_LEN]);
        port::put64(&mut body.0, 0, capability);
        let width = trap::access_width(descriptor_addr, descriptor_len);
        let got = unsafe {
            trap::__gate_copy(
                body.0[8..].as_mut_ptr() as u64,
                descriptor_addr,
                descriptor_len,
                width,
            )
        };
        if got != descriptor_len {
            return Err(Refusal::AccessFault(descriptor_addr + got as u64));
        }
        let body = &body.0[..8 + descriptor_len];
        let (_, descriptor) = Descriptor::parse(body)?;
        if harts::ctl(caller).state.load(Ordering::Acquire) != harts::ST_RUNNING
            || !pmp::partitions(grant.world[0], recovery_cell, descriptor.cell)
            || grant.world[1] != descriptor.io_cell
            || grant.world[2] != descriptor.shared_cell
        {
            return Err(Refusal::BadArgs(grant.world[0]));
        }
        activate_locked(guard.state(), body, Some(caller))
    }
}

pub fn ack(generation: u64) -> Result<(), Refusal> {
    let mut guard = Guard::take()?;
    let state = guard.state();
    if state.phase != PROVISIONAL {
        return Err(Refusal::BadState(state.phase as u64));
    }
    if generation != state.successor_generation {
        return Err(Refusal::Stale(generation));
    }
    if clint::mtime() >= state.deadline {
        return Err(Refusal::BadState(PROVISIONAL as u64));
    }
    if state.descriptor.io_cell != 0 {
        // Installing PMP on a running remote hart would race its execution.
        // I/O-bearing successors must acknowledge from their own ecall trap.
        return Err(Refusal::BadArgs(state.descriptor.io_cell));
    }
    state.phase = ACKNOWLEDGED;
    state.deadline = 0;
    Ok(())
}

/// Acknowledge from the provisional successor while its hart is trapped here.
///
/// The descriptor's I/O range was structurally validated before activation but
/// deliberately withheld. No lower-privilege instruction executes between the
/// PMP write and ending the rollback window.
pub fn ack_local(generation: u64) -> Result<(), Refusal> {
    let mut guard = Guard::take()?;
    let hart = csr::hartid();
    let state = guard.state();
    if state.phase != PROVISIONAL {
        return Err(Refusal::BadState(state.phase as u64));
    }
    if generation != state.successor_generation {
        return Err(Refusal::Stale(generation));
    }
    if clint::mtime() >= state.deadline {
        return Err(Refusal::BadState(PROVISIONAL as u64));
    }
    if hart != state.descriptor.hart {
        return Err(Refusal::BadArgs(hart as u64));
    }
    let c = harts::ctl(hart);
    if c.pmpcell() != state.descriptor.cell
        || c.pmpio() != 0
        || c.pmpshared() != state.descriptor.shared_cell
    {
        return Err(Refusal::BadArgs(state.descriptor.io_cell));
    }
    if !pmp::install(c.pmpcell(), state.descriptor.io_cell, c.pmpshared()) {
        // PMP fields are WARL. A rounded/refused grant must leave the candidate
        // on the exact provisional layout, even though this ecall will freeze.
        if !pmp::install(c.pmpcell(), 0, c.pmpshared()) {
            c.fail_pmp();
        }
        return Err(Refusal::BadArgs(state.descriptor.io_cell));
    }
    c.set_pmpio(state.descriptor.io_cell);
    state.phase = ACKNOWLEDGED;
    state.deadline = 0;
    Ok(())
}

fn clear_parked(hart: usize) -> Result<(), Refusal> {
    if !harts::present(hart) {
        return Ok(());
    }
    if harts::ctl(hart).state.load(Ordering::Acquire) == harts::ST_RUNNING {
        return Err(Refusal::Busy(hart as u64));
    }
    install_pmp_world(hart, 0, 0, 0).map_err(|_| Refusal::BadArgs(hart as u64))?;
    supervisor_bank(hart, Some(Supervisor::default()))?;
    let c = harts::ctl(hart);
    c.set_regs([0; 32]);
    c.set_pc(0);
    c.set_privl(1);
    c.set_cause(0);
    c.set_tval(0);
    c.set_epc(0);
    c.set_snap_mstatus(0);
    c.set_snap_mie(0);
    c.set_snap_mip(0);
    c.set_snap_satp(0);
    c.reported.store(0, Ordering::Release);
    c.state.store(harts::ST_PARKED, Ordering::Release);
    Ok(())
}

pub fn finalize(generation: u64) -> Result<(), Refusal> {
    let mut guard = Guard::take()?;
    let state = guard.state();
    if state.phase != ACKNOWLEDGED {
        return Err(Refusal::BadState(state.phase as u64));
    }
    if generation != state.successor_generation {
        return Err(Refusal::Stale(generation));
    }
    for hart in 0..MAX_HARTS {
        if hart != state.descriptor.hart {
            clear_parked(hart)?;
        }
    }
    for hart in 0..MAX_HARTS {
        state.saved[hart] = SavedHart::empty();
    }
    state.current_generation = generation;
    state.supervisor = None;
    state.successor_generation = 0;
    state.capability = 0;
    state.grant = NO_GRANT;
    state.descriptor = Descriptor::empty();
    state.phase = RUNNING;
    Ok(())
}

pub fn poll_timeout() {
    let Ok(mut guard) = Guard::try_take() else {
        return;
    };
    let state = guard.state();
    if state.phase == PROVISIONAL && clint::mtime() >= state.deadline {
        // Failure leaves the state provisional and every successfully reached
        // hart parked. The next actuator turn retries; no phase is advanced on a
        // partial rollback.
        let _ = restore_predecessor(state, None);
    }
}
