//! The only facts about the machine the gate is allowed to be born knowing.
//!
//! Anti-requirement §9.6 forbids drivers "beyond the port transport and its one
//! timer".  That is exactly the list below: the address of the device the port
//! speaks through, the address of the timer/IPI block that makes the sovereignty
//! guarantee mechanical, the address of the interrupt controller `route` binds,
//! the frequency of that one timer, and a window reserved for ordinary RAM.
//! Everything else about this machine —
//! how much RAM there is, what devices exist, where they live — is in the device
//! tree, which the *mind* parses.  The gate does not know what a device tree is
//! (§9.4: the gate's only names are physical ones).
//!
//! This file also owns the device geometry behind those facts: UART register
//! layout, timer/IPI offsets, and PLIC context numbering. A runtime port to
//! another RV64 machine replaces this file; `PLATFORM.md` names the separate
//! link-address and reset-entry contract that no Rust module can abstract away.

use core::ptr::{read_volatile, write_volatile};

#[cfg(all(feature = "qemu-virt", feature = "beaglev-fire"))]
compile_error!("select exactly one gate platform");
#[cfg(not(any(feature = "qemu-virt", feature = "beaglev-fire")))]
compile_error!("select one gate platform");

/// 16550 UART. QEMU uses byte registers; PolarFire MMUART0 uses 32-bit
/// registers at a four-byte stride.
#[cfg(feature = "qemu-virt")]
pub const UART0: usize = 0x1000_0000;
#[cfg(feature = "beaglev-fire")]
pub const UART0: usize = 0x2000_0000;

/// CLINT: `msip[h]` at +0, `mtimecmp[h]` at +0x4000, `mtime` at +0xBFF8.
pub const CLINT: usize = 0x0200_0000;

/// No MMIO or aliases of devices may be decoded in this interval. The mind
/// still obtains the actual populated size from the platform description.
pub const RAM: core::ops::Range<u64> = 0x8000_0000..0xc000_0000;

/// Device ranges the gate keeps from S/U mode in every PMP layout:
/// `(start, end, what S/U mode may still do)`, ascending and below the image.
/// Each is another spelling of "turn the gate off": `msip` and `mtimecmp` are
/// the comeback, the UART is the port, and one store to QEMU's `sifive_test`
/// finisher at `0x10_0000` powers the machine off (that range starts at zero
/// so it costs one PMP entry, and takes the reset ROM with it).  `mtime` stays
/// readable, because installed code tells time by it, but not writable: a
/// workload that can set the clock back can keep `mtimecmp` from ever firing.
/// The PolarFire UART range is MMUART0, its watchdog and the system, bus and
/// MPU configuration registers, taken from the vendor memory map and not yet
/// checked on a board (PLATFORM.md).
pub const RESERVED: &[(u64, u64, u8)] = &[
    #[cfg(feature = "qemu-virt")]
    (0, 0x10_1000, 0),
    #[cfg(feature = "qemu-virt")]
    (CLINT as u64, (CLINT + CLINT_MTIME) as u64, 0),
    // Cover the holes on the eight-entry target. Keep only this hart's
    // S-context claim word inside the PLIC span (see pmp::lock).
    #[cfg(feature = "beaglev-fire")]
    (0, (CLINT + CLINT_MTIME) as u64, 0),
    ((CLINT + CLINT_MTIME) as u64, CLINT as u64 + 0x1_0000, PMP_R),
    #[cfg(feature = "qemu-virt")]
    (PLIC as u64, UART0 as u64 + 0x1000, 0),
    #[cfg(feature = "beaglev-fire")]
    (CLINT as u64 + 0x1_0000, UART0 as u64 + 0x8000, 0),
];
/// `pmpcfg` read permission, the only one a reserved range may leave open.
pub const PMP_R: u8 = 1;
// `pmp::lock` needs one entry per range, one per gap between them, two for
// the image, one for the rest, and two to split out the S claim word.
#[cfg(feature = "qemu-virt")]
pub const PMP_ENTRIES: usize = 11;
#[cfg(feature = "beaglev-fire")]
pub const PMP_ENTRIES: usize = 8;
const _: () = {
    let mut entries = 5 + (RESERVED[0].0 != 0) as usize;
    let mut i = 0;
    while i < RESERVED.len() {
        assert!(RESERVED[i].0 < RESERVED[i].1 && RESERVED[i].2 & !PMP_R == 0);
        if i > 0 {
            assert!(RESERVED[i - 1].1 <= RESERVED[i].0);
            entries += (RESERVED[i - 1].1 != RESERVED[i].0) as usize;
        }
        entries += 1;
        i += 1;
    }
    assert!(entries <= PMP_ENTRIES);
};

