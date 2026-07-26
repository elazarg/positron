//! Protecting the trusted base with no page tables at all (DESIGN.md §4).
//!
//! > "The gate runs in M-mode; its range is locked with **PMP**, so protecting the
//! > TCB needs *no page tables at all*. Paging is purely an operator recipe."
//!
//! Three top-of-range entries do the whole job:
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

use core::arch::asm;

use crate::platform::gate_range;

/// `pmpcfg` permission bits.
const R: u8 = 1 << 0;
const W: u8 = 1 << 1;
const X: u8 = 1 << 2;
/// Address-matching mode: top of range, i.e. `[pmpaddr[i-1], pmpaddr[i])`.
const TOR: u8 = 1 << 3;

/// Install the gate's own protection.  Called once per hart at boot, because PMP
/// is per-hart state and a hart with no PMP entries grants S/U mode nothing at
/// all — which would be safe but useless.
pub fn lock() {
    let (start, end) = gate_range();

    // Entry 0 ends where the gate begins: everything below is open.
    let a0 = start >> 2;
    // Entry 1 ends where the gate ends: the gate's own range, no permissions.
    let a1 = end >> 2;
    // Entry 2 covers the rest of the address space.  All ones rather than a
    // computed top: there is no "top of RAM" the gate is entitled to know.
    let a2 = u64::MAX >> 2;

    let cfg0 = (TOR | R | W | X) as u64;
    let cfg1 = (TOR) as u64; // matched, and nothing permitted
    let cfg2 = (TOR | R | W | X) as u64;
    let pmpcfg0 = cfg0 | (cfg1 << 8) | (cfg2 << 16);

    unsafe {
        // Addresses before config: an entry is inert until its cfg names a mode,
        // so writing addresses first can never leave a half-formed window that
        // denies the gate its own code between two instructions.
        asm!("csrw 0x3b0, {0}", in(reg) a0, options(nomem, nostack));
        asm!("csrw 0x3b1, {0}", in(reg) a1, options(nomem, nostack));
        asm!("csrw 0x3b2, {0}", in(reg) a2, options(nomem, nostack));
        asm!("csrw 0x3a0, {0}", in(reg) pmpcfg0, options(nomem, nostack));
    }
}

/// What the gate protected, for `hello` and for a mind auditing its own TCB.
pub fn protected() -> (u64, u64) {
    gate_range()
}
