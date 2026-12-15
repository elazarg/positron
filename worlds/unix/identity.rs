//! Example RV64 provider. Build independently while the shell is running.
#![no_std]
#![no_main]

use core::arch::asm;

fn reply(result: u64, size: u64, target: u64) -> ! {
    unsafe { asm!("ecall", in("a0") result, in("a1") size, in("a2") target, options(noreturn)) }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    unsafe { asm!("ebreak", options(noreturn)) }
}

#[no_mangle]
pub unsafe extern "C" fn _start(request: *const u64, output: *mut u8) -> ! {
    match *request {
        160 => {
            // uname. Preserve the architecture and report a chosen release.
            let fields = [
                "Linux",
                "positron",
                "6.8-lab",
                "#1 POSITRON",
                "riscv64",
                "local",
            ];
            for (i, field) in fields.iter().enumerate() {
                output
                    .add(65 * i)
                    .copy_from_nonoverlapping(field.as_ptr(), field.len());
            }
            reply(0, 390, 0)
        }
        168 if *request.add(5) == 0 => {
            // getcpu with no NUMA output. The request reports the last logical CPU.
            if *request.add(4) == 0 {
                reply(0, 0, 0)
            }
            output.cast::<u32>().write(*request.add(3) as u32);
            reply(0, 4, 0)
        }
        u64::MAX => {
            // Schedule the first runnable process on the last free hart.
            let ready = *request.add(1) as usize;
            let free = *request.add(2) as usize;
            reply(*request.add(3), *request.add(2 + 2 * ready + free), 0)
        }
        _ => reply(0, 0, 6),
    }
}
