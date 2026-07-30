//! A device-free FNV-1a checksum worker.
//!
//! Entry registers are the entire negotiated interface:
//! `a0 = input`, `a1 = length`, `a2 = result`, and `sp = stack top`.
//! The worker writes `{digest, bytes, done}` to the result address, publishing
//! `done` last, then waits.  It has no syscall, gate call, device, or channel.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{read_volatile, write_volatile};

const FNV_OFFSET: u64 = 0xcbf2_9ce4_8422_2325;
const FNV_PRIME: u64 = 0x0000_0100_0000_01b3;
pub const DONE: u64 = 0x4d58_4348_4543_4b31; // "MXCHECK1"

global_asm!(
    ".section .text.entry",
    ".globl _checksum_start",
    ".balign 4",
    "_checksum_start:",
    "    call checksum_start",
    "1:  wfi",
    "    j 1b",
);

#[unsafe(no_mangle)]
extern "C" fn checksum_start(input: u64, length: u64, result: u64) -> ! {
    let mut digest = FNV_OFFSET;
    for offset in 0..length {
        let byte = unsafe { read_volatile((input + offset) as *const u8) };
        digest = (digest ^ byte as u64).wrapping_mul(FNV_PRIME);
    }
    unsafe {
        write_volatile(result as *mut u64, digest);
        write_volatile((result + 8) as *mut u64, length);
        asm!("fence rw, w", options(nostack));
        write_volatile((result + 16) as *mut u64, DONE);
    }
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}
