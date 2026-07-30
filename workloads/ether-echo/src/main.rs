//! Ethernet echo policy over the `virtio-net` shared-ring contract.
//!
//! This workload cannot touch a virtqueue or device register. It sees ordinary
//! Ethernet frames in RAM, swaps the source and destination MAC addresses, and
//! publishes the result. Stopping this hart stops the policy while the driver
//! continues receiving; replacing it changes policy without replacing the NIC
//! owner.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

// Shared ring v1. Keep in exact agreement with recipes/virtio-net/RING.md.
const RING_MAGIC: u64 = 0x3147_4e49_5257_584d; // little-endian "MXWRING1"
const RING_CAPACITY: u64 = 8;
const RING_HEADER: u64 = 64;
const RING_STRIDE: u64 = 2048;
const RING_PAYLOAD: usize = (RING_STRIDE as usize) - 16;
const RING_PRODUCER: u64 = 24;
const RING_CONSUMER: u64 = 32;
const ETHER_HEADER: usize = 14;

global_asm!(
    ".section .text.entry",
    ".globl _ether_echo_start",
    ".balign 4",
    "_ether_echo_start:",
    "    call ether_echo_start",
    "1:  wfi",
    "    j 1b",
);

#[repr(C)]
pub struct Config {
    pub rx_ring: u64,
    pub tx_ring: u64,
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config {
    rx_ring: 0,
    tx_ring: 0,
};

// ready, error, echoed frames, malformed RX frames.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 4] = [
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
];

#[inline]
fn config() -> Config {
    unsafe {
        Config {
            rx_ring: read_volatile(addr_of!(CONFIG.rx_ring)),
            tx_ring: read_volatile(addr_of!(CONFIG.tx_ring)),
        }
    }
}

#[inline]
unsafe fn atomic(addr: u64) -> &'static AtomicU64 {
    &*(addr as *const AtomicU64)
}

#[inline]
fn ring_slot(base: u64, sequence: u64) -> u64 {
    base + RING_HEADER + (sequence % RING_CAPACITY) * RING_STRIDE
}

unsafe fn valid_ring(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && read_volatile(base as *const u64) == RING_MAGIC
        && read_volatile((base + 8) as *const u64) == RING_CAPACITY
        && read_volatile((base + 16) as *const u64) == RING_STRIDE
}

fn fail(code: u64) -> ! {
    STATS[1].store(code, Ordering::Release);
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

unsafe fn process_one(c: &Config) -> Result<bool, u64> {
    let rx_consumer = atomic(c.rx_ring + RING_CONSUMER).load(Ordering::Relaxed);
    let rx_producer = atomic(c.rx_ring + RING_PRODUCER).load(Ordering::Acquire);
    let rx_pending = rx_producer.wrapping_sub(rx_consumer);
    if rx_pending == 0 {
        return Ok(false);
    }
    if rx_pending > RING_CAPACITY {
        return Err(3);
    }

    let tx_producer = atomic(c.tx_ring + RING_PRODUCER).load(Ordering::Relaxed);
    let tx_consumer = atomic(c.tx_ring + RING_CONSUMER).load(Ordering::Acquire);
    let tx_pending = tx_producer.wrapping_sub(tx_consumer);
    if tx_pending > RING_CAPACITY {
        return Err(4);
    }
    if tx_pending == RING_CAPACITY {
        return Ok(false);
    }

    let input = ring_slot(c.rx_ring, rx_consumer);
    let sequence = read_volatile(input as *const u64);
    let length = read_volatile((input + 8) as *const u64) as usize;
    if sequence != rx_consumer.wrapping_add(1) {
        return Err(5);
    }
    if !(ETHER_HEADER..=RING_PAYLOAD).contains(&length) {
        atomic(c.rx_ring + RING_CONSUMER).store(rx_consumer.wrapping_add(1), Ordering::Release);
        STATS[3].fetch_add(1, Ordering::Relaxed);
        return Ok(true);
    }

    let output = ring_slot(c.tx_ring, tx_producer);
    write_volatile(output as *mut u64, tx_producer.wrapping_add(1));
    write_volatile((output + 8) as *mut u64, length as u64);
    // destination <- old source; source <- old destination
    for i in 0..6 {
        write_volatile(
            (output + 16 + i as u64) as *mut u8,
            read_volatile((input + 16 + 6 + i as u64) as *const u8),
        );
        write_volatile(
            (output + 16 + 6 + i as u64) as *mut u8,
            read_volatile((input + 16 + i as u64) as *const u8),
        );
    }
    for i in 12..length {
        write_volatile(
            (output + 16 + i as u64) as *mut u8,
            read_volatile((input + 16 + i as u64) as *const u8),
        );
    }

    // Publish the complete output before releasing the input slot. The two
    // Release stores are the cross-hart commit points of this workload.
    atomic(c.tx_ring + RING_PRODUCER).store(tx_producer.wrapping_add(1), Ordering::Release);
    atomic(c.rx_ring + RING_CONSUMER).store(rx_consumer.wrapping_add(1), Ordering::Release);
    STATS[2].fetch_add(1, Ordering::Relaxed);
    Ok(true)
}

#[no_mangle]
pub extern "C" fn ether_echo_start() -> ! {
    let c = config();
    if unsafe { !valid_ring(c.rx_ring) || !valid_ring(c.tx_ring) } {
        fail(1);
    }
    STATS[0].store(1, Ordering::Release);
    loop {
        match unsafe { process_one(&c) } {
            Ok(true) => {}
            Ok(false) => core::hint::spin_loop(),
            Err(code) => fail(code),
        }
    }
}

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    fail(0xffff)
}
