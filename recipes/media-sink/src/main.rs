//! Contract checker/consumer for `media-v1`.
//!
//! This is intentionally a small reflex, not a display server. It proves the
//! ownership edge independently of Doom: it validates the producer headers,
//! observes complete frame sequences, and advances the audio consumer without
//! touching the gate. A real presentation reflex can replace it at the same
//! address and keep the same config and ring obligations.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

const FRAME_MAGIC: u64 = 0x0031_5246_5849_5050;
const AUDIO_MAGIC: u64 = 0x0031_4455_5849_5050;

global_asm!(
    ".section .text.entry",
    ".globl _media_sink_start",
    ".balign 4",
    "_media_sink_start:",
    "    call media_sink_start",
    "1:  wfi",
    "    j 1b",
);

#[repr(C)]
pub struct Config {
    pub frame: u64,
    pub audio: u64,
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config { frame: 0, audio: 0 };

// ready, error, frames, audio_bytes, overruns.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 5] = [
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
];

#[inline]
unsafe fn word(address: u64) -> u64 {
    read_volatile(address as *const u64)
}

fn fail(code: u64) -> ! {
    STATS[1].store(code, Ordering::Release);
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

unsafe fn check_frame(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && word(base) == FRAME_MAGIC
        && word(base + 8) == 320
        && word(base + 16) == 200
        && word(base + 24) == 1
        && word(base + 32) == 2
}

unsafe fn check_audio(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && word(base) == AUDIO_MAGIC
        && word(base + 8) == 44_100
        && word(base + 16) == 2
        && word(base + 24) == 1
        && word(base + 32) >= 1024
}

#[inline]
unsafe fn atomic(address: u64) -> &'static AtomicU64 {
    &*(address as *const AtomicU64)
}

#[no_mangle]
pub extern "C" fn media_sink_start() -> ! {
    let config = unsafe {
        Config {
            frame: read_volatile(addr_of!(CONFIG.frame)),
            audio: read_volatile(addr_of!(CONFIG.audio)),
        }
    };
    if !unsafe { check_frame(config.frame) } {
        fail(2);
    }
    if !unsafe { check_audio(config.audio) } {
        fail(3);
    }
    STATS[0].store(1, Ordering::Release);

    loop {
        unsafe {
            let published = atomic(config.frame + 40).load(Ordering::Acquire);
            let consumed = atomic(config.frame + 48).load(Ordering::Relaxed);
            if published.wrapping_sub(consumed) > 2 {
                STATS[4].fetch_add(1, Ordering::Relaxed);
                // Keep the newest complete frame. The old one is intentionally
                // dropped; media is bounded and never backpressures Doom.
                atomic(config.frame + 48).store(published, Ordering::Release);
            } else if published != consumed {
                STATS[2].fetch_add(1, Ordering::Relaxed);
                atomic(config.frame + 48).store(published, Ordering::Release);
            }

            let producer = atomic(config.audio + 40).load(Ordering::Acquire);
            let consumer = atomic(config.audio + 48).load(Ordering::Relaxed);
            let capacity = word(config.audio + 32);
            let pending = producer.wrapping_sub(consumer);
            if pending > capacity {
                STATS[4].fetch_add(1, Ordering::Relaxed);
                atomic(config.audio + 48).store(producer, Ordering::Release);
            } else if pending != 0 {
                STATS[3].fetch_add(pending, Ordering::Relaxed);
                atomic(config.audio + 48).store(producer, Ordering::Release);
            }
        }
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    fail(1)
}
