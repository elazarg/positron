//! Requests in on one stream ring, replies out on the other, records on disk.
//!
//! A frame is a 16-byte header, a body and a CRC-32 of both:
//!
//! ```text
//! u32 magic   "PXR1" for a request, "PXA1" for a reply
//! u8  op      1 put, 2 get, 3 stat
//! u8  status  zero in a request
//! u16 length  of the body
//! u64 tag     chosen by the client and echoed
//! ```
//!
//! Frames are reassembled from the byte stream, so nothing depends on how TCP
//! cut it. A header that declares more than the largest request is refused
//! and its declared bytes are discarded without being stored.

use core::arch::{asm, global_asm};
use core::cmp::min;
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

mod blk;
mod sha256;
mod store;

use store::{Entry, Store};

const STREAM_MAGIC: u64 = 0x0031_4d52_5453_5850;
const STREAM_CAPACITY: u64 = 4096;
const STREAM_HEADER: u64 = 64;

const REQUEST_MAGIC: u32 = 0x3152_5850;
const REPLY_MAGIC: u32 = 0x3141_5850;
const FRAME_HEADER: usize = 16;
const MAX_BODY: usize = store::ID_BYTES + store::MAX_PAYLOAD;
const FRAME_BYTES: usize = FRAME_HEADER + MAX_BODY + 4;
const REPLY_BYTES: usize = FRAME_HEADER + store::RECEIPT_BYTES + store::MAX_PAYLOAD + 4;

const OP_PUT: u8 = 1;
const OP_GET: u8 = 2;
const OP_STAT: u8 = 3;
const TOO_LARGE: u8 = 10;
const BAD_CHECKSUM: u8 = 11;
const BAD_REQUEST: u8 = 12;

/// Offsets inside the operator's buffer region, after the driver's pages.
const KEEP_AT: u64 = 0x2000;
const FRAME_AT: u64 = 0x3000;
const REPLY_AT: u64 = 0x4000;
const DEFAULT_TIMEOUT_MS: u64 = 5000;

global_asm!(
    ".section .text.entry",
    ".globl _record_start",
    ".balign 4",
    "_record_start:",
    "    call record_start",
    "1:  wfi",
    "    j 1b",
);

