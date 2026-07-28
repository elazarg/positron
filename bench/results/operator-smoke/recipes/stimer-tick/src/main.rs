// stimer-tick — a reflex that services the hart's own Sstc supervisor-timer
// interrupt (RISC-V cause 5) entirely in hardware once the operator has
// `route`d it: the gate is never entered per tick.
//
// Device: not a PLIC-routed peripheral but the CPU's own timer facility —
// CLINT `mtime` (physical MMIO at 0x0200_bff8, readable directly, no CSR
// permission needed) compared against the Sstc extension's `stimecmp` CSR
// (0x14d), which the DTB's `/cpus/cpu@N` ISA string advertises
// ("...zicntr..._sstc_..."). `stimecmp` is a per-hart S-mode-writable compare
// register: hardware raises the supervisor timer interrupt (STIP, bit 5 of
// sip/sie) the instant `mtime >= stimecmp`, with no M-mode firmware involved
// — which is exactly the "gate not on the path" property this task asks for.
//
// Note: we read `mtime` via its CLINT MMIO alias rather than the `time` CSR
// (0xc01). Empirically, this gate leaves `mcounteren.TM` at its hardware
// reset value of 0: an S-mode `csrr t1, time` faults illegal-instruction
// (confirmed by a TRAP event with cause=illegal-instruction, epc pointing
// exactly at that instruction). `mcounteren` could be fixed from the console
// via `sysreg mcounteren <val>`, but reading the MMIO register sidesteps the
// question entirely and needs no privileged setup at all.
//
// Two entry points, both exported so `tools/build.py`'s sidecar records their
// addresses:
//
//   _start      — the idle-loop context `run` places a hart at. Enables the
//                 S-mode timer interrupt, arms the first deadline, then wfi
//                 loops forever.
//   _irq_entry  — where `route` binds RISC-V interrupt-cause vector 5
//                 (IRQ_S_TIMER) directly. Runs at S-priv, entered straight by
//                 hardware. Increments `tick_count`, re-arms `stimecmp` for
//                 the next period, and `sret`s back to the idle loop.
//
// No registers are saved/restored across the trap: nothing outside this
// reflex depends on hart state between wfi iterations, so the handler is free
// to clobber t0-t2 and rely on hardware's own sepc/sstatus save-restore via
// `sret`.
#![no_std]
#![no_main]

use core::arch::global_asm;

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    // sie |= STIE (bit 5) — accept the S-mode timer interrupt on this hart.
    "li   t0, 0x20",
    "csrs 0x104, t0",
    // stimecmp = mtime + PERIOD_TICKS — arm the first deadline. mtime is read
    // from its CLINT MMIO alias (0x0200_bff8), not the `time` CSR — see the
    // module note on mcounteren.
    "li   t0, 0x200bff8",
    "ld   t1, 0(t0)",
    "li   t2, 5000000",
    "add  t1, t1, t2",
    "csrw 0x14d, t1",
    // sstatus |= SIE (bit 1) — globally enable S-mode interrupts, then wait.
    "li   t0, 0x2",
    "csrs 0x100, t0",
    "1:",
    "wfi",
    "j    1b",
    "",
    ".p2align 2",
    ".globl _irq_entry",
    "_irq_entry:",
    // tick_count += 1
    "la   t0, tick_count",
    "ld   t1, 0(t0)",
    "addi t1, t1, 1",
    "sd   t1, 0(t0)",
    // re-arm: stimecmp = mtime + PERIOD_TICKS
    "li   t0, 0x200bff8",
    "ld   t1, 0(t0)",
    "li   t2, 5000000",
    "add  t1, t1, t2",
    "csrw 0x14d, t1",
    "sret",
    "",
    ".section .data",
    ".align 3",
    ".globl tick_count",
    "tick_count: .quad 0",
);

#[panic_handler]
fn on_panic(_: &core::panic::PanicInfo) -> ! {
    loop {}
}
