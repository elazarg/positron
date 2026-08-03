//! Deterministic local construction of one reset-safe virtio-net successor.

#![no_main]
#![no_std]

#[path = "../../constructor0/src/sha256.rs"]
mod sha256;

use core::arch::{asm, global_asm};
use core::mem::size_of;
use core::panic::PanicInfo;
use core::ptr::{read_volatile, write_volatile};

use sha256::Sha256;

const DESCRIPTOR_LEN: u64 = 112;
const LOCAL_BECOME_MAGIC: u64 = 0x5058_4245_434f_4d45;
const CELL_SHIFT_MASK: u64 = 0x3f;
const CELL_BYTES: u64 = 0x2_0000;
const DRIVER_CONFIG_BYTES: u64 = 9 * 8;

const RX_QUEUE: u64 = 0x1000;
const TX_QUEUE: u64 = 0x3000;
const RX_BUFFERS: u64 = 0x5000;
const TX_BUFFERS: u64 = 0x9000;
const RING_BYTES: u64 = 0x4040;
const CAPSULE: u64 = 0x1_7000;
const CAPSULE_LEN: u32 = 224;
const DEVICE_PAYLOAD: u64 = CAPSULE + 128;
const CONTINUATION_BYTES: u64 = 96;

const RING_MAGIC: u64 = 0x3147_4e49_5257_5850;
const RING_CAPACITY: u64 = 8;
const RING_STRIDE: u64 = 2048;
const CONTINUATION_MAGIC: u64 = u64::from_le_bytes(*b"PXNETC1\0");

pub const BUILDING: u64 = 0x5058_4e43_4f4e_5330; // "PXNCONS0"
pub const READY: u64 = 0x5058_4e52_4541_4430; // "PXNREAD0"
pub const ROLLED_BACK: u64 = 0x5058_4e52_4f4c_4c30; // "PXNROLL0"
pub const BAD_CONFIG: u64 = 0x5058_4e42_4144_4346; // "PXNBADCF"

#[repr(C)]
struct Config {
    capability: u64,
    predecessor_generation: u64,
    successor_generation: u64,
    next_commit: u64,
    image_src: u64,
    image_len: u32,
    deadline_us: u32,
    image_config_offset: u32,
    image_entry_offset: u32,
    rx_ring_src: u64,
    tx_ring_src: u64,
    continuation_src: u64,
    mmio: u64,
    cell: u64,
    recovery_cell: u64,
    io_cell: u64,
    shared_cell: u64,
    descriptor_addr: u64,
    status_addr: u64,
    target_hart: u16,
    privl: u8,
    reserved0: u8,
    reserved1: u32,
}

extern "C" {
    static _constructor_net_start: u8;
    static _constructor_net_end: u8;
}

global_asm!(
    ".section .text.entry",
    ".globl _constructor_net_start",
    ".balign 4",
    "_constructor_net_start:",
    "    call constructor_net_start",
    "1:  wfi",
    "    j 1b",
);

fn put8(addr: u64, value: u8) {
    unsafe { write_volatile(addr as *mut u8, value) }
}

fn put16(addr: u64, value: u16) {
    unsafe { write_volatile(addr as *mut u16, value) }
}

fn put32(addr: u64, value: u32) {
    unsafe { write_volatile(addr as *mut u32, value) }
}

fn put64(addr: u64, value: u64) {
    unsafe { write_volatile(addr as *mut u64, value) }
}

fn get16(addr: u64) -> u16 {
    unsafe { read_volatile(addr as *const u16) }
}

fn get32(addr: u64) -> u32 {
    unsafe { read_volatile(addr as *const u32) }
}

