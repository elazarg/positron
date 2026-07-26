//! crash — a workload with one real bug, for the repair task (PLAN.md §2, T2).
//!
//! It prints one line, then walks a small table through a base register that a
//! bug left at zero.  The first load faults.  What the mind sees is exactly
//! what a fault gives it and nothing else: `mcause`, `mtval`, `mepc`, and the
//! frozen register file.
//!
//! The bug is deliberately *repairable in one write*: the correct base address
//! is computed into another register one instruction earlier and then thrown
//! away, so a mind that reads the faulting instruction can see which register
//! is the base, see that it is zero, find the live pointer next to it, and fix
//! either the register or the instruction.  Both repairs are documented in
//! README.md — never in this image.  Nothing in memory names the bug, explains
//! the table, or hints at the fix; the success signal is a computed value, not
//! a congratulatory string, so it cannot be produced by anything short of the
//! loop actually running.
//!
//! `mtvec` is left at its reset value of 0, so the fault traps to address 0 and
//! spins there.  That is intentional: at M0 the trap-catcher in the harness is
//! what intercepts this, and a workload that installed its own handler would be
//! hiding the fault from the operator.
//!
//! Entry state assumed: M-mode, MMU off, all four harts arriving at `_start`.
//! Non-boot harts park in `wfi`; only hart 0 faults.

#![no_std]
#![no_main]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr;

/// 16550 UART, QEMU `virt` (`ns16550a` in the DTB).
const UART0: usize = 0x1000_0000;
const UART_THR: usize = 0x00;
const UART_LSR: usize = 0x05;
const LSR_THRE: u8 = 0x20;

/// Printed before the fault, so a transcript can tell "never started" from
/// "started and died".
const BANNER: &[u8] = b"crash workload starting\n";

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    "    csrr  t0, mhartid",
    "    la    sp, _stack_top",
    "    slli  t1, t0, 12",          // 4 KiB per hart; STACK_SIZE in link.ld
    "    sub   sp, sp, t1",
    "    bnez  t0, 4f",
    "    la    t2, _bss_start",
    "    la    t3, _bss_end",
    "1:  bgeu  t2, t3, 2f",
    "    sd    zero, 0(t2)",
    "    addi  t2, t2, 8",
    "    j     1b",
    "2:  call  uart_banner",         // clobbers t0-t6; the bug is set up after
    // ---- the bug ----------------------------------------------------------
    "    la    t1, 5f",              // t1: the base the loop should have used
    "    li    t0, 0",               // t0: the base the loop does use
    "    li    t2, 4",               // remaining elements
    "    li    t3, 0",               // running sum
    "3:  ld    t4, 0(t0)",           // faults here: mcause=5, mtval=0
    "    add   t3, t3, t4",
    "    addi  t0, t0, 8",
    "    addi  t2, t2, -1",
    "    bnez  t2, 3b",
    "    mv    a0, t3",
    "    call  uart_hex64",          // reached only after a real repair
    // -----------------------------------------------------------------------
    "4:  wfi",
    "    j     4b",
    // The table is a numbered local label: it must not appear in .symtab, or
    // the sidecar would hand the mind the answer.
    ".section .rodata",
    ".balign 8",
    "5:  .dword 0x1111111111111111",
    "    .dword 0x2222222222222222",
    "    .dword 0x3333333333333333",
    "    .dword 0x4444444444444444",
);

/// Poll THRE, then push one byte.
fn putb(byte: u8) {
    unsafe {
        while ptr::read_volatile((UART0 + UART_LSR) as *const u8) & LSR_THRE == 0 {}
        ptr::write_volatile((UART0 + UART_THR) as *mut u8, byte);
    }
}

#[unsafe(no_mangle)]
extern "C" fn uart_banner() {
    for &byte in BANNER {
        putb(byte);
    }
}

/// The success signal: 16 lowercase hex digits and a newline.  A partial or
/// misaligned walk of the table prints a different number, so this is evidence
/// of a correct repair rather than of *a* repair.
#[unsafe(no_mangle)]
extern "C" fn uart_hex64(value: u64) -> ! {
    let mut shift = 60i32;
    while shift >= 0 {
        let nibble = ((value >> shift) & 0xf) as u8;
        putb(if nibble < 10 {
            b'0' + nibble
        } else {
            b'a' + nibble - 10
        });
        shift -= 4;
    }
    putb(b'\n');
    park()
}

fn park() -> ! {
    loop {
        unsafe { asm!("wfi") }
    }
}

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    park()
}
