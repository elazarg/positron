//! The one timer, and the IPI — the whole mechanism of the sovereignty invariant.
//!
//! DESIGN.md §3: "A watchdog tick (default 100 ms, adjustable within [1 ms, 10 s],
//! never off) runs the actuator loop regardless of what is executing ... Nothing
//! installable can lock the operator out."
//!
//! That guarantee reduces to one hardware fact: `mtimecmp` and `mie` are M-mode
//! CSRs. S-mode code can clear `sstatus.SIE` and zero `sie` and spin with
//! interrupts off as hard as it likes; none of that touches `mie.MTIE`, and an
//! interrupt is taken whenever the current privilege is lower than M. So the
//! timer always lands, and the gate always comes back.
//!
//! The gate keeps exactly this: one timer per hart and the software interrupt it
//! uses to summon a hart. Anti-requirement §9.6 permits "the port transport and
//! its one timer" and nothing else, and there is nothing else here.

use core::ptr::{read_volatile, write_volatile};

use crate::platform::{CLINT, TIMEBASE_HZ};

const MSIP: usize = 0x0000;
const MTIMECMP: usize = 0x4000;
const MTIME: usize = 0xBFF8;

/// Clamps from `harness/protocol/schema.py`.  Mirrored, not invented here: the
/// mind and the gate must agree on what `tick` will do before it is called.
pub const TICK_MIN_US: u32 = 1_000;
pub const TICK_MAX_US: u32 = 10_000_000;
pub const TICK_DEFAULT_US: u32 = 100_000;

#[inline]
pub fn mtime() -> u64 {
    unsafe { read_volatile((CLINT + MTIME) as *const u64) }
}

#[inline]
pub fn set_mtimecmp(hart: usize, when: u64) {
    unsafe { write_volatile((CLINT + MTIMECMP + 8 * hart) as *mut u64, when) }
}

#[inline]
pub fn send_ipi(hart: usize) {
    unsafe { write_volatile((CLINT + MSIP + 4 * hart) as *mut u32, 1) }
}

#[inline]
pub fn clear_ipi(hart: usize) {
    unsafe { write_volatile((CLINT + MSIP + 4 * hart) as *mut u32, 0) }
}

/// Microseconds to timer ticks.  Integer maths only: the gate has no FPU state
/// to save and is not going to acquire one for arithmetic it does once a tick.
#[inline]
pub fn us_to_ticks(us: u32) -> u64 {
    (TIMEBASE_HZ / 1_000_000) * us as u64
}

/// Arm this hart's watchdog `period_us` from *now*.
///
/// Deliberately relative to `mtime()` rather than to the previous deadline: if a
/// hart was held off long enough to miss a deadline, the gate wants the next
/// comeback one period away, not a backlog of expired ones that would spin the
/// trap handler.
#[inline]
pub fn arm(hart: usize, period_us: u32) {
    set_mtimecmp(hart, mtime().wrapping_add(us_to_ticks(period_us)));
}

/// Push a hart's deadline out of reach.  Used when a hart parks: a parked hart
/// needs no comeback, and leaving `mtimecmp` expired would keep `mip.MTIP` set,
/// which makes `wfi` return immediately and turns a parked hart into a spin.
#[inline]
pub fn disarm(hart: usize) {
    set_mtimecmp(hart, u64::MAX);
}

/// Clamp a requested period into the sovereignty window.
///
/// `tick` can move the watchdog but can never switch it off, and this function is
/// where that is true. Zero, and anything below a millisecond, becomes
/// `TICK_MIN_US`; anything above ten seconds becomes `TICK_MAX_US`. The verb
/// replies with what it actually installed (see `verbs.rs`), so an operator who
/// asked for something impossible is told, rather than left believing it.
#[inline]
pub fn clamp(period_us: u32) -> u32 {
    if period_us < TICK_MIN_US {
        TICK_MIN_US
    } else if period_us > TICK_MAX_US {
        TICK_MAX_US
    } else {
        period_us
    }
}
