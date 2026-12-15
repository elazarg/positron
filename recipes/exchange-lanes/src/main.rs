#![no_std]
#![no_main]

use core::sync::atomic::{
    AtomicU64,
    Ordering::{Acquire, Release},
};

const TILES: usize = 32;
const LANES: usize = 64;

#[repr(C)]
struct Control {
    request: AtomicU64,
    completed: AtomicU64,
    _producer: [AtomicU64; 3],
    count: AtomicU64,
    _other: [AtomicU64; 4],
    layouts: [[[u8; 2]; TILES]; 8],
}

#[no_mangle]
#[link_section = ".text.entry"]
unsafe extern "C" fn _start(c: &Control, frame: *mut u64) -> ! {
    // This endpoint can attach after any completed frame.
    let mut done = c.completed.load(Acquire);
    let count = c.count.load(Acquire);
    loop {
        while c.request.load(Acquire) != done + 1 {
            core::hint::spin_loop();
        }
        let layout = &c.layouts[(done % count) as usize];
        for lane in 0..LANES {
            let mut old = [0u64; TILES];
            for (i, value) in old.iter_mut().enumerate() {
                *value = frame.add(LANES * i + lane).read();
            }
            for (i, &[x, y]) in layout.iter().enumerate() {
                let a = old[x as usize].rotate_left(11);
                let b = old[y as usize].wrapping_add(i as u64);
                frame.add(LANES * i + lane).write(a ^ b);
            }
        }
        done += 1;
        c.completed.store(done, Release);
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
