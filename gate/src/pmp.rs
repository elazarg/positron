//! Protecting the trusted base with no page tables at all (DESIGN.md §4).
//!
//! > "The gate runs in M-mode; its range is locked with **PMP**, so protecting the
//! > TCB needs *no page tables at all*. Paging is purely an operator recipe."
//!
//! Top-of-range entries do the whole job.  The ordinary, trusted layout opens
//! everything except the gate image and the devices the gate lives through
//! (`platform::RESERVED`).  On QEMU `virt` that is eleven entries:
//!
//! ```text
//!   [0, 0x10_1000)               DENIED     reset ROM and power-off finisher
//!   [0x10_1000, CLINT)           allowed
//!   [CLINT, CLINT + 0xBFF8)      DENIED     msip and mtimecmp: the comeback
//!   [CLINT + 0xBFF8, + 64K)      read-only  mtime: anyone may tell the time
//!   [.., PLIC)                   allowed
//!   [PLIC, claim)                DENIED
//!   [claim, claim + 4)           read/write this hart's S claim/complete
//!   [claim + 4, UART0 + 4K)      DENIED     remaining PLIC and port
//!   [.., gate_start)             allowed
//!   [gate_start, gate_end)       DENIED
//!   [gate_end, top)              allowed
//! ```
//!
//! Until this layout existed the last three lines were the whole table, and
//! one S-mode store to `mtimecmp` or the UART's modem-control register took
//! the machine away from the operator until reset.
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
//! is denied, and no cell may overlap a reserved device or the image. This is mechanism, not an allocator: the operator still chooses
//! the ranges and must quiesce DMA. Local transition is narrower still: it
//! accepts only an exact recovery/successor RAM partition, transfers the same
//! auxiliary cells, and rejects every overlapping live hart authority.

use crate::platform::{gate_range, supervisor_claim, PMP_ENTRIES, RAM, RESERVED};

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
    if end > PMP_TOP << 2 {
        return None;
    }
    let (gate_start, gate_end) = gate_range();
    if (start < gate_end && end > gate_start) || device(start, end).is_some() {
        return None;
    }
    Some((start, end))
}

pub fn ram_range(setting: u64) -> Option<(u64, u64)> {
    cell_range(setting).filter(|&(start, end)| RAM.start <= start && end <= RAM.end)
}

/// The base of the reserved device range `[start, end)` touches, if any.
pub fn device(start: u64, end: u64) -> Option<u64> {
    RESERVED
        .iter()
        .find(|range| start < range.1 && end > range.0)
        .map(|range| range.0)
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

// RV64 pmpaddr encodes physical bits 55:2 (Privileged ISA §3.7).
// Reserved high bits can read as zero. Keep exact WARL readback.
const PMP_TOP: u64 = (1u64 << 54) - 1;

/// Program TOR entries `0..addrs.len()` and switch every later entry off.
///
/// Addresses before config: an entry is inert until its cfg names a mode, and
/// this code executes in M-mode, which these unlocked entries do not constrain
/// while the layout is changing.  Every register is read back, because PMP
/// fields are WARL and a rounded range is a different authority.
fn write_layout(addrs: &[u64], cfgs: &[u8]) -> bool {
    let mut words = [0u64; 2];
    let mut exact = true;
    for (i, (&addr, &cfg)) in addrs.iter().zip(cfgs).enumerate() {
        exact &= crate::csr::write_raw(0x3b0 + i as u16, addr) == Some(addr);
        words[i / 8] |= (cfg as u64) << (8 * (i % 8));
    }
    let accepted = exact
        && crate::csr::write_raw(0x3a0, words[0]) == Some(words[0])
        && (PMP_ENTRIES <= 8 || crate::csr::write_raw(0x3a2, words[1]) == Some(words[1]));
    crate::csr::translation_fence();
    accepted
}

/// Install the gate's own protection.  Called once per hart at boot, because PMP
/// is per-hart state and a hart with no PMP entries grants S/U mode nothing at
/// all — which would be safe but useless.
pub fn lock() -> bool {
    let mut addrs = [0u64; PMP_ENTRIES];
    let mut cfgs = [0u8; PMP_ENTRIES];
    let (mut n, mut open_from) = (0, 0);
    let (gate_start, gate_end) = gate_range();
    for &(start, end, perm) in RESERVED.iter().chain(&[(gate_start, gate_end, 0)]) {
        if start != open_from {
            (addrs[n], cfgs[n]) = (start >> 2, TOR | R | W | X);
            n += 1;
        }
        let claim = supervisor_claim();
        if start <= claim && claim + 4 <= end {
            (addrs[n], cfgs[n]) = (claim >> 2, TOR);
            (addrs[n + 1], cfgs[n + 1]) = ((claim + 4) >> 2, TOR | R | W);
            n += 2;
        }
        (addrs[n], cfgs[n]) = (end >> 2, TOR | perm);
        n += 1;
        open_from = end;
    }
    // All ones rather than a computed top: there is no "top of RAM" the gate
    // is entitled to know.
    (addrs[n], cfgs[n]) = (PMP_TOP, TOR | R | W | X);
    write_layout(&addrs[..=n], &cfgs[..=n])
}

/// Install the desired lower-privilege world on the current hart.
///
/// Only a validated setting reaches this function.  Keeping zero as the trusted
/// layout makes clearing a cell explicit and restores the M1 behaviour exactly.
pub fn install(setting: u64, io_setting: u64, shared_setting: u64) -> bool {
    if setting == 0 {
        return io_setting == 0 && shared_setting == 0 && lock();
    }
    // Up to three named cells, ascending, each preceded by a denied gap and
    // followed by a final denied remainder.
    let mut ranges = [(0u64, 0u64, 0u8); 3];
    let mut count = 0;
    // Ordinary direct reflexes can explicitly name their S claim page.
    // Expose only the claim word. A transition's shared cell always has to
    // pass ram_range independently before reaching this install path.
    let claim = supervisor_claim();
    let shared = if shared_setting == ((claim & !4095) | 12) {
        Some((claim, claim + 4))
    } else {
        ram_range(shared_setting)
    };
    for (cell, span, perm) in [
        (setting, ram_range(setting), R | W | X),
        (io_setting, cell_range(io_setting), R | W),
        (shared_setting, shared, R | W),
    ] {
        if cell == 0 {
            continue;
        }
        let Some((start, end)) = span else {
            return false;
        };
        ranges[count] = (start, end, perm);
        count += 1;
    }
    let ranges = &mut ranges[..count];
    ranges.sort_unstable_by_key(|range| range.0);
    if ranges.windows(2).any(|pair| pair[0].1 > pair[1].0) {
        return false;
    }
    let mut addrs = [PMP_TOP; 7];
    let mut cfgs = [TOR; 7];
    for (i, &(start, end, perm)) in ranges.iter().enumerate() {
        addrs[2 * i] = start >> 2;
        addrs[2 * i + 1] = end >> 2;
        cfgs[2 * i + 1] = TOR | perm;
    }
    write_layout(&addrs[..=2 * count], &cfgs[..=2 * count])
}
