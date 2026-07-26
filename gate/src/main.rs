#![cfg_attr(not(test), no_std)]
#![cfg_attr(not(test), no_main)]

mod port;

#[cfg(not(test))]
mod platform;
#[cfg(not(test))]
mod uart;

/// The gate's one concession to interior mutability.  Every gate static is
/// touched by exactly one hart at a time — a hart's own `HartCtl`, or the boot
/// hart's port buffers — and the places where two harts do meet use atomics
/// inside the shared object.  A `Mutex` would need a lock order, and a lock
/// order in a 2 kloc trusted base is a deadlock waiting to lose the machine.
pub struct Shared<T>(core::cell::UnsafeCell<T>);
unsafe impl<T> Sync for Shared<T> {}
impl<T> Shared<T> {
    pub const fn new(v: T) -> Self {
        Shared(core::cell::UnsafeCell::new(v))
    }
    #[allow(clippy::mut_from_ref)]
    pub fn get(&'static self) -> &'static mut T {
        unsafe { &mut *self.0.get() }
    }
}

#[cfg(not(test))]
use core::arch::{asm, global_asm};

#[cfg(not(test))]

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    "    csrw  mie, zero",
    "    csrci mstatus, 8",
    "    csrr  a0, mhartid",
    "    li    t0, 8",
    "    bgeu  a0, t0, 9f",
    "    la    sp, __stack_top",
    "    addi  t1, a0, 1",
    "    slli  t1, t1, 12",
    "    sub   sp, sp, t1",
    "    bnez  a0, 2f",
    "    la    t0, __bss_start",
    "    la    t1, __bss_end",
    "1:  bgeu  t0, t1, 3f",
    "    sd    zero, 0(t0)",
    "    addi  t0, t0, 8",
    "    j     1b",
    "3:  j     boot_main",
    "2:  wfi",
    "    j     2b",
    "9:  wfi",
    "    j     9b",
);

#[no_mangle]
extern "C" fn boot_main(_hart: usize) -> ! {
    uart::init();
    uart::put(b"gate alive\n");
    loop {
        unsafe { asm!("wfi") }
    }
}

#[panic_handler]
fn on_panic(_i: &core::panic::PanicInfo) -> ! {
    loop {
        unsafe { asm!("wfi") }
    }
}
