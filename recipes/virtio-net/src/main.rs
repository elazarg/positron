//! A legacy virtio-net driver with a bounded shared-memory Ethernet interface.
//!
//! The resident code owns the device queues and nothing above Ethernet. RX
//! interrupts publish frames to an SPSC ring; a separately installed workload
//! publishes frames to the TX ring; the driver's idle context submits them to
//! virtio. Neither the gate nor the mind executes per frame.
//!
//! The ring layout is deliberately tiny and fixed. It is documented in
//! `RING.md` and consumed by `workloads/ether-echo` as the first independent
//! policy process.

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
const NET_CONFIG: usize = 0x100;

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

// Shared ring v1. Keep in exact agreement with RING.md and ether-echo.
const RING_MAGIC: u64 = 0x3147_4e49_5257_5850; // little-endian "PXWRING1"
const RING_CAPACITY: u64 = 8;
const RING_HEADER: u64 = 64;
const RING_STRIDE: u64 = 2048;
const RING_PAYLOAD: usize = (RING_STRIDE as usize) - 16;
const RING_PRODUCER: u64 = 24;
const RING_CONSUMER: u64 = 32;

const CONTROL_RUNNING: u64 = 0;
const CONTROL_QUIESCE: u64 = 1;
const CONTROL_QUIESCED: u64 = 2;
const CONTROL_RESUME: u64 = 3;
const CONTINUATION_MAGIC: u64 = u64::from_le_bytes(*b"PXNETC1\0");
const CONTINUATION_VERSION: u16 = 1;
const LOCAL_ACK_MAGIC: u64 = 0x5058_4143_4b4e_4f57; // "PXACKNOW"

global_asm!(
    ".section .text.entry",
    ".globl _net_start",
    ".balign 4",
    "_net_start:",
    // Stage-II entry supplies the successor generation in a1. Ordinary
    // operator starts leave it zero; only continuation entry consumes it.
    "    mv a0, a1",
    "    call net_start",
    "1:  wfi",
    "    j 1b",
);

// The reflex may now interrupt an active Rust polling loop, not merely `wfi`.
// Preserve the complete integer context (except x0 and sp) before calling Rust.
global_asm!(
    ".section .text.reflex",
    ".globl _net_reflex",
    ".balign 4",
    "_net_reflex:",
    "    addi sp, sp, -256",
    "    sd ra,   0(sp)",
    "    sd gp,   8(sp)",
    "    sd tp,  16(sp)",
    "    sd t0,  24(sp)",
    "    sd t1,  32(sp)",
    "    sd t2,  40(sp)",
    "    sd s0,  48(sp)",
    "    sd s1,  56(sp)",
    "    sd a0,  64(sp)",
    "    sd a1,  72(sp)",
    "    sd a2,  80(sp)",
    "    sd a3,  88(sp)",
    "    sd a4,  96(sp)",
    "    sd a5, 104(sp)",
    "    sd a6, 112(sp)",
    "    sd a7, 120(sp)",
    "    sd s2, 128(sp)",
    "    sd s3, 136(sp)",
    "    sd s4, 144(sp)",
    "    sd s5, 152(sp)",
    "    sd s6, 160(sp)",
    "    sd s7, 168(sp)",
    "    sd s8, 176(sp)",
    "    sd s9, 184(sp)",
    "    sd s10,192(sp)",
    "    sd s11,200(sp)",
    "    sd t3, 208(sp)",
    "    sd t4, 216(sp)",
    "    sd t5, 224(sp)",
    "    sd t6, 232(sp)",
    "    call net_interrupt",
    "    ld ra,   0(sp)",
    "    ld gp,   8(sp)",
    "    ld tp,  16(sp)",
    "    ld t0,  24(sp)",
    "    ld t1,  32(sp)",
    "    ld t2,  40(sp)",
    "    ld s0,  48(sp)",
    "    ld s1,  56(sp)",
    "    ld a0,  64(sp)",
    "    ld a1,  72(sp)",
    "    ld a2,  80(sp)",
    "    ld a3,  88(sp)",
    "    ld a4,  96(sp)",
    "    ld a5, 104(sp)",
    "    ld a6, 112(sp)",
    "    ld a7, 120(sp)",
    "    ld s2, 128(sp)",
    "    ld s3, 136(sp)",
    "    ld s4, 144(sp)",
    "    ld s5, 152(sp)",
    "    ld s6, 160(sp)",
    "    ld s7, 168(sp)",
    "    ld s8, 176(sp)",
    "    ld s9, 184(sp)",
    "    ld s10,192(sp)",
    "    ld s11,200(sp)",
    "    ld t3, 208(sp)",
    "    ld t4, 216(sp)",
    "    ld t5, 224(sp)",
    "    ld t6, 232(sp)",
    "    addi sp, sp, 256",
    "    sret",
);