/// The first four words are the `interactive` application contract.
#[repr(C)]
pub struct Config {
    pub input: u64,
    pub output: u64,
    pub clock: u64,
    pub clock_hz: u64,
    /// Two pages for the virtqueue.
    pub queue: u64,
    /// Five pages: request header and status, data, kept record, frames.
    pub buffers: u64,
    /// `index_entries` slots of 64 bytes.
    pub index: u64,
    pub index_entries: u64,
    /// Chosen by the launcher for each boot and reported by `stat`.
    pub boot_id: u64,
    /// How long one device request may take; zero means five seconds.
    pub io_timeout_ms: u64,
    /// The virtio-mmio slots the device tree declares; zero entries unused.
    pub slots: [u64; 8],
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config {
    input: 0,
    output: 0,
    clock: 0,
    clock_hz: 0,
    queue: 0,
    buffers: 0,
    index: 0,
    index_entries: 0,
    boot_id: 0,
    io_timeout_ms: 0,
    slots: [0; 8],
};

const S_READY: usize = 0;
const S_ERROR: usize = 1;
const S_IN: usize = 2;
const S_OUT: usize = 3;
const S_REQUESTS: usize = 4;
const S_REPLIES: usize = 5;
const S_STATE: usize = 6;
const S_COMMITTED: usize = 7;
const S_TAIL: usize = 8;
const S_ANOMALIES: usize = 9;
const S_DEVICE: usize = 10;
const S_FEATURES: usize = 11;
const S_CAPACITY: usize = 12;
const S_BLK_REQUESTS: usize = 13;
const S_FLUSHES: usize = 14;
const S_RESETS: usize = 15;
const S_BAD_FRAMES: usize = 16;
const S_OVERSIZED: usize = 17;
const STAT_WORDS: usize = 18;

// ready, error, input bytes, output bytes, requests, replies, store state,
// committed records, tail slot, anomalies, device base, negotiated features,
// capacity in sectors, device requests, flushes, device resets, bytes skipped
// looking for a frame, oversized frames.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; STAT_WORDS] = [const { AtomicU64::new(0) }; STAT_WORDS];

fn fail(code: u64) -> ! {
    STATS[S_ERROR].store(code, Ordering::Release);
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

#[inline]
unsafe fn atomic(address: u64) -> &'static AtomicU64 {
    &*(address as *const AtomicU64)
}

unsafe fn valid_stream_ring(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && read_volatile(base as *const u64) == STREAM_MAGIC
        && read_volatile((base + 8) as *const u64) == STREAM_CAPACITY
}

fn checked_pending(producer: u64, consumer: u64) -> u64 {
    let pending = producer.wrapping_sub(consumer);
    if pending > STREAM_CAPACITY {
        fail(2);
    }
    pending
}

fn stream_read(base: u64, output: &mut [u8]) -> usize {
    unsafe {
        let consumer = atomic(base + 24).load(Ordering::Relaxed);
        let producer = atomic(base + 16).load(Ordering::Acquire);
        let count = min(output.len(), checked_pending(producer, consumer) as usize);
        for (offset, byte) in output[..count].iter_mut().enumerate() {
            let index = consumer.wrapping_add(offset as u64) % STREAM_CAPACITY;
            *byte = read_volatile((base + STREAM_HEADER + index) as *const u8);
        }
        if count != 0 {
            atomic(base + 24).store(consumer.wrapping_add(count as u64), Ordering::Release);
        }
        count
    }
}

fn stream_write(base: u64, data: &[u8]) -> usize {
    unsafe {
        let producer = atomic(base + 16).load(Ordering::Relaxed);
        let consumer = atomic(base + 24).load(Ordering::Acquire);
        let space = (STREAM_CAPACITY - checked_pending(producer, consumer)) as usize;
        let count = min(data.len(), space);
        for (offset, byte) in data[..count].iter().enumerate() {
            let index = producer.wrapping_add(offset as u64) % STREAM_CAPACITY;
            write_volatile((base + STREAM_HEADER + index) as *mut u8, *byte);
        }
        if count != 0 {
            atomic(base + 16).store(producer.wrapping_add(count as u64), Ordering::Release);
        }
        count
    }
}

/// Send one reply frame. Blocks while the output ring is full.
fn respond(output: u64, reply: &mut [u8], op: u8, status: u8, tag: u64, body: &[u8]) {
    reply[..4].copy_from_slice(&REPLY_MAGIC.to_le_bytes());
    reply[4] = op;
    reply[5] = status;
    reply[6..8].copy_from_slice(&(body.len() as u16).to_le_bytes());
    reply[8..16].copy_from_slice(&tag.to_le_bytes());
    reply[FRAME_HEADER..FRAME_HEADER + body.len()].copy_from_slice(body);
    let end = FRAME_HEADER + body.len();
    let crc = store::crc32(&reply[..end]);
    reply[end..end + 4].copy_from_slice(&crc.to_le_bytes());
    let mut rest = &reply[..end + 4];
    while !rest.is_empty() {
        let written = stream_write(output, rest);
        rest = &rest[written..];
        core::hint::spin_loop();
    }
    STATS[S_OUT].fetch_add(end as u64 + 4, Ordering::Relaxed);
    STATS[S_REPLIES].fetch_add(1, Ordering::Relaxed);
}

fn publish(store: &Store) {
    STATS[S_STATE].store(store.reported_state() as u64, Ordering::Relaxed);
    STATS[S_COMMITTED].store(store.committed as u64, Ordering::Relaxed);
    STATS[S_TAIL].store(store.tail as u64, Ordering::Relaxed);
    STATS[S_ANOMALIES].store(store.anomalies as u64, Ordering::Relaxed);
    STATS[S_FEATURES].store(store.blk.features as u64, Ordering::Relaxed);
    STATS[S_CAPACITY].store(store.blk.capacity, Ordering::Relaxed);
    STATS[S_BLK_REQUESTS].store(store.blk.requests, Ordering::Relaxed);
    STATS[S_FLUSHES].store(store.blk.flushes, Ordering::Relaxed);
    STATS[S_RESETS].store(store.blk.resets, Ordering::Relaxed);
}

unsafe fn region(address: u64, length: usize) -> &'static mut [u8] {
    core::slice::from_raw_parts_mut(address as *mut u8, length)
}

