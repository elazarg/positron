//! Deterministic local construction of one successor world, using RAM alone.

#![no_main]
#![no_std]

mod sha256;

use core::arch::{asm, global_asm};
use core::mem::size_of;
use core::panic::PanicInfo;
use core::ptr::{read_volatile, write_volatile};

use sha256::Sha256;

const DESCRIPTOR_LEN: u64 = 112;
const LOCAL_BECOME_MAGIC: u64 = 0x5058_4245_434f_4d45;
const CELL_SHIFT_MASK: u64 = 0x3f;
const ENTRY_OFFSET: u64 = 0x100;
const CAPSULE_OFFSET: u64 = 0x800;
const CAPSULE_LEN: u32 = 128;

pub const BUILDING: u64 = 0x5058_434f_4e53_5430; // "PXCONST0"
pub const READY: u64 = 0x5058_5245_4144_5930; // "PXREADY0"
pub const ROLLED_BACK: u64 = 0x5058_524f_4c4c_4230; // "PXROLLB0"
pub const BAD_CONFIG: u64 = 0x5058_4241_4443_4647; // "PXBADCFG"

#[repr(C)]
struct Config {
    capability: u64,
    predecessor_generation: u64,
    successor_generation: u64,
    next_commit: u64,
    code_src: u64,
    code_len: u32,
    deadline_us: u32,
    cell: u64,
    recovery_cell: u64,
    descriptor_addr: u64,
    status_addr: u64,
    target_hart: u16,
    privl: u8,
    reserved0: u8,
    reserved1: u32,
}

extern "C" {
    static _constructor0_start: u8;
    static _constructor0_end: u8;
}

global_asm!(
    ".section .text.entry",
    ".globl _constructor0_start",
    ".balign 4",
    "_constructor0_start:",
    "    call constructor0_start",
    "1:  wfi",
    "    j 1b",
);

fn put16(addr: u64, value: u16) {
    unsafe { write_volatile(addr as *mut u16, value) }
}

fn put32(addr: u64, value: u32) {
    unsafe { write_volatile(addr as *mut u32, value) }
}

fn put64(addr: u64, value: u64) {
    unsafe { write_volatile(addr as *mut u64, value) }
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

fn ranges_overlap(a: (u64, u64), b: (u64, u64)) -> bool {
    a.0 < b.1 && b.0 < a.1
}

fn build_capsule(base: u64, cfg: &Config) {
    let capsule = base + CAPSULE_OFFSET;
    for i in 0..4u64 {
        let entry = capsule + 48 + i * 20;
        put16(entry, (i + 1) as u16);
        put16(entry + 2, 1);
        put32(entry + 4, 0);
        put32(entry + 8, CAPSULE_LEN);
        put32(entry + 12, 0);
        put32(entry + 16, 0);
    }
    let body = unsafe { core::slice::from_raw_parts((capsule + 48) as *const u8, 80) };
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

fn build_descriptor(base: u64, size: u64, cfg: &Config, digest: &[u8; 32]) {
    let out = cfg.descriptor_addr;
    put16(out, 1);
    put16(out + 2, DESCRIPTOR_LEN as u16);
    put32(out + 4, 0);
    put64(out + 8, cfg.successor_generation);
    put64(out + 16, cfg.cell);
    put64(out + 24, base + ENTRY_OFFSET);
    put64(out + 32, base + size);
    put64(out + 40, base + CAPSULE_OFFSET);
    put32(out + 48, CAPSULE_LEN);
    put32(out + 52, cfg.deadline_us);
    put16(out + 56, cfg.target_hart);
    unsafe {
        write_volatile((out + 58) as *mut u8, cfg.privl);
        write_volatile((out + 59) as *mut u8, 0);
    }
    put32(out + 60, 0);
    for (i, &byte) in digest.iter().enumerate() {
        unsafe { write_volatile((out + 64 + i as u64) as *mut u8, byte) }
    }
    // This constructor owns RAM alone: no I/O cell, no shared cell. The fields
    // still have to be written, because the gate reads the whole descriptor and
    // a stale byte here would be an authority nobody granted.
    put64(out + 96, 0);
    put64(out + 104, 0);
}

#[no_mangle]
extern "C" fn constructor0_start(config_addr: u64) -> ! {
    let cfg = unsafe { &*(config_addr as *const Config) };
    put64(cfg.status_addr, BUILDING);
    let successor = cell_range(cfg.cell);
    let recovery = cell_range(cfg.recovery_cell);
    let image_start = unsafe { &_constructor0_start as *const u8 as u64 };
    let image_end = unsafe { &_constructor0_end as *const u8 as u64 };
    let recovery_valid = recovery.is_some_and(|range| {
        range_inside(range, config_addr, size_of::<Config>() as u64)
            && range_inside(range, cfg.code_src, cfg.code_len as u64)
            && range_inside(range, cfg.descriptor_addr, DESCRIPTOR_LEN)
            && range_inside(range, cfg.status_addr, 8)
            && range_inside(range, image_start, image_end - image_start)
    });
    // The successor cell is about to be zeroed byte by byte.  If the blueprint
    // names a successor that overlaps the recovery cell, that loop erases this
    // program's own image, config and status word before it can report anything —
    // the cell self-destructs instead of answering BAD_CONFIG.  The gate would
    // still refuse the transition, but a constructor that cannot say *why* it
    // refused is not a constructor.  `constructor-net` checks the same thing.
    let cells_disjoint = match (successor, recovery) {
        (Some(successor), Some(recovery)) => !ranges_overlap(successor, recovery),
        _ => false,
    };
    let valid = cells_disjoint
        && recovery_valid
        && cfg.code_len > 0
        && cfg.code_len as u64 <= CAPSULE_OFFSET - ENTRY_OFFSET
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
    let (base, end) = successor.unwrap();
    let size = end - base;
    for offset in 0..size {
        unsafe { write_volatile((base + offset) as *mut u8, 0) }
    }
    for offset in 0..cfg.code_len as u64 {
        let byte = unsafe { read_volatile((cfg.code_src + offset) as *const u8) };
        unsafe { write_volatile((base + ENTRY_OFFSET + offset) as *mut u8, byte) }
    }
    build_capsule(base, cfg);
    let cell = unsafe { core::slice::from_raw_parts(base as *const u8, size as usize) };
    let mut hash = Sha256::new();
    hash.update(cell);
    build_descriptor(base, size, cfg, &hash.finish());
    put64(cfg.status_addr, READY);
    // PXBECOME has no return register. A refusal freezes this hart on
    // the ecall with the reason in the trap's tval. Only a timeout
    // restores this context at the following instruction.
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