#[repr(C)]
pub struct Config {
    /// Legacy virtio-mmio register base.
    pub mmio: u64,
    /// PLIC claim/complete register for the NIC owner's S-mode context.
    pub claim: u64,
    pub rx_queue: u64,
    pub tx_queue: u64,
    pub rx_buffers: u64,
    pub tx_buffers: u64,
    /// Driver-produced Ethernet frames.
    pub rx_ring: u64,
    /// Consumer-produced Ethernet frames.
    pub tx_ring: u64,
    /// Optional device-continuation-v1 input inside the successor capsule.
    pub continuation: u64,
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
    rx_ring: 0,
    tx_ring: 0,
    continuation: 0,
};

// ready, startup error, NIC RX, NIC TX, drops, RX used, TX avail,
// RX-ring producer, TX-ring consumer, malformed-ring observations.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 10] = [
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
];

/// Operator/constructor request and driver acknowledgement for device transfer.
#[used]
#[no_mangle]
pub static CONTROL: AtomicU64 = AtomicU64::new(CONTROL_RUNNING);

/// Semantic state that survives resetting and rebuilding the virtqueues.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct NetContinuation {
    magic: u64,
    version: u16,
    length: u16,
    flags: u32,
    features: u64,
    mac: u64,
    rx_producer: u64,
    rx_consumer: u64,
    tx_producer: u64,
    tx_consumer: u64,
    nic_rx: u64,
    nic_tx: u64,
    drops: u64,
    crc32: u32,
    reserved: u32,
}

#[used]
#[no_mangle]
pub static mut CONTINUATION: NetContinuation = NetContinuation {
    magic: 0,
    version: 0,
    length: 0,
    flags: 0,
    features: 0,
    mac: 0,
    rx_producer: 0,
    rx_consumer: 0,
    tx_producer: 0,
    tx_consumer: 0,
    nic_rx: 0,
    nic_tx: 0,
    drops: 0,
    crc32: 0,
    reserved: 0,
};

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
            rx_ring: read_volatile(addr_of!(CONFIG.rx_ring)),
            tx_ring: read_volatile(addr_of!(CONFIG.tx_ring)),
            continuation: read_volatile(addr_of!(CONFIG.continuation)),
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

fn acknowledge_transition(generation: u64) {
    let result: u64;
    unsafe {
        asm!(
            "fence rw, rw",
            "ecall",
            inlateout("a0") generation => result,
            in("a7") LOCAL_ACK_MAGIC,
            options(nostack),
        );
    }
    if result != 0 {
        fail(9);
    }
}

fn crc32(data: &[u8]) -> u32 {
    let mut crc = !0u32;
    for &byte in data {
        crc ^= byte as u32;
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
        }
    }
    !crc
}

unsafe fn clear_virtqueue(queue: u64) {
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
    clear_virtqueue(queue);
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
    io_fence();
    write_u16(avail(c.rx_queue) + 2, QUEUE_SIZE as u16);
}

