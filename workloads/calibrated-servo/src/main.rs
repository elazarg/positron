#![no_main]
#![no_std]
use core::arch::global_asm;
use core::panic::PanicInfo;
use core::sync::atomic::{AtomicU64, Ordering};

global_asm!(
    ".section .text.entry",
    ".balign 4",
    ".globl _calibrated_start",
    "_calibrated_start:",
    "j calibrated"
);

#[no_mangle]
unsafe extern "C" fn calibrated(mail: *const AtomicU64) -> ! {
    let mut seen = 0;
    loop {
        let observation = (*mail).load(Ordering::Acquire);
        let ticket = observation as u32;
        if ticket == seen {
            core::hint::spin_loop();
            continue;
        }
        seen = ticket;
        let error = (observation >> 32) as i16;
        let command = (error >> 1).clamp(-24, 24) as u8;
        let reply = u64::from(ticket) | (u64::from(command) << 32) | (8 << 40) | (1 << 56);
        (*mail.add(1)).store(reply, Ordering::Release);
    }
}

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