#[no_mangle]
pub extern "C" fn record_start() -> ! {
    let c = unsafe { core::ptr::read_volatile(addr_of!(CONFIG)) };
    if unsafe { !valid_stream_ring(c.input) || !valid_stream_ring(c.output) }
        || c.clock == 0
        || c.clock_hz < 1000
        || c.queue == 0
        || c.buffers == 0
        || c.buffers & 4095 != 0
        || c.index == 0
        || c.index & 7 != 0
        || c.index_entries == 0
    {
        fail(1);
    }
    let device = match unsafe { blk::discover(&c.slots) } {
        Ok(base) => base,
        Err(code) => fail(code),
    };
    STATS[S_DEVICE].store(device, Ordering::Relaxed);
    let timeout_ms = if c.io_timeout_ms == 0 { DEFAULT_TIMEOUT_MS } else { c.io_timeout_ms };
    let mut driver = blk::Blk::new(device, c.queue, c.buffers, c.clock, c.clock_hz / 1000 * timeout_ms);
    if unsafe { !driver.start() } {
        fail(6);
    }
    let entries = min(c.index_entries, store::MAX_SLOTS as u64) as usize;
    let index = unsafe { core::slice::from_raw_parts_mut(c.index as *mut Entry, entries) };
    let keep = unsafe { region(c.buffers + KEEP_AT, blk::DATA_BYTES) };
    let frame = unsafe { region(c.buffers + FRAME_AT, FRAME_BYTES) };
    let reply = unsafe { region(c.buffers + REPLY_AT, REPLY_BYTES) };

    let mut store = Store::new(driver, index, keep);
    store.recover();
    publish(&store);
    STATS[S_READY].store(1, Ordering::Release);

    let mut have = 0usize;
    let mut skip = 0usize;
    loop {
        if skip != 0 {
            // Discard the body of a refused frame without keeping any of it.
            let count = stream_read(c.input, &mut frame[..min(skip, FRAME_BYTES)]);
            skip -= count;
            STATS[S_IN].fetch_add(count as u64, Ordering::Relaxed);
            if count == 0 {
                core::hint::spin_loop();
            }
            continue;
        }
        let body = if have < FRAME_HEADER {
            0
        } else {
            u16::from_le_bytes([frame[6], frame[7]]) as usize
        };
        let need = if have < FRAME_HEADER { FRAME_HEADER } else { FRAME_HEADER + body + 4 };
        if have < need {
            let count = stream_read(c.input, &mut frame[have..need]);
            if count == 0 {
                core::hint::spin_loop();
                continue;
            }
            have += count;
            STATS[S_IN].fetch_add(count as u64, Ordering::Relaxed);
            if have < FRAME_HEADER {
                continue;
            }
            if have == FRAME_HEADER {
                // A complete header has just arrived: judge it before reading on.
                let magic = u32::from_le_bytes([frame[0], frame[1], frame[2], frame[3]]);
                if magic != REQUEST_MAGIC {
                    frame.copy_within(1..FRAME_HEADER, 0);
                    have -= 1;
                    STATS[S_BAD_FRAMES].fetch_add(1, Ordering::Relaxed);
                    continue;
                }
                let declared = u16::from_le_bytes([frame[6], frame[7]]) as usize;
                if declared > MAX_BODY {
                    let tag = tag_of(frame);
                    let op = frame[4];
                    STATS[S_OVERSIZED].fetch_add(1, Ordering::Relaxed);
                    respond(c.output, reply, op, TOO_LARGE, tag, &[]);
                    skip = declared + 4;
                    have = 0;
                }
                continue;
            }
            if have < need {
                continue;
            }
        }

        let end = FRAME_HEADER + body;
        let op = frame[4];
        let tag = tag_of(frame);
        have = 0;
        STATS[S_REQUESTS].fetch_add(1, Ordering::Relaxed);
        let crc = u32::from_le_bytes([frame[end], frame[end + 1], frame[end + 2], frame[end + 3]]);
        if crc != store::crc32(&frame[..end]) {
            respond(c.output, reply, op, BAD_CHECKSUM, tag, &[]);
            continue;
        }
        let request = &frame[FRAME_HEADER..end];
        match op {
            OP_STAT if request.is_empty() => {
                let mut out = [0u8; 56];
                out[0..8].copy_from_slice(&store.store_id.to_le_bytes());
                out[8..16].copy_from_slice(&c.boot_id.to_le_bytes());
                out[16..20].copy_from_slice(&store.reported_state().to_le_bytes());
                out[20..24].copy_from_slice(&store.blk.features.to_le_bytes());
                out[24..28].copy_from_slice(&store.slot_count.to_le_bytes());
                out[28..32].copy_from_slice(&store.tail.to_le_bytes());
                out[32..36].copy_from_slice(&store.committed.to_le_bytes());
                out[36..40].copy_from_slice(&store.anomalies.to_le_bytes());
                out[40..44].copy_from_slice(&(store.in_doubt() as u32).to_le_bytes());
                out[44..48].copy_from_slice(&(store::MAX_PAYLOAD as u32).to_le_bytes());
                out[48..56].copy_from_slice(&store.blk.capacity.to_le_bytes());
                respond(c.output, reply, op, store::OK, tag, &out);
            }
            OP_GET if request.len() == store::ID_BYTES => {
                // The body is assembled after the reply header, in place.
                let (head, tail) = reply.split_at_mut(FRAME_HEADER);
                let (status, length) = store.get(request, tail);
                finish_in_place(c.output, head, tail, op, status, tag, length);
            }
            OP_PUT if request.len() >= store::ID_BYTES => {
                let (id, payload) = request.split_at(store::ID_BYTES);
                store.put(id, payload, |status, body| {
                    respond(c.output, reply, op, status, tag, body)
                });
            }
            _ => respond(c.output, reply, op, BAD_REQUEST, tag, &[]),
        }
        publish(&store);
    }
}

