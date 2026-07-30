//! Protecting the trusted base with no page tables at all (DESIGN.md §4).
//!
//! > "The gate runs in M-mode; its range is locked with **PMP**, so protecting the
//! > TCB needs *no page tables at all*. Paging is purely an operator recipe."
//!
//! Three top-of-range entries do the whole job.  The ordinary, trusted layout is:
//!
//! ```text
//!   pmpaddr0 = __gate_start >> 2   cfg = TOR | R W X    ->  [0, gate_start)      allowed
//!   pmpaddr1 = __gate_end   >> 2   cfg = TOR | ------   ->  [gate_start, end)    DENIED
//!   pmpaddr2 = all ones            cfg = TOR | R W X    ->  [gate_end, top)      allowed
//! ```
//!
//! **The `L` bit is deliberately not set, and that needs justifying** in a file
//! this size, because "locked" is what the design section is called.
//!
//! `L` does not mean "enforced". It means "enforced *against M-mode too*, and
//! immutable until reset". Setting it on entry 1 would deny the gate access to
//! its own code and data, and the next instruction fetch would fault forever.
//! What actually protects the gate from S/U-mode is that the entry exists at all:
//! PMP is checked on every S/U access, and `pmpcfg`/`pmpaddr` are M-mode CSRs
//! that no S-mode code can reach.
//!
//! So the only thing `L` would defend against is *untrusted M-mode code*, and
//! there is none: `verbs::run` refuses to place a hart at M-mode under the
//! recoverable constitution (see `harts.rs`). The protection argument closes
//! without `L`, and with `L` the gate would not run.
//!
//! **What this does not protect against.** PMP constrains the CPU, not devices. A
//! DMA-capable device delegated to an untrusted job writes wherever its
//! descriptors say, gate range included. DESIGN.md §7 and §12 both say so; M1
//! delegates no DMA device, and M6 is where an IOMMU has to answer for it.
//!
//! M3 adds one structural control, not raw PMP access: `pmpcell` names one
//! aligned power-of-two RAM range for one hart. Its encoding is
//! `base | log2(size)` (the low six bits carry the exponent), with zero meaning
//! the ordinary layout. Stage II adds optional `pmpio` and `pmpshared` ranges
//! with RW but no execute permission. Every address outside those named cells
//! is denied. This is mechanism, not an allocator: the operator still chooses
//! the ranges and must quiesce DMA. Local transition is narrower still: it
//! accepts only an exact recovery/successor RAM partition, transfers the same
//! auxiliary cells, and rejects every overlapping live hart authority.

use core::arch::asm;

use crate::platform::gate_range;

/// `pmpcfg` permission bits.
const R: u8 = 1 << 0;
const W: u8 = 1 << 1;
const X: u8 = 1 << 2;
/// Address-matching mode: top of range, i.e. `[pmpaddr[i-1], pmpaddr[i])`.
const TOR: u8 = 1 << 3;

/// Synthetic `sysreg` number for the structurally checked per-hart cell.
///
/// This is in RISC-V's custom M-mode CSR range, but is intercepted by the gate:
/// no instruction attempts to access a hardware CSR at this number.
pub const CELL_CSR: u16 = 0x7c0;
/// Optional second checked cell for non-executable MMIO during Stage II.
pub const IO_CSR: u16 = 0x7c1;
/// Optional non-executable cell whose bytes survive predecessor rollback.
pub const SHARED_CSR: u16 = 0x7c2;

const CELL_MIN_SHIFT: u32 = 12;
const CELL_SHIFT_MASK: u64 = 0x3f;

/// Decode and validate `base | log2(size)`.
///
/// Power-of-two cells make the entire range machine-checkable in one 64-bit
/// write.  Requiring page alignment is a representational constraint, not a
/// claim that the gate knows what a page or a RAM bank is.
pub fn cell_range(setting: u64) -> Option<(u64, u64)> {
    if setting == 0 {
        return None;
    }
    let shift = (setting & CELL_SHIFT_MASK) as u32;
    if !(CELL_MIN_SHIFT..64).contains(&shift) {
        return None;
    }
    let size = 1u64.checked_shl(shift)?;
    let start = setting & !CELL_SHIFT_MASK;
    if start & (size - 1) != 0 {
        return None;
    }
    let end = start.checked_add(size)?;
    let (gate_start, gate_end) = gate_range();
    if start < gate_end && end > gate_start {
        return None;
    }
    Some((start, end))
}

