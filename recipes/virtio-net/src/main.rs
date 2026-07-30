//! A minimal virtio-net Ethernet echo reflex.
//!
//! The mind supplies physical addresses in `CONFIG`, binds the NIC's PLIC source
//! to `_net_reflex`, and runs `_net_start` on the same S-mode hart. Thereafter a
//! received Ethernet frame is echoed entirely on the machine: no gate code and
//! no operator verb executes per packet.
//!
//! This is deliberately below IP. It establishes the resident queue and
//! interrupt mechanism that later TCP and robot-control rings will use, without
//! confusing that mechanism with a protocol stack.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

const DEVICE_FEATURES: usize = 0x010;
const DEVICE_FEATURES_SEL: usize = 0x014;
const DRIVER_FEATURES: usize = 0x020;
const DRIVER_FEATURES_SEL: usize = 0x024;
const GUEST_PAGE_SIZE: usize = 0x028;
const QUEUE_SEL: usize = 0x030;
const QUEUE_NUM_MAX: usize = 0x034;
const QUEUE_NUM: usize = 0x038;
const QUEUE_ALIGN: usize = 0x03c;
const QUEUE_PFN: usize = 0x040;
const QUEUE_NOTIFY: usize = 0x050;
const INTERRUPT_STATUS: usize = 0x060;
const INTERRUPT_ACK: usize = 0x064;
const STATUS: usize = 0x070;

const S_ACKNOWLEDGE: u32 = 1;
const S_DRIVER: u32 = 2;
const S_DRIVER_OK: u32 = 4;
const S_FAILED: u32 = 128;

const F_MAC: u32 = 1 << 5;
const D_WRITE: u16 = 2;
const AVAIL_NO_INTERRUPT: u16 = 1;
const RX_QUEUE: u32 = 0;
const TX_QUEUE: u32 = 1;
const QUEUE_SIZE: usize = 8;
const NET_HEADER: usize = 10;
const ETHER_HEADER: usize = 14;
const BUFFER_SIZE: usize = 2048;
const RING_CLEAR_BYTES: usize = 8192;

global_asm!(
    ".section .text.entry",
    ".globl _net_start",
    ".balign 4",
    "_net_start:",
    "    call net_start",
    "1:  wfi",
    "    j 1b",
);

global_asm!(
    ".section .text.reflex",
    ".globl _net_reflex",
    ".balign 4",
    "_net_reflex:",
    "    addi sp, sp, -16",
    "    sd   ra, 0(sp)",
    "    call net_interrupt",
    "    ld   ra, 0(sp)",
    "    addi sp, sp, 16",
    "    sret",
);

#[repr(C)]
pub struct Config {
    /// Legacy virtio-mmio register base.
    pub mmio: u64,
    /// PLIC claim/complete register for this hart's S-mode context.
    pub claim: u64,
    pub rx_queue: u64,
    pub tx_queue: u64,
    pub rx_buffers: u64,
    pub tx_buffers: u64,
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config {
    mmio: 0,
    claim: 0,
    rx_queue: 0,
    tx_queue: 0,
    rx_buffers: 0,
    tx_buffers: 0,
};

// ready, error, rx frames, tx frames, drops, rx-used index, tx-avail index.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 7] = [
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
];

#[inline]
fn config() -> Config {
    unsafe {
        Config {
            mmio: read_volatile(addr_of!(CONFIG.mmio)),
            claim: read_volatile(addr_of!(CONFIG.claim)),
            rx_queue: read_volatile(addr_of!(CONFIG.rx_queue)),
            tx_queue: read_volatile(addr_of!(CONFIG.tx_queue)),
            rx_buffers: read_volatile(addr_of!(CONFIG.rx_buffers)),
            tx_buffers: read_volatile(addr_of!(CONFIG.tx_buffers)),
        }
    }
}

#[inline]
unsafe fn r32(base: u64, off: usize) -> u32 {
    read_volatile((base as usize + off) as *const u32)
}

#[inline]
unsafe fn w32(base: u64, off: usize, value: u32) {
    write_volatile((base as usize + off) as *mut u32, value)
}

#[inline]
fn avail(queue: u64) -> u64 {
    queue + (16 * QUEUE_SIZE) as u64
}

#[inline]
fn used(queue: u64) -> u64 {
    (avail(queue) + (6 + 2 * QUEUE_SIZE) as u64 + 4095) & !4095
}

