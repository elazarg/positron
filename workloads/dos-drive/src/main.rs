//! One requester, one drive owner. The host supplies backing blocks on misses.
#![no_std]
#![no_main]

use core::arch::asm;
use core::ptr::{copy_nonoverlapping, read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

const BLOCK: usize = 16 * 1024;
const SLOTS: usize = 512;
const CACHE: usize = 0x81000000;
const READ: u64 = 1;
const FILL: u64 = 2;
const WRITE: u64 = 3;
const PROTECT: u64 = 4;
const STATS: u64 = 5;
const READ_FOLDED: u64 = 6;
const READY: u64 = 1 << 32;
const OK: u64 = 0;
const MISS: u64 = 1;
const READ_ONLY: u64 = 2;
const INVALID: u64 = 3;

#[derive(Clone, Copy, PartialEq)]
#[repr(C)]
struct Tag {
    file: u64,
    revision: u64,
    block: u64,
}

#[repr(C)]
struct Request {
    op: u64,
    tag: Tag,
    start: u64,
    count: u64,
    valid: u64,
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct Counters {
    hits: u64,
    misses: u64,
    read: u64,
    writes: u64,
    denied: u64,
    protected: u64,
}

#[repr(C)]
pub struct Mail {
    ticket: AtomicU64,
    done: AtomicU64,
    req: Request,
    result: u64,
    counters: Counters,
    // The payload begins at byte 128.
    data: [u8; BLOCK],
}

#[no_mangle]
#[link_section = ".text.entry"]
pub unsafe extern "C" fn drive_start(mail: *mut Mail) -> ! {
    let blank = Tag {
        file: 0,
        revision: 0,
        block: 0,
    };
    let mut tags = [blank; SLOTS];
    let mut lengths = [0usize; SLOTS];
    let mut shift = 0;
    let mut stats = Counters::default();
    let mut previous = 0;
    let mut idle = 0u64;
    let mut budget = 500_000;
    loop {
        let ticket = (*mail).ticket.load(Ordering::Acquire);
        if ticket == previous {
            // Avoid spinning an entire host core between bursts of file traffic.
            if idle == budget {
                asm!("wfi");
            } else {
                idle += 1;
            }
            continue;
        }
        let r = read_volatile(&(*mail).req);
        if matches!(r.op, READ | READ_FOLDED) {
            // Return the previous interval's poll count in the consumed
            // request. The new budget affects the wait AFTER this request.
            write_volatile(&mut (*mail).req.valid, idle);
            budget = if r.valid & READY == 0 {
                500_000
            } else {
                16_000_000
            };
        }
        idle = 0;
        // Only a read can change placement. Retire all tags before changing
        // the index, so a later write can never leave a stale alias behind.
        let requested = r.valid & !READY;
        let valid_shift = (1..=32).contains(&requested);
        let placement = match r.op {
            READ => 0,
            READ_FOLDED if valid_shift => requested,
            _ => shift,
        };
        if placement != shift {
            tags.fill(blank);
            shift = placement;
        }
        let high = if shift == 0 { 0 } else { r.tag.block >> shift };
        let i = (r.tag.file.wrapping_mul(131) ^ r.tag.block ^ high) as usize % SLOTS;
        let block = (CACHE + i * BLOCK) as *mut u8;
        let buf = (*mail).data.as_mut_ptr();
        let end = r.start.saturating_add(r.count);
        let bounded = r.tag.file != 0 && end <= BLOCK as u64;
        let mut result = OK;
        match r.op {
            READ | READ_FOLDED | FILL if bounded && (r.op != READ_FOLDED || valid_shift) => {
                if r.op == FILL && r.valid <= BLOCK as u64 && end <= r.valid {
                    copy_nonoverlapping(buf, block, r.valid as usize);
                    tags[i] = r.tag;
                    lengths[i] = r.valid as usize;
                }
                if tags[i] == r.tag && end <= lengths[i] as u64 {
                    copy_nonoverlapping(block.add(r.start as usize), buf, r.count as usize);
                    if r.op != FILL {
                        stats.hits += 1;
                    }
                    stats.read += r.count;
                } else if r.op != FILL {
                    stats.misses += 1;
                    result = MISS;
                } else {
                    result = INVALID;
                }
            }
            WRITE if stats.protected != 0 => {
                stats.denied += 1;
                result = READ_ONLY;
            }
            WRITE if bounded => {
                tags[i] = blank;
                stats.writes += r.count;
            }
            PROTECT if r.start <= 1 => stats.protected = r.start,
            STATS => {}
            _ => result = INVALID,
        }
        write_volatile(&mut (*mail).result, result);
        write_volatile(&mut (*mail).counters, stats);
        previous = ticket;
        (*mail).done.store(ticket, Ordering::Release);
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