/// PLIC: priority at +0, enable at +0x2000, threshold/claim at +0x200000.
pub const PLIC: usize = 0x0c00_0000;

/// A platform constant of exactly the same
/// kind as `UART0`: the gate could read it from the DTB, but reading the DTB
/// means parsing the DTB, and a gate that parses device trees has grown a
/// driver framework (§9.6, falsification #1).
#[cfg(feature = "qemu-virt")]
pub const TIMEBASE_HZ: u64 = 10_000_000;
#[cfg(feature = "beaglev-fire")]
pub const TIMEBASE_HZ: u64 = 1_000_000;

/// Size of the hart table, fixed at link time (§9.2 — the gate's own footprint
/// is fixed; it allocates for no one).  Keep in sync with `MAX_HARTS` in link.ld.
pub const MAX_HARTS: usize = 8;

/// The hart that initializes shared memory and emits the opening hello. Physical
/// hart ids remain the gate's names; BeagleV-Fire leaves index zero absent
/// because its E51 monitor is a separate constitutional root.
#[cfg(feature = "qemu-virt")]
pub const BOOT_HART: usize = 0;
#[cfg(feature = "beaglev-fire")]
pub const BOOT_HART: usize = 1;

/// Build identity reported in `hello`.  Bumped by hand; the gate has no build
/// system opinions and no version negotiation.  4: local `become` needs a
/// constructor grant, devices are reserved, `portdrops` exists.  A transcript's
/// `hello` is how a later reader knows which contract its gate enforced.
/// 5: reserve PLIC, require RAM and live ownership checks in both activation paths.
pub const GATE_VER: u16 = 5;

// -- port transport: QEMU virt 16550, byte registers -------------------------

const UART_THR: usize = 0;
const UART_IER: usize = 1;
const UART_FCR: usize = 2;
const UART_LCR: usize = 3;
const UART_LSR: usize = 5;
const UART_LSR_DR: u8 = 0x01;
const UART_LSR_THRE: u8 = 0x20;

#[cfg(feature = "qemu-virt")]
#[inline]
unsafe fn uart_read(offset: usize) -> u8 {
    read_volatile((UART0 + offset) as *const u8)
}

#[cfg(feature = "qemu-virt")]
#[inline]
unsafe fn uart_write(offset: usize, value: u8) {
    write_volatile((UART0 + offset) as *mut u8, value)
}

#[cfg(feature = "beaglev-fire")]
#[inline]
unsafe fn uart_read(offset: usize) -> u8 {
    read_volatile((UART0 + 4 * offset) as *const u32) as u8
}

#[cfg(feature = "beaglev-fire")]
#[inline]
unsafe fn uart_write(offset: usize, value: u8) {
    write_volatile((UART0 + 4 * offset) as *mut u32, value as u32)
}

pub fn uart_init() {
    unsafe {
        uart_write(UART_IER, 0);
        uart_write(UART_LCR, 0x03);
        uart_write(UART_FCR, 0x07);
    }
}

/// How long one byte may wait for the transmitter.  A wire drains a byte in
/// under a tenth of a millisecond; an emulated one stops for as long as the
/// host stops reading.  The gate must not stop with it.
const UART_STALL_US: u64 = 50_000;
static UART_STALLED: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);

/// False if the byte was not sent.  Once the wire has stalled, later bytes do
/// not wait at all until the transmitter is seen empty again.
pub fn uart_putb(byte: u8) -> bool {
    use core::sync::atomic::Ordering::Relaxed;
    unsafe {
        let deadline = mtime() + TIMEBASE_HZ / 1_000_000 * UART_STALL_US;
        while uart_read(UART_LSR) & UART_LSR_THRE == 0 {
            if UART_STALLED.load(Relaxed) || mtime() >= deadline {
                UART_STALLED.store(true, Relaxed);
                return false;
            }
        }
        UART_STALLED.store(false, Relaxed);
        uart_write(UART_THR, byte);
        true
    }
}

pub fn uart_getb() -> Option<u8> {
    unsafe {
        if uart_read(UART_LSR) & UART_LSR_DR == 0 {
            None
        } else {
            Some(uart_read(UART_THR))
        }
    }
}

pub fn uart_has_byte() -> bool {
    unsafe { uart_read(UART_LSR) & UART_LSR_DR != 0 }
}

// -- sovereignty clock and IPI: QEMU virt SiFive-compatible CLINT ------------