#[inline]
fn io_fence() {
    unsafe { asm!("fence iorw, iorw", options(nostack)) }
}

unsafe fn load_continuation(c: &Config) -> Result<Option<NetContinuation>, u64> {
    if c.continuation == 0 {
        return Ok(None);
    }
    if c.continuation & 7 != 0 {
        return Err(7);
    }
    let continuation = read_volatile(c.continuation as *const NetContinuation);
    let covered = core::slice::from_raw_parts(
        &continuation as *const NetContinuation as *const u8,
        core::mem::size_of::<NetContinuation>() - 8,
    );
    if continuation.magic != CONTINUATION_MAGIC
        || continuation.version != CONTINUATION_VERSION
        || continuation.length as usize != core::mem::size_of::<NetContinuation>()
        || continuation.flags != 0
        || continuation.reserved != 0
        || continuation.crc32 != crc32(covered)
        || continuation.features != F_MAC as u64
        || continuation.mac >> 48 != 0
        || continuation.rx_producer != atomic(c.rx_ring + RING_PRODUCER).load(Ordering::Acquire)
        || continuation.rx_consumer != atomic(c.rx_ring + RING_CONSUMER).load(Ordering::Acquire)
        || continuation.tx_producer != atomic(c.tx_ring + RING_PRODUCER).load(Ordering::Acquire)
        || continuation.tx_consumer != atomic(c.tx_ring + RING_CONSUMER).load(Ordering::Acquire)
        || continuation
            .rx_producer
            .wrapping_sub(continuation.rx_consumer)
            > RING_CAPACITY
        || continuation
            .tx_producer
            .wrapping_sub(continuation.tx_consumer)
            > RING_CAPACITY
        || continuation.tx_producer != continuation.tx_consumer
    {
        return Err(7);
    }
    Ok(Some(continuation))
}

unsafe fn start_device(c: &Config, inherited: Option<&NetContinuation>) -> u64 {
    STATS[0].store(0, Ordering::Release);
    {
        w32(c.mmio, STATUS, 0);
        w32(c.mmio, STATUS, S_ACKNOWLEDGE);
        w32(c.mmio, STATUS, S_ACKNOWLEDGE | S_DRIVER);
        w32(c.mmio, DEVICE_FEATURES_SEL, 0);
        if r32(c.mmio, DEVICE_FEATURES) & F_MAC == 0 {
            return 3;
        }
        w32(c.mmio, DRIVER_FEATURES_SEL, 0);
        w32(c.mmio, DRIVER_FEATURES, F_MAC);
        let mac = mac_word(c.mmio);
        if inherited.is_some_and(|state| state.features != F_MAC as u64 || state.mac != mac) {
            w32(c.mmio, STATUS, 0);
            return 8;
        }
        w32(c.mmio, GUEST_PAGE_SIZE, 4096);
        if !install_queue(c.mmio, RX_QUEUE, c.rx_queue)
            || !install_queue(c.mmio, TX_QUEUE, c.tx_queue)
        {
            return 4;
        }
        // Queue-local cursors do not cross reset. Semantic Ethernet-ring
        // cursors remain in their shared headers and are merely mirrored here.
        STATS[5].store(0, Ordering::Relaxed);
        STATS[6].store(0, Ordering::Relaxed);
        STATS[7].store(
            atomic(c.rx_ring + RING_PRODUCER).load(Ordering::Acquire),
            Ordering::Relaxed,
        );
        STATS[8].store(
            atomic(c.tx_ring + RING_CONSUMER).load(Ordering::Acquire),
            Ordering::Relaxed,
        );
        // The polling owner reclaims TX by used index. Completion interrupts
        // would only add contention to the NIC's shared interrupt source.
        write_u16(avail(c.tx_queue), AVAIL_NO_INTERRUPT);
        post_all_rx(&c);
        w32(c.mmio, STATUS, S_ACKNOWLEDGE | S_DRIVER | S_DRIVER_OK);
        let status = r32(c.mmio, STATUS);
        if status & S_FAILED != 0 || status & S_DRIVER_OK == 0 {
            return 5;
        }
        if let Some(state) = inherited {
            STATS[2].store(state.nic_rx, Ordering::Relaxed);
            STATS[3].store(state.nic_tx, Ordering::Relaxed);
            STATS[4].store(state.drops, Ordering::Relaxed);
        }
        STATS[0].store(1, Ordering::Release);

        // Use an allocator-visible operand. Naming `t0` only in the assembly
        // text hides the clobber from LLVM; in an active polling loop it may
        // legitimately keep a live pointer there.
        if c.claim != 0 {
            asm!(
                "csrs sie, {mask}",
                "csrsi sstatus, 2",
                mask = in(reg) 0x200usize,
                options(nomem, nostack)
            );
        }
        0
    }
}