fn tag_of(frame: &[u8]) -> u64 {
    let mut tag = [0u8; 8];
    tag.copy_from_slice(&frame[8..16]);
    u64::from_le_bytes(tag)
}

/// Frame and send a reply whose body is already in `tail`.
fn finish_in_place(output: u64, head: &mut [u8], tail: &mut [u8], op: u8, status: u8, tag: u64, length: usize) {
    head[..4].copy_from_slice(&REPLY_MAGIC.to_le_bytes());
    head[4] = op;
    head[5] = status;
    head[6..8].copy_from_slice(&(length as u16).to_le_bytes());
    head[8..16].copy_from_slice(&tag.to_le_bytes());
    // CRC-32 over header then body, continued across the two slices.
    let mut crc = !0u32;
    for part in [&head[..], &tail[..length]] {
        for &byte in part {
            crc ^= byte as u32;
            for _ in 0..8 {
                crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
            }
        }
    }
    tail[length..length + 4].copy_from_slice(&(!crc).to_le_bytes());
    for part in [&head[..], &tail[..length + 4]] {
        let mut rest = part;
        while !rest.is_empty() {
            let written = stream_write(output, rest);
            rest = &rest[written..];
            core::hint::spin_loop();
        }
    }
    STATS[S_OUT].fetch_add((FRAME_HEADER + length + 4) as u64, Ordering::Relaxed);
    STATS[S_REPLIES].fetch_add(1, Ordering::Relaxed);
}

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    fail(0xffff)
}
