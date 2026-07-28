//! `sysreg` — privileged register access, and an honest limit discovered by
//! implementing it.
//!
//! RISC-V encodes the CSR number as an **immediate**: there is no `csrr rd, rs`.
//! Generic access to an arbitrary CSR would therefore need the gate to generate
//! an instruction at run time, and anti-requirement §9.8 forbids exactly that —
//! "The gate is fixed at build; it never generates or patches code."
//!
//! So `sysreg` is a *curated table*: a match over the CSRs this gate knows how
//! to name. That is a real restriction on the verb, not a shortcut, and it is
//! reported to the operator as `Nak::BAD_ARGS` rather than as a silent zero. A
//! mind that needs a CSR missing from this list is asking for a gate rebuild,
//! which is the honest price of §9.8.
//!
//! The list is the privileged registers a mind actually needs to plan a machine:
//! the trap and delegation registers, the PMP window, the S-mode mirror set, and
//! the read-only identity/counter registers. Two lines each, so the table costs
//! the budget almost nothing.

use core::arch::asm;

macro_rules! csr_table {
    ($($num:literal),* $(,)?) => {
        /// Read a CSR by number.  `None` means "this gate cannot name it".
        pub fn read(csr: u16) -> Option<u64> {
            let v: u64;
            match csr {
                $($num => unsafe { asm!(concat!("csrr {0}, ", stringify!($num)),
                                        out(reg) v, options(nomem, nostack)) },)*
                _ => return None,
            }
            Some(v)
        }

        /// Write a CSR by number, then read it back.
        ///
        /// The read-back is the point: most privileged registers are WARL (write
        /// any, read legal), so the value the operator asked for and the value the
        /// machine accepted are routinely different. Returning the *accepted*
        /// value means a mind is never wrong about the machine it is holding.
        pub fn write(csr: u16, val: u64) -> Option<u64> {
            match csr {
                $($num => unsafe { asm!(concat!("csrw ", stringify!($num), ", {0}"),
                                        in(reg) val, options(nomem, nostack)) },)*
                _ => return None,
            }
            read(csr)
        }

        /// Whether this gate can name `csr` at all — used to answer before acting.
        pub fn known(csr: u16) -> bool {
            matches!(csr, $($num)|*)
        }
    };
}

csr_table!(
    // Supervisor mirror set: what a mind needs to place S-mode reflexes.
    0x100, 0x104, 0x105, 0x106, 0x140, 0x141, 0x142, 0x143, 0x144, 0x180,
    // Machine trap setup and handling.
    0x300, 0x301, 0x302, 0x303, 0x304, 0x305, 0x306,
    0x340, 0x341, 0x342, 0x343, 0x344,
    // menvcfg — a real M-mode configuration register with no route to it before
    // this: page-based memory type bits (PBMTE), hardware A/D-bit updates
    // (ADUE), cache-block-operation enables, and STCE, the gate on the Sstc
    // extension's `stimecmp` CSR. Writing it here is not a workload capability
    // (`run` still refuses M-mode outright, §11) — it is the same shape as the
    // PMP entries below: an M-mode register the *operator* configures once,
    // through the gate's own M-mode dispatch of `sysreg`, for S-mode code it
    // installs afterward.
    //
    // A live operator session found this reachable-but-missing while building a
    // stimecmp-based S-mode timer reflex, and it is added on that CSR's own
    // merits — not because it was confirmed to unblock that specific reflex.
    // It was not: with STCE written and read back as set, an S-mode
    // `csrw stimecmp` on this QEMU build (10.1.0, TCG) still faults
    // illegal-instruction, identically to before the write, even though the
    // DTB's own ISA string advertises `sstc`. The likely explanation — CSR
    // storage exists for ISA-string completeness without menvcfg's STCE bit
    // yet being wired into this QEMU version's trap-decode path for a
    // recently-ratified extension — is a property of the emulator, not of
    // this gate, and is recorded rather than silently absorbed into a claim
    // that turned out to be untestable. See bench/results/OPERATOR-SMOKE.md.
    0x30a,
    // Physical memory protection: the mind may read these to audit the gate's
    // own lock, and write them to build PMP cells for untrusted jobs.
    0x3a0, 0x3a1, 0x3a2, 0x3a3,
    0x3b0, 0x3b1, 0x3b2, 0x3b3, 0x3b4, 0x3b5, 0x3b6, 0x3b7,
    // Counters and identity.  Read-only in practice; a write is accepted by the
    // table and discarded by the hardware, which the read-back then reports.
    0xc00, 0xc01, 0xc02,
    0xf11, 0xf12, 0xf13, 0xf14,
);

// --------------------------------------------------------------------------
// The handful of CSRs the gate itself manipulates, by name and inline.
// These are not part of `sysreg`'s table: they are the gate's own mechanism.
// --------------------------------------------------------------------------

pub const MIE_MSIE: u64 = 1 << 3;
pub const MIE_MTIE: u64 = 1 << 7;
/// Machine external interrupt enable.
///
/// Without this the gate cannot take a PLIC interrupt at all, and `route(vec,
/// PORT)` for a device source is a promise it silently cannot keep: the source is
/// enabled in the PLIC's M-mode context, the gate's trap handler has an arm for
/// `IRQ_M_EXT`, and the interrupt is never delivered. That arm was dead code until
/// a test routed a real device to the port and got nothing.
pub const MIE_MEIE: u64 = 1 << 11;
pub const MSTATUS_MIE: u64 = 1 << 3;
pub const MSTATUS_MPIE: u64 = 1 << 7;
pub const MSTATUS_MPP_SHIFT: u32 = 11;
pub const MSTATUS_MPP_MASK: u64 = 3 << 11;

#[inline(always)]
pub fn hartid() -> usize {
    let v: usize;
    unsafe { asm!("csrr {0}, mhartid", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn mstatus() -> u64 {
    let v: u64;
    unsafe { asm!("csrr {0}, mstatus", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn set_mstatus(v: u64) {
    unsafe { asm!("csrw mstatus, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn set_mie(v: u64) {
    unsafe { asm!("csrw mie, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn mie() -> u64 {
    let v: u64;
    unsafe { asm!("csrr {0}, mie", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn set_mepc(v: u64) {
    unsafe { asm!("csrw mepc, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn mcause() -> u64 {
    let v: u64;
    unsafe { asm!("csrr {0}, mcause", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn mtval() -> u64 {
    let v: u64;
    unsafe { asm!("csrr {0}, mtval", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn set_mtvec(v: u64) {
    unsafe { asm!("csrw mtvec, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn set_mscratch(v: u64) {
    unsafe { asm!("csrw mscratch, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn set_stvec(v: u64) {
    unsafe { asm!("csrw stvec, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn mideleg() -> u64 {
    let v: u64;
    unsafe { asm!("csrr {0}, mideleg", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn set_mideleg(v: u64) {
    unsafe { asm!("csrw mideleg, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn medeleg() -> u64 {
    let v: u64;
    unsafe { asm!("csrr {0}, medeleg", out(reg) v, options(nomem, nostack)) };
    v
}

#[inline(always)]
pub fn set_medeleg(v: u64) {
    unsafe { asm!("csrw medeleg, {0}", in(reg) v, options(nomem, nostack)) };
}

#[inline(always)]
pub fn wfi() {
    unsafe { asm!("wfi", options(nomem, nostack)) };
}