const CLINT_MSIP: usize = 0x0000;
const CLINT_MTIMECMP: usize = 0x4000;
const CLINT_MTIME: usize = 0xBFF8;

#[inline]
pub fn mtime() -> u64 {
    unsafe { read_volatile((CLINT + CLINT_MTIME) as *const u64) }
}

#[inline]
pub fn set_mtimecmp(hart: usize, when: u64) {
    unsafe { write_volatile((CLINT + CLINT_MTIMECMP + 8 * hart) as *mut u64, when) }
}

#[inline]
pub fn send_ipi(hart: usize) {
    unsafe { write_volatile((CLINT + CLINT_MSIP + 4 * hart) as *mut u32, 1) }
}

#[inline]
pub fn clear_ipi(hart: usize) {
    unsafe { write_volatile((CLINT + CLINT_MSIP + 4 * hart) as *mut u32, 0) }
}

// -- routed external interrupts: QEMU virt PLIC ------------------------------

const PLIC_PRIORITY: usize = 0x0000;
const PLIC_ENABLE: usize = 0x2000;
const PLIC_CONTEXT: usize = 0x20_0000;
#[cfg(feature = "qemu-virt")]
pub const PLIC_MAX_SOURCE: u16 = 1023;
#[cfg(feature = "beaglev-fire")]
pub const PLIC_MAX_SOURCE: u16 = 186;

/// QEMU `virt` exposes two PLIC contexts per hart: M-mode then S-mode.
#[cfg(feature = "qemu-virt")]
#[inline]
fn plic_context(hart: usize, supervisor: bool) -> usize {
    2 * hart + supervisor as usize
}

/// PolarFire has one M context for E51, followed by M/S pairs for U54 harts.
#[cfg(feature = "beaglev-fire")]
#[inline]
fn plic_context(hart: usize, supervisor: bool) -> usize {
    2 * hart - 1 + supervisor as usize
}

/// A trusted port operator narrows a machine-wide route to the harts
/// handling that source. This is the only writable subset of the PLIC
/// exposed through poke. Granting any new bit still requires route.
pub fn narrow_supervisor(addr: u64, data: &[u8]) -> bool {
    let Ok(bytes) = <[u8; 4]>::try_from(data) else {
        return false;
    };
    if addr & 3 != 0 {
        return false;
    }
    let count = 1 + PLIC_MAX_SOURCE as usize / 32;
    for hart in 0..MAX_HARTS {
        if !crate::harts::present(hart) {
            continue;
        }
        let first = PLIC + PLIC_ENABLE + 0x80 * plic_context(hart, true);
        if (first..first + count * 4).contains(&(addr as usize)) {
            let word = addr as *mut u32;
            let requested = u32::from_le_bytes(bytes);
            // The caller holds the ordinary mutation lease. Neither cargo
            // nor another port verb can add an enable during this update.
            unsafe {
                if requested & !read_volatile(word) != 0 {
                    return false;
                }
                write_volatile(word, requested);
            }
            return true;
        }
    }
    false
}

pub fn plic_enable(hart: usize, supervisor: bool, source: u16, on: bool) {
    let context = plic_context(hart, supervisor);
    let word = (PLIC + PLIC_ENABLE + 0x80 * context + 4 * (source as usize / 32)) as *mut u32;
    let bit = 1u32 << (source % 32);
    unsafe {
        let current = read_volatile(word);
        write_volatile(word, if on { current | bit } else { current & !bit });
    }
}

pub fn plic_priority(source: u16, priority: u32) {
    unsafe {
        write_volatile(
            (PLIC + PLIC_PRIORITY + 4 * source as usize) as *mut u32,
            priority,
        )
    }
}

pub fn plic_threshold(hart: usize, supervisor: bool, value: u32) {
    let context = plic_context(hart, supervisor);
    unsafe { write_volatile((PLIC + PLIC_CONTEXT + 0x1000 * context) as *mut u32, value) }
}

pub fn plic_claim(hart: usize, supervisor: bool) -> u32 {
    let context = plic_context(hart, supervisor);
    unsafe { read_volatile((PLIC + PLIC_CONTEXT + 0x1000 * context + 4) as *const u32) }
}

pub fn supervisor_claim() -> u64 {
    let context = plic_context(crate::csr::hartid(), true);
    (PLIC + PLIC_CONTEXT + 0x1000 * context + 4) as u64
}

pub fn plic_complete(hart: usize, supervisor: bool, source: u32) {
    let context = plic_context(hart, supervisor);
    unsafe {
        write_volatile(
            (PLIC + PLIC_CONTEXT + 0x1000 * context + 4) as *mut u32,
            source,
        )
    }
}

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