#[inline]
unsafe fn read_u16(addr: u64) -> u16 {
    read_volatile(addr as *const u16)
}

#[inline]
unsafe fn write_u16(addr: u64, value: u16) {
    write_volatile(addr as *mut u16, value)
}

fn fail(code: u64) -> ! {
    STATS[1].store(code, Ordering::Release);
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

unsafe fn clear_ring(queue: u64) {
    let mut off = 0;
    while off < RING_CLEAR_BYTES {
        write_volatile((queue + off as u64) as *mut u64, 0);
        off += 8;
    }
}

unsafe fn install_queue(mmio: u64, index: u32, queue: u64) -> bool {
    if queue & 4095 != 0 {
        return false;
    }
    w32(mmio, QUEUE_SEL, index);
    if r32(mmio, QUEUE_NUM_MAX) < QUEUE_SIZE as u32 {
        return false;
    }
    w32(mmio, QUEUE_NUM, QUEUE_SIZE as u32);
    w32(mmio, QUEUE_ALIGN, 4096);
    clear_ring(queue);
    w32(mmio, QUEUE_PFN, (queue >> 12) as u32);
    true
}

unsafe fn write_desc(queue: u64, id: usize, addr: u64, len: u32, flags: u16) {
    let slot = queue + (16 * id) as u64;
    write_volatile(slot as *mut u64, addr);
    write_volatile((slot + 8) as *mut u32, len);
    write_volatile((slot + 12) as *mut u16, flags);
    write_volatile((slot + 14) as *mut u16, 0);
}

unsafe fn post_all_rx(c: &Config) {
    for id in 0..QUEUE_SIZE {
        write_desc(
            c.rx_queue,
            id,
            c.rx_buffers + (id * BUFFER_SIZE) as u64,
            BUFFER_SIZE as u32,
            D_WRITE,
        );
        write_u16(avail(c.rx_queue) + 4 + (2 * id) as u64, id as u16);
    }
    fence();
    write_u16(avail(c.rx_queue) + 2, QUEUE_SIZE as u16);
}

#[inline]
fn fence() {
    unsafe { asm!("fence iorw, iorw", options(nostack)) }
}

#[no_mangle]
pub extern "C" fn net_start() -> ! {
    let c = config();
    if c.mmio == 0
        || c.claim == 0
        || c.rx_queue == 0
        || c.tx_queue == 0
        || c.rx_buffers == 0
        || c.tx_buffers == 0
    {
        fail(1);
    }

    unsafe {
        w32(c.mmio, STATUS, 0);
        w32(c.mmio, STATUS, S_ACKNOWLEDGE);
        w32(c.mmio, STATUS, S_ACKNOWLEDGE | S_DRIVER);
        w32(c.mmio, DEVICE_FEATURES_SEL, 0);
        if r32(c.mmio, DEVICE_FEATURES) & F_MAC == 0 {
            fail(2);
        }
        w32(c.mmio, DRIVER_FEATURES_SEL, 0);
        w32(c.mmio, DRIVER_FEATURES, F_MAC);
        w32(c.mmio, GUEST_PAGE_SIZE, 4096);
        if !install_queue(c.mmio, RX_QUEUE, c.rx_queue)
            || !install_queue(c.mmio, TX_QUEUE, c.tx_queue)
        {
            fail(3);
        }
        // TX completions are reclaimed by index before the next enqueue. They
        // need no interrupt of their own; suppressing it also keeps the shared
        // virtio IRQ line from remaining asserted across an RX completion.
        write_u16(avail(c.tx_queue), AVAIL_NO_INTERRUPT);
        post_all_rx(&c);
        w32(c.mmio, STATUS, S_ACKNOWLEDGE | S_DRIVER | S_DRIVER_OK);
        let status = r32(c.mmio, STATUS);
        if status & S_FAILED != 0 || status & S_DRIVER_OK == 0 {
            fail(4);
        }
        STATS[0].store(1, Ordering::Release);

        // This context owns the one stvec the operator routed and keeps no live
        // registers across wfi, so the reflex wrapper only has to preserve sp/ra.
        asm!("li t0, 0x200", "csrs sie, t0", "csrsi sstatus, 2");
        loop {
            asm!("wfi", options(nomem, nostack));
        }
    }
}

unsafe fn copy_echo(c: &Config, rx_id: usize, length: usize) -> bool {
    if length < NET_HEADER + ETHER_HEADER || length > BUFFER_SIZE {
        return false;
    }
    let tx_avail = STATS[6].load(Ordering::Relaxed) as u16;
    let tx_used = read_u16(used(c.tx_queue) + 2);
    if tx_avail.wrapping_sub(tx_used) as usize >= QUEUE_SIZE {
        return false;
    }
    let tx_id = tx_avail as usize % QUEUE_SIZE;
    let src = c.rx_buffers + (rx_id * BUFFER_SIZE) as u64;
    let dst = c.tx_buffers + (tx_id * BUFFER_SIZE) as u64;

    // The transmit header requests no offload. Copy only the Ethernet frame:
    // receive-side header bits describe what the device did and are not a
    // transmit request.
    for i in 0..NET_HEADER {
        write_volatile((dst + i as u64) as *mut u8, 0);
    }
    for i in NET_HEADER..length {
        write_volatile(
            (dst + i as u64) as *mut u8,
            read_volatile((src + i as u64) as *const u8),
        );
    }
    // Echo to the sender: destination <- old source, source <- old destination.
    for i in 0..6 {
        let old_dst = read_volatile((src + NET_HEADER as u64 + i) as *const u8);
        let old_src = read_volatile((src + NET_HEADER as u64 + 6 + i) as *const u8);
        write_volatile((dst + NET_HEADER as u64 + i) as *mut u8, old_src);
        write_volatile((dst + NET_HEADER as u64 + 6 + i) as *mut u8, old_dst);
    }

    write_desc(c.tx_queue, tx_id, dst, length as u32, 0);
    write_u16(
        avail(c.tx_queue) + 4 + (2 * (tx_avail as usize % QUEUE_SIZE)) as u64,
        tx_id as u16,
    );
    fence();
    write_u16(avail(c.tx_queue) + 2, tx_avail.wrapping_add(1));
    fence();
    w32(c.mmio, QUEUE_NOTIFY, TX_QUEUE);
    STATS[6].store(tx_avail.wrapping_add(1) as u64, Ordering::Relaxed);
    STATS[3].fetch_add(1, Ordering::Relaxed);
    true
}

unsafe fn requeue_rx(c: &Config, id: usize) {
    let idx = read_u16(avail(c.rx_queue) + 2);
    write_u16(
        avail(c.rx_queue) + 4 + (2 * (idx as usize % QUEUE_SIZE)) as u64,
        id as u16,
    );
    fence();
    write_u16(avail(c.rx_queue) + 2, idx.wrapping_add(1));
}

unsafe fn drain_rx(c: &Config) {
    let mut next = STATS[5].load(Ordering::Relaxed) as u16;
    let complete = read_u16(used(c.rx_queue) + 2);
    while next != complete {
        let elem = used(c.rx_queue) + 4 + (8 * (next as usize % QUEUE_SIZE)) as u64;
        let id = read_volatile(elem as *const u32) as usize;
        let length = read_volatile((elem + 4) as *const u32) as usize;
        if id < QUEUE_SIZE {
            STATS[2].fetch_add(1, Ordering::Relaxed);
            if !copy_echo(c, id, length) {
                STATS[4].fetch_add(1, Ordering::Relaxed);
            }
            requeue_rx(c, id);
        } else {
            STATS[4].fetch_add(1, Ordering::Relaxed);
        }
        next = next.wrapping_add(1);
        STATS[5].store(next as u64, Ordering::Relaxed);
    }
}

#[no_mangle]
pub extern "C" fn net_interrupt() {
    let c = config();
    unsafe {
        let source = read_volatile(c.claim as *const u32);
        loop {
            // Acknowledge before draining. If another frame arrives while the
            // queue is being drained, the device then raises a fresh status bit;
            // acknowledging afterwards would erase that wakeup while leaving
            // work in the ring.
            let pending = r32(c.mmio, INTERRUPT_STATUS);
            if pending != 0 {
                w32(c.mmio, INTERRUPT_ACK, pending);
            }
            drain_rx(&c);
            fence();
            let software = STATS[5].load(Ordering::Relaxed) as u16;
            let device = read_u16(used(c.rx_queue) + 2);
            if software == device && r32(c.mmio, INTERRUPT_STATUS) == 0 {
                break;
            }
        }
        if source != 0 {
            write_volatile(c.claim as *mut u32, source);
        }
    }
}

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    fail(0xffff)
}