fn get64(addr: u64) -> u64 {
    unsafe { read_volatile(addr as *const u64) }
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

fn cell_range(setting: u64) -> Option<(u64, u64)> {
    let shift = (setting & CELL_SHIFT_MASK) as u32;
    if !(12..=24).contains(&shift) {
        return None;
    }
    let size = 1u64 << shift;
    let start = setting & !CELL_SHIFT_MASK;
    if start & (size - 1) != 0 {
        return None;
    }
    Some((start, start.checked_add(size)?))
}

fn range_inside(cell: (u64, u64), start: u64, len: u64) -> bool {
    start
        .checked_add(len)
        .is_some_and(|end| cell.0 <= start && end <= cell.1)
}

fn ranges_overlap(left: (u64, u64), right: (u64, u64)) -> bool {
    left.0 < right.1 && right.0 < left.1
}

fn copy(dst: u64, src: u64, len: u64) {
    for offset in 0..len {
        put8(dst + offset, unsafe {
            read_volatile((src + offset) as *const u8)
        });
    }
}

fn valid_ring(base: u64, require_empty: bool) -> bool {
    let producer = get64(base + 24);
    let consumer = get64(base + 32);
    get64(base) == RING_MAGIC
        && get64(base + 8) == RING_CAPACITY
        && get64(base + 16) == RING_STRIDE
        && producer.wrapping_sub(consumer) <= RING_CAPACITY
        && (!require_empty || producer == consumer)
}

fn valid_continuation(cfg: &Config) -> bool {
    let at = cfg.continuation_src;
    let covered = unsafe { core::slice::from_raw_parts(at as *const u8, 88) };
    get64(at) == CONTINUATION_MAGIC
        && get16(at + 8) == 1
        && get16(at + 10) == CONTINUATION_BYTES as u16
        && get32(at + 12) == 0
        && get64(at + 16) == 1 << 5
        && get64(at + 24) >> 48 == 0
        && get64(at + 32) == get64(cfg.rx_ring_src + 24)
        && get64(at + 40) == get64(cfg.rx_ring_src + 32)
        && get64(at + 48) == get64(cfg.tx_ring_src + 24)
        && get64(at + 56) == get64(cfg.tx_ring_src + 32)
        && get32(at + 88) == crc32(covered)
        && get32(at + 92) == 0
}

fn write_section(entry: u64, kind: u16, payload: u64, len: u32, checksum: u32) {
    put16(entry, kind);
    put16(entry + 2, 1);
    put32(entry + 4, 0);
    put32(entry + 8, payload as u32);
    put32(entry + 12, len);
    put32(entry + 16, checksum);
}

fn build_capsule(base: u64, cfg: &Config) {
    let capsule = base + CAPSULE;
    write_section(capsule + 48, 1, 128, 0, 0);
    write_section(capsule + 68, 2, 128, 0, 0);
    let continuation = unsafe {
        core::slice::from_raw_parts(
            cfg.continuation_src as *const u8,
            CONTINUATION_BYTES as usize,
        )
    };
    write_section(
        capsule + 88,
        3,
        128,
        CONTINUATION_BYTES as u32,
        crc32(continuation),
    );
    write_section(capsule + 108, 4, CAPSULE_LEN as u64, 0, 0);
    copy(
        base + DEVICE_PAYLOAD,
        cfg.continuation_src,
        CONTINUATION_BYTES,
    );

    let body = unsafe {
        core::slice::from_raw_parts((capsule + 48) as *const u8, CAPSULE_LEN as usize - 48)
    };
    put32(capsule, u32::from_le_bytes(*b"PXCP"));
    put16(capsule + 4, 1);
    put16(capsule + 6, 48);
    put64(capsule + 8, cfg.predecessor_generation);
    put64(capsule + 16, cfg.successor_generation);
    put16(capsule + 24, 4);
    put16(capsule + 26, 0);
    put32(capsule + 28, CAPSULE_LEN);
    put32(capsule + 32, crc32(body));
    put64(capsule + 36, cfg.next_commit);
    put32(capsule + 44, 0);
}

fn patch_driver(base: u64, cfg: &Config) {
    let out = base + cfg.image_config_offset as u64;
    for (index, value) in [
        cfg.mmio,
        0, // no PLIC authority: the successor polls RX
        base + RX_QUEUE,
        base + TX_QUEUE,
        base + RX_BUFFERS,
        base + TX_BUFFERS,
        cfg.rx_ring_src,
        cfg.tx_ring_src,
        base + DEVICE_PAYLOAD,
    ]
    .into_iter()
    .enumerate()
    {
        put64(out + 8 * index as u64, value);
    }
}

fn build_descriptor(base: u64, cfg: &Config, digest: &[u8; 32]) {
    let out = cfg.descriptor_addr;
    put16(out, 1);
    put16(out + 2, DESCRIPTOR_LEN as u16);
    put32(out + 4, 0);
    put64(out + 8, cfg.successor_generation);
    put64(out + 16, cfg.cell);
    put64(out + 24, base + cfg.image_entry_offset as u64);
    put64(out + 32, base + CELL_BYTES);
    put64(out + 40, base + CAPSULE);
    put32(out + 48, CAPSULE_LEN);
    put32(out + 52, cfg.deadline_us);
    put16(out + 56, cfg.target_hart);
    put8(out + 58, cfg.privl);
    put8(out + 59, 0);
    put32(out + 60, 0);
    for (i, &byte) in digest.iter().enumerate() {
        put8(out + 64 + i as u64, byte);
    }
    put64(out + 96, cfg.io_cell);
    put64(out + 104, cfg.shared_cell);
}

#[no_mangle]
extern "C" fn constructor_net_start(config_addr: u64) -> ! {
    let cfg = unsafe { &*(config_addr as *const Config) };
    put64(cfg.status_addr, BUILDING);
    let successor = cell_range(cfg.cell);
    let recovery = cell_range(cfg.recovery_cell);
    let io = cell_range(cfg.io_cell);
    let shared = cell_range(cfg.shared_cell);
    let image_start = unsafe { &_constructor_net_start as *const u8 as u64 };
    let image_end = unsafe { &_constructor_net_end as *const u8 as u64 };
    let recovery_valid = recovery.is_some_and(|range| {
        range_inside(range, config_addr, size_of::<Config>() as u64)
            && range_inside(range, cfg.image_src, cfg.image_len as u64)
            && range_inside(range, cfg.continuation_src, CONTINUATION_BYTES)
            && range_inside(range, cfg.descriptor_addr, DESCRIPTOR_LEN)
            && range_inside(range, cfg.status_addr, 8)
            && range_inside(range, image_start, image_end - image_start)
    });
    let cells_valid = match (successor, recovery, io, shared) {
        (Some(successor), Some(recovery), Some(io), Some(shared)) => {
            successor.1 - successor.0 == CELL_BYTES
                && recovery.1 - recovery.0 == CELL_BYTES
                && (successor.1 == recovery.0 || recovery.1 == successor.0)
                && !ranges_overlap(successor, io)
                && !ranges_overlap(successor, shared)
                && !ranges_overlap(recovery, io)
                && !ranges_overlap(recovery, shared)
                && !ranges_overlap(io, shared)
                && range_inside(shared, cfg.rx_ring_src, RING_BYTES)
                && range_inside(shared, cfg.tx_ring_src, RING_BYTES)
                && cfg
                    .rx_ring_src
                    .checked_add(RING_BYTES)
                    .is_some_and(|rx_end| rx_end <= cfg.tx_ring_src)
        }
        _ => false,
    };
    let valid = cells_valid
        && recovery_valid
        && cfg.image_len > 0
        && cfg.image_len as u64 <= RX_QUEUE
        && cfg.image_entry_offset < cfg.image_len
        && cfg.image_entry_offset & 3 == 0
        && (cfg.image_config_offset as u64)
            .checked_add(DRIVER_CONFIG_BYTES)
            .is_some_and(|end| end <= cfg.image_len as u64)
        && valid_ring(cfg.rx_ring_src, false)
        && valid_ring(cfg.tx_ring_src, true)
        && valid_continuation(cfg)
        && cfg.successor_generation > cfg.predecessor_generation
        && cfg.target_hart < 8
        && cfg.privl <= 1
        && cfg.reserved0 == 0
        && cfg.reserved1 == 0;
    if !valid {
        put64(cfg.status_addr, BAD_CONFIG);
        loop {
            unsafe { asm!("wfi", options(nomem, nostack)) }
        }
    }

    let (base, _) = successor.unwrap();
    for offset in 0..CELL_BYTES {
        put8(base + offset, 0);
    }
    copy(base, cfg.image_src, cfg.image_len as u64);
    build_capsule(base, cfg);
    patch_driver(base, cfg);

    let cell = unsafe { core::slice::from_raw_parts(base as *const u8, CELL_BYTES as usize) };
    let mut hash = Sha256::new();
    hash.update(cell);
    build_descriptor(base, cfg, &hash.finish());
    put64(cfg.status_addr, READY);
    unsafe {
        asm!(
            "fence rw, rw",
            "ecall",
            in("a0") cfg.capability,
            in("a1") cfg.descriptor_addr,
            in("a2") DESCRIPTOR_LEN,
            in("a3") cfg.recovery_cell,
            in("a7") LOCAL_BECOME_MAGIC,
            options(nostack),
        );
    }
    put64(cfg.status_addr, ROLLED_BACK);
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