unsafe fn mac_word(mmio: u64) -> u64 {
    let mut mac = 0u64;
    for i in 0..6 {
        mac |= (read_volatile((mmio + NET_CONFIG as u64 + i) as *const u8) as u64) << (8 * i);
    }
    mac
}

unsafe fn publish_continuation(c: &Config, features: u64, mac: u64) {
    let mut continuation = NetContinuation {
        magic: CONTINUATION_MAGIC,
        version: CONTINUATION_VERSION,
        length: core::mem::size_of::<NetContinuation>() as u16,
        flags: 0,
        features,
        mac,
        rx_producer: atomic(c.rx_ring + RING_PRODUCER).load(Ordering::Acquire),
        rx_consumer: atomic(c.rx_ring + RING_CONSUMER).load(Ordering::Acquire),
        tx_producer: atomic(c.tx_ring + RING_PRODUCER).load(Ordering::Acquire),
        tx_consumer: atomic(c.tx_ring + RING_CONSUMER).load(Ordering::Acquire),
        nic_rx: STATS[2].load(Ordering::Acquire),
        nic_tx: STATS[3].load(Ordering::Acquire),
        drops: STATS[4].load(Ordering::Acquire),
        crc32: 0,
        reserved: 0,
    };
    let covered = core::slice::from_raw_parts(
        &continuation as *const NetContinuation as *const u8,
        core::mem::size_of::<NetContinuation>() - 8,
    );
    continuation.crc32 = crc32(covered);
    write_volatile(core::ptr::addr_of_mut!(CONTINUATION), continuation);
    io_fence();
}

unsafe fn quiesce(c: &Config) {
    asm!("csrc sie, {0}", in(reg) 0x200usize, options(nomem, nostack));
    STATS[0].store(0, Ordering::Release);

    // The producer must already be stopped by the world constructor. Consume
    // every published frame, and wait until the device has used every submitted
    // descriptor, before reset can be a truthful DMA boundary.
    loop {
        while drain_shared_tx(c) {}
        let producer = atomic(c.tx_ring + RING_PRODUCER).load(Ordering::Acquire);
        let consumer = atomic(c.tx_ring + RING_CONSUMER).load(Ordering::Acquire);
        let submitted = STATS[6].load(Ordering::Acquire) as u16;
        let completed = read_u16(used(c.tx_queue) + 2);
        if producer == consumer && submitted == completed {
            break;
        }
        core::hint::spin_loop();
    }

    let features = F_MAC as u64;
    let mac = mac_word(c.mmio);
    w32(c.mmio, STATUS, 0);
    io_fence();
    // Reset has synchronously withdrawn the queue PFNs. No new DMA can race
    // this final harvest of completions already written to RAM.
    drain_device_rx(c);
    publish_continuation(c, features, mac);
    CONTROL.store(CONTROL_QUIESCED, Ordering::Release);
}

