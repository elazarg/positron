//! hello — the smallest observable proof that the operator can run code.
//!
//! It writes one fixed line to the 16550 THR at 0x1000_0000 and then parks.
//! Nothing else: no stack beyond one frame, no data, no interrupts, no traps.
//! When the mind pokes this image into RAM and runs it (PLAN.md §2, M0 exit
//! criterion), the line appearing on the serial port is the whole result.
//!
//! Entry state assumed: M-mode, MMU off, all four harts arriving at `_start`
//! together (QEMU's reset ROM at 0x1000 jumps every hart to the ELF entry).
//! The reset ROM also leaves a0 = hartid and a1 = DTB pointer; we ignore both
//! and read `mhartid` ourselves, because at M1 the gate — not a boot ROM — is
//! what starts this image, and it promises nothing about a0/a1.
//!
//! Non-boot harts park in `wfi` forever.  That is a workload obeying the rule
//! that a hart it was not given is not its to use, and it keeps the UART
//! single-writer without a lock.

#![no_std]
#![no_main]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr;

/// 16550 UART, QEMU `virt`.  Address taken from the DTB (`ns16550a`,
/// interrupt 10) — see `harness/dtb.py`; hardcoded here only because a flat
/// image has no way to be told anything at load time.
const UART0: usize = 0x1000_0000;
const UART_THR: usize = 0x00;
const UART_LSR: usize = 0x05;
const LSR_THRE: u8 = 0x20;

/// The exact line the harness asserts on.  Do not "improve" it.
const MESSAGE: &[u8] = b"hello from positron workload\n";

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    "    csrr  t0, mhartid",
    "    la    sp, _stack_top",
    "    slli  t1, t0, 12",          // 4 KiB per hart; STACK_SIZE in link.ld
    "    sub   sp, sp, t1",
    "    bnez  t0, 2f",              // only hart 0 speaks
    "    la    t2, _bss_start",      // no loader ran: zero our own .bss
    "    la    t3, _bss_end",
    "1:  bgeu  t2, t3, 3f",
    "    sd    zero, 0(t2)",
    "    addi  t2, t2, 8",
    "    j     1b",
    "2:  wfi",                       // parked hart: nothing to do, ever
    "    j     2b",
    "3:  j     hello_main",
);

/// Poll THRE, then push one byte.  Polling is not required by QEMU (its THR is
/// always ready) but it is what the register means, and a workload that lies
/// about the device is a workload the mind cannot trust on real silicon.
fn putb(byte: u8) {
    unsafe {
        while ptr::read_volatile((UART0 + UART_LSR) as *const u8) & LSR_THRE == 0 {}
        ptr::write_volatile((UART0 + UART_THR) as *mut u8, byte);
    }
}

#[unsafe(no_mangle)]
extern "C" fn hello_main() -> ! {
    for &byte in MESSAGE {
        putb(byte);
    }
    park()
}

/// Park forever.  The hart stays visible to the operator (`regs`, `park`) and
/// costs nothing while it waits.
fn park() -> ! {
    loop {
        unsafe { asm!("wfi") }
    }
}

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    park()
}