pub fn contains(setting: u64, addr: u64) -> bool {
    cell_range(setting).is_some_and(|(start, end)| start <= addr && addr < end)
}

/// Whether two checked cells exactly and without overlap cover one parent cell.
///
/// Stage-II local replacement uses this to split one constructor authority
/// cell into an old-world recovery half and a successor staging half. Requiring
/// an exact cover leaves no unnamed byte whose ownership changes implicitly.
pub fn partitions(parent: u64, left: u64, right: u64) -> bool {
    let (
        Some((parent_start, parent_end)),
        Some((left_start, left_end)),
        Some((right_start, right_end)),
    ) = (cell_range(parent), cell_range(left), cell_range(right))
    else {
        return false;
    };
    (left_start == parent_start && left_end == right_start && right_end == parent_end)
        || (right_start == parent_start && right_end == left_start && left_end == parent_end)
}

fn write_layout3(a0: u64, a1: u64, a2: u64, cfg0: u8, cfg1: u8, cfg2: u8) -> bool {
    let pmpcfg0 = cfg0 as u64 | ((cfg1 as u64) << 8) | ((cfg2 as u64) << 16);
    unsafe {
        // Addresses before config: an entry is inert until its cfg names a mode,
        // and this code executes in M-mode, which these unlocked entries do not
        // constrain while the layout is changing.
        asm!("csrw 0x3b0, {0}", in(reg) a0, options(nomem, nostack));
        asm!("csrw 0x3b1, {0}", in(reg) a1, options(nomem, nostack));
        asm!("csrw 0x3b2, {0}", in(reg) a2, options(nomem, nostack));
        asm!("csrw 0x3a0, {0}", in(reg) pmpcfg0, options(nomem, nostack));
    }
    crate::csr::read(0x3b0) == Some(a0)
        && crate::csr::read(0x3b1) == Some(a1)
        && crate::csr::read(0x3b2) == Some(a2)
        && crate::csr::read(0x3a0).is_some_and(|got| got & 0xff_ffff == pmpcfg0)
}

fn write_layout5(addrs: [u64; 5], cfgs: [u8; 5]) -> bool {
    let pmpcfg0 = cfgs
        .iter()
        .enumerate()
        .fold(0u64, |word, (i, cfg)| word | ((*cfg as u64) << (8 * i)));
    unsafe {
        asm!("csrw 0x3b0, {0}", in(reg) addrs[0], options(nomem, nostack));
        asm!("csrw 0x3b1, {0}", in(reg) addrs[1], options(nomem, nostack));
        asm!("csrw 0x3b2, {0}", in(reg) addrs[2], options(nomem, nostack));
        asm!("csrw 0x3b3, {0}", in(reg) addrs[3], options(nomem, nostack));
        asm!("csrw 0x3b4, {0}", in(reg) addrs[4], options(nomem, nostack));
        asm!("csrw 0x3a0, {0}", in(reg) pmpcfg0, options(nomem, nostack));
    }
    addrs
        .iter()
        .enumerate()
        .all(|(i, want)| crate::csr::read(0x3b0 + i as u16) == Some(*want))
        && crate::csr::read(0x3a0).is_some_and(|got| got & 0xff_ffff_ffff == pmpcfg0)
}

