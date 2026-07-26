// Fixture workload for tests/data/elffix.elf — see tests/data/README.md.
//
// It exists to prove that a loader (harness/elf.py) got two things right:
//   * .data bytes arrive at their link address with their initial values,
//   * .bss (memsz > filesz) is explicitly zeroed by the loader.
// Both checks use volatile reads so the optimiser cannot fold them away.

#![no_std]
#![no_main]

use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};

const UART_THR: *mut u8 = 0x1000_0000 as *mut u8;

const DATA_MAGIC: u64 = 0x0123_4567_89AB_CDEF;

static mut DATA_WORD: u64 = DATA_MAGIC;
static mut BSS_AREA: [u64; 64] = [0; 64];

core::arch::global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    "  csrr t0, mhartid",
    "  bnez t0, 2f",
    "  la   sp, _stack_top",
    "  j    rust_main",
    "2:",
    "  wfi",
    "  j    2b",
);

fn putc(c: u8) {
    unsafe { write_volatile(UART_THR, c) }
}

fn puts(s: &str) {
    for b in s.as_bytes() {
        putc(*b);
    }
}

#[no_mangle]
pub extern "C" fn rust_main() -> ! {
    let data_ok = unsafe { read_volatile(addr_of!(DATA_WORD)) == DATA_MAGIC };

    let mut bss_ok = true;
    for i in 0..64 {
        let p = unsafe { addr_of!(BSS_AREA).cast::<u64>().add(i) };
        if unsafe { read_volatile(p) } != 0 {
            bss_ok = false;
        }
    }

    puts("elf fixture ");
    puts(if data_ok { "data=ok " } else { "data=BAD " });
    puts(if bss_ok { "bss=ok\n" } else { "bss=BAD\n" });

    loop {
        unsafe { core::arch::asm!("wfi") }
    }
}

#[panic_handler]
fn panic(_info: &PanicInfo) -> ! {
    loop {
        unsafe { core::arch::asm!("wfi") }
    }
}