#[no_mangle]
pub extern "C" fn net_start(generation: u64) -> ! {
    let c = config();
    if c.mmio == 0 || c.rx_queue == 0 || c.tx_queue == 0 || c.rx_buffers == 0 || c.tx_buffers == 0 {
        fail(1);
    }
    if unsafe { !valid_ring(c.rx_ring) || !valid_ring(c.tx_ring) } {
        fail(2);
    }
    let inherited = match unsafe { load_continuation(&c) } {
        Ok(inherited) => inherited,
        Err(error) => fail(error),
    };
    if inherited.is_some() {
        // Everything above is RAM-only validation. This ecall ends the rollback
        // window and atomically grants the descriptor's withheld MMIO range;
        // no device register is touched while the successor is provisional.
        acknowledge_transition(generation);
    }
    let error = unsafe { start_device(&c, inherited.as_ref()) };
    if error != 0 {
        fail(error);
    }

    // Shared RAM has no architectural doorbell. Polling here is an explicit
    // M2 trade: it keeps the device single-owner and the gate out of the ABI.
    loop {
        match CONTROL.load(Ordering::Acquire) {
            CONTROL_RUNNING => {
                unsafe {
                    // Polling is the route-independent recovery path. Masking
                    // SEIE around the drain prevents the direct reflex on this
                    // same hart from entering the non-reentrant queue walker.
                    asm!("csrc sie, {0}", in(reg) 0x200usize, options(nomem, nostack));
                    drain_device_rx(&c);
                    if c.claim != 0 {
                        asm!("csrs sie, {0}", in(reg) 0x200usize, options(nomem, nostack));
                    }
                }
                if unsafe { !drain_shared_tx(&c) } {
                    core::hint::spin_loop();
                }
            }
            CONTROL_QUIESCE => unsafe { quiesce(&c) },
            CONTROL_QUIESCED => core::hint::spin_loop(),
            CONTROL_RESUME => {
                // The inherited record is consumed only at world entry. A
                // same-world device restart continues from live ring headers.
                let error = unsafe { start_device(&c, None) };
                if error != 0 {
                    fail(error);
                }
                CONTROL.store(CONTROL_RUNNING, Ordering::Release);
            }
            _ => fail(6),
        }
    }
}

unsafe fn publish_rx(c: &Config, rx_id: usize, device_length: usize) -> bool {
    if device_length < NET_HEADER + ETHER_HEADER || device_length > BUFFER_SIZE {
        return false;
    }
    let producer = atomic(c.rx_ring + RING_PRODUCER).load(Ordering::Relaxed);
    let consumer = atomic(c.rx_ring + RING_CONSUMER).load(Ordering::Acquire);
    let occupied = producer.wrapping_sub(consumer);
    if occupied > RING_CAPACITY {
        STATS[9].fetch_max(1, Ordering::Relaxed);
        return false;
    }
    if occupied == RING_CAPACITY {
        return false;
    }

    let length = device_length - NET_HEADER;
    if length > RING_PAYLOAD {
        return false;
    }
    let src = c.rx_buffers + (rx_id * BUFFER_SIZE + NET_HEADER) as u64;
    let slot = ring_slot(c.rx_ring, producer);
    write_volatile(slot as *mut u64, producer.wrapping_add(1));
    write_volatile((slot + 8) as *mut u64, length as u64);
    for i in 0..length {
        write_volatile(
            (slot + 16 + i as u64) as *mut u8,
            read_volatile((src + i as u64) as *const u8),
        );
    }
    let next = producer.wrapping_add(1);
    atomic(c.rx_ring + RING_PRODUCER).store(next, Ordering::Release);
    STATS[7].store(next, Ordering::Relaxed);
    true
}