fn write_layout7(addrs: [u64; 7], cfgs: [u8; 7]) -> bool {
    let pmpcfg0 = cfgs
        .iter()
        .enumerate()
        .fold(0u64, |word, (i, cfg)| word | ((*cfg as u64) << (8 * i)));
    unsafe {
        asm!("csrw 0x3b0, {0}", in(reg) addrs[0], options(nomem, nostack));
        asm!("csrw 0x3b1, {0}", in(reg) addrs[1], options(nomem, nostack));
        asm!("csrw 0x3b2, {0}", in(reg) addrs[2], options(nomem, nostack));
        asm!("csrw 0x3b3, {0}", in(reg) addrs[3], options(nomem, nostack));
        asm!("csrw 0x3b4, {0}", in(reg) addrs[4], options(nomem, nostack));
        asm!("csrw 0x3b5, {0}", in(reg) addrs[5], options(nomem, nostack));
        asm!("csrw 0x3b6, {0}", in(reg) addrs[6], options(nomem, nostack));
        asm!("csrw 0x3a0, {0}", in(reg) pmpcfg0, options(nomem, nostack));
    }
    addrs
        .iter()
        .enumerate()
        .all(|(i, want)| crate::csr::read(0x3b0 + i as u16) == Some(*want))
        && crate::csr::read(0x3a0).is_some_and(|got| got & 0xff_ffff_ffff_ffff == pmpcfg0)
}

/// Install the gate's own protection.  Called once per hart at boot, because PMP
/// is per-hart state and a hart with no PMP entries grants S/U mode nothing at
/// all — which would be safe but useless.
pub fn lock() -> bool {
    let (start, end) = gate_range();

    // Entry 0 ends where the gate begins: everything below is open.
    let a0 = start >> 2;
    // Entry 1 ends where the gate ends: the gate's own range, no permissions.
    let a1 = end >> 2;
    // Entry 2 covers the rest of the address space.  All ones rather than a
    // computed top: there is no "top of RAM" the gate is entitled to know.
    let a2 = u64::MAX >> 2;

    write_layout3(a0, a1, a2, TOR | R | W | X, TOR, TOR | R | W | X)
}

/// Install the desired lower-privilege world on the current hart.
///
/// Only a validated setting reaches this function.  Keeping zero as the trusted
/// layout makes clearing a cell explicit and restores the M1 behaviour exactly.
pub fn install(setting: u64, io_setting: u64, shared_setting: u64) -> bool {
    if setting == 0 {
        return io_setting == 0 && shared_setting == 0 && lock();
    }
    let Some((start, end)) = cell_range(setting) else {
        return false;
    };
    if io_setting == 0 && shared_setting == 0 {
        return write_layout3(
            start >> 2,
            end >> 2,
            u64::MAX >> 2,
            TOR,
            TOR | R | W | X,
            TOR,
        );
    }
    if io_setting == 0 || shared_setting == 0 {
        let auxiliary = if io_setting != 0 {
            io_setting
        } else {
            shared_setting
        };
        let Some((aux_start, aux_end)) = cell_range(auxiliary) else {
            return false;
        };
        if start < aux_end && aux_start < end {
            return false;
        }
        let (low_start, low_end, low_perm, high_start, high_end, high_perm) = if aux_start < start {
            (aux_start, aux_end, R | W, start, end, R | W | X)
        } else {
            (start, end, R | W | X, aux_start, aux_end, R | W)
        };
        return write_layout5(
            [
                low_start >> 2,
                low_end >> 2,
                high_start >> 2,
                high_end >> 2,
                u64::MAX >> 2,
            ],
            [TOR, TOR | low_perm, TOR, TOR | high_perm, TOR],
        );
    }
    let Some((io_start, io_end)) = cell_range(io_setting) else {
        return false;
    };
    let Some((shared_start, shared_end)) = cell_range(shared_setting) else {
        return false;
    };
    let mut ranges = [
        (start, end, R | W | X),
        (io_start, io_end, R | W),
        (shared_start, shared_end, R | W),
    ];
    ranges.sort_unstable_by_key(|range| range.0);
    if ranges[0].1 > ranges[1].0 || ranges[1].1 > ranges[2].0 {
        return false;
    }
    write_layout7(
        [
            ranges[0].0 >> 2,
            ranges[0].1 >> 2,
            ranges[1].0 >> 2,
            ranges[1].1 >> 2,
            ranges[2].0 >> 2,
            ranges[2].1 >> 2,
            u64::MAX >> 2,
        ],
        [
            TOR,
            TOR | ranges[0].2,
            TOR,
            TOR | ranges[1].2,
            TOR,
            TOR | ranges[2].2,
            TOR,
        ],
    )
}

/// What the gate protected, for `hello` and for a mind auditing its own TCB.
pub fn protected() -> (u64, u64) {
    gate_range()
}
