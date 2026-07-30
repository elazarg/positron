//! The only facts about the machine the gate is allowed to be born knowing.
//!
//! Anti-requirement §9.6 forbids drivers "beyond the port transport and its one
//! timer".  That is exactly the list below: the address of the device the port
//! speaks through, the address of the timer/IPI block that makes the sovereignty
//! guarantee mechanical, the address of the interrupt controller `route` binds,
//! and the frequency of that one timer.  Everything else about this machine —
//! how much RAM there is, what devices exist, where they live — is in the device
//! tree, which the *mind* parses.  The gate does not know what a device tree is
//! (§9.4: the gate's only names are physical ones).
//!
//! A port to real hardware replaces this file and nothing else.

/// 16550 UART, QEMU `virt`.  Also PLIC source 10, which the gate never enables
/// for itself — see `uart::init`.
pub const UART0: usize = 0x1000_0000;

/// CLINT: `msip[h]` at +0, `mtimecmp[h]` at +0x4000, `mtime` at +0xBFF8.
pub const CLINT: usize = 0x0200_0000;

/// PLIC: priority at +0, enable at +0x2000, threshold/claim at +0x200000.
pub const PLIC: usize = 0x0c00_0000;

/// `timebase-frequency` on QEMU `virt`.  A platform constant of exactly the same
/// kind as `UART0`: the gate could read it from the DTB, but reading the DTB
/// means parsing the DTB, and a gate that parses device trees has grown a
/// driver framework (§9.6, falsification #1).
pub const TIMEBASE_HZ: u64 = 10_000_000;

/// Size of the hart table, fixed at link time (§9.2 — the gate's own footprint
/// is fixed; it allocates for no one).  Keep in sync with `MAX_HARTS` in link.ld.
pub const MAX_HARTS: usize = 8;

/// Build identity reported in `hello`.  Bumped by hand; the gate has no build
/// system opinions and no version negotiation.
pub const GATE_VER: u16 = 3;

extern "C" {
    static __gate_start: u8;
    static __gate_end: u8;
    pub static __stack_top: u8;
}

/// `[start, end)` of the image PMP denies to S/U mode and `poke` refuses.
pub fn gate_range() -> (u64, u64) {
    unsafe {
        (
            &__gate_start as *const u8 as u64,
            &__gate_end as *const u8 as u64,
        )
    }
}