unsafe fn submit_tx(c: &Config, frame: u64, frame_length: usize) -> bool {
    let tx_avail = STATS[6].load(Ordering::Relaxed) as u16;
    let tx_used = read_u16(used(c.tx_queue) + 2);
    if tx_avail.wrapping_sub(tx_used) as usize >= QUEUE_SIZE {
        return false;
    }
    let tx_id = tx_avail as usize % QUEUE_SIZE;
    let dst = c.tx_buffers + (tx_id * BUFFER_SIZE) as u64;
    for i in 0..NET_HEADER {
        write_volatile((dst + i as u64) as *mut u8, 0);
    }
    for i in 0..frame_length {
        write_volatile(
            (dst + NET_HEADER as u64 + i as u64) as *mut u8,
            read_volatile((frame + i as u64) as *const u8),
        );
    }

    write_desc(
        c.tx_queue,
        tx_id,
        dst,
        (NET_HEADER + frame_length) as u32,
        0,
    );
    write_u16(
        avail(c.tx_queue) + 4 + (2 * (tx_avail as usize % QUEUE_SIZE)) as u64,
        tx_id as u16,
    );
    io_fence();
    write_u16(avail(c.tx_queue) + 2, tx_avail.wrapping_add(1));
    io_fence();
    w32(c.mmio, QUEUE_NOTIFY, TX_QUEUE);
    STATS[6].store(tx_avail.wrapping_add(1) as u64, Ordering::Relaxed);
    STATS[3].fetch_add(1, Ordering::Relaxed);
    true
}

unsafe fn drain_shared_tx(c: &Config) -> bool {
    let consumer = atomic(c.tx_ring + RING_CONSUMER).load(Ordering::Relaxed);
    let producer = atomic(c.tx_ring + RING_PRODUCER).load(Ordering::Acquire);
    let pending = producer.wrapping_sub(consumer);
    if pending == 0 {
        return false;
    }
    if pending > RING_CAPACITY {
        STATS[9].fetch_max(1, Ordering::Relaxed);
        return false;
    }

    let slot = ring_slot(c.tx_ring, consumer);
    let sequence = read_volatile(slot as *const u64);
    let length = read_volatile((slot + 8) as *const u64) as usize;
    let valid =
        sequence == consumer.wrapping_add(1) && (ETHER_HEADER..=RING_PAYLOAD).contains(&length);
    if valid && !submit_tx(c, slot + 16, length) {
        return false;
    }
    if !valid {
        STATS[4].fetch_add(1, Ordering::Relaxed);
        STATS[9].fetch_add(1, Ordering::Relaxed);
    }
    let next = consumer.wrapping_add(1);
    atomic(c.tx_ring + RING_CONSUMER).store(next, Ordering::Release);
    STATS[8].store(next, Ordering::Relaxed);
    true
}

unsafe fn requeue_rx(c: &Config, id: usize) {
    let idx = read_u16(avail(c.rx_queue) + 2);
    write_u16(
        avail(c.rx_queue) + 4 + (2 * (idx as usize % QUEUE_SIZE)) as u64,
        id as u16,
    );
    io_fence();
    write_u16(avail(c.rx_queue) + 2, idx.wrapping_add(1));
}

unsafe fn drain_device_rx(c: &Config) {
    let mut next = STATS[5].load(Ordering::Relaxed) as u16;
    let complete = read_u16(used(c.rx_queue) + 2);
    while next != complete {
        let elem = used(c.rx_queue) + 4 + (8 * (next as usize % QUEUE_SIZE)) as u64;
        let id = read_volatile(elem as *const u32) as usize;
        let length = read_volatile((elem + 4) as *const u32) as usize;
        if id < QUEUE_SIZE {
            STATS[2].fetch_add(1, Ordering::Relaxed);
            if !publish_rx(c, id, length) {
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
            // Acknowledge before draining so a frame arriving during the drain
            // raises a fresh status bit instead of losing its wakeup.
            let pending = r32(c.mmio, INTERRUPT_STATUS);
            if pending != 0 {
                w32(c.mmio, INTERRUPT_ACK, pending);
            }
            drain_device_rx(&c);
            io_fence();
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
