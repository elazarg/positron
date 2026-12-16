//! The port: framing, CRC and the resynchronising receive state machine.
//!
//! Byte-for-byte mirror of `harness/protocol/codec.py`.  When the two disagree,
//! `tests/data/golden_frames.json` decides which one is wrong.
//!
//! **There is no host-target unit test of this codec, and there cannot be one
//! shaped like a `#[cfg(test)]` block**: `cargo test` on a `no_std` target cannot
//! find the `test` crate, and `service` calls `send`/`poll`, which are
//! `#[cfg(not(test))]`.
//!
//! What checks this codec instead is `tests/test_gate_boot.py::TestGateProtocol`,
//! which exchanges real frames with this code compiled for RISC-V and running
//! under QEMU: resynchronisation past garbage, a frame delivered in two halves, a
//! corrupted CRC, and an unknown verb that must still be NAKed with its tag. That
//! is stronger evidence than a host recompilation would have been — it tests the
//! bytes that ship — and it is weaker in exactly one way, which is worth stating:
//! it exercises the frames the harness happens to send, not every golden case.
//!
//! Two static buffers only (§9.2 — no allocation, ever): the decoder owns one
//! frame's worth of receive buffer, and `TX` holds the body of the frame being
//! sent.  Anything larger than `MAX_PAYLOAD` is chunked by the mind.

use core::sync::atomic::{AtomicU32, Ordering};

use crate::{harts::HartCtl, Shared};

pub const MAGIC: [u8; 4] = *b"PXPT";
pub const PROTO_VERSION: u8 = 2;
pub const HEADER_LEN: usize = 20;
pub const MAX_BODY: usize = 4096;
/// Largest `peek` a single frame can answer, and largest `poke` payload.
pub const MAX_PAYLOAD: usize = MAX_BODY - 16;
pub const FRAME_MAX: usize = HEADER_LEN + MAX_BODY;

// Frame kinds (header byte 5), from `schema.Kind`.
pub const CMD: u8 = 1;
pub const REPLY: u8 = 2;
pub const EVENT: u8 = 3;
pub const NAK: u8 = 4;

// Event opcodes, from harness/protocol/schema.py.
const EV_HELLO: u16 = 0x81;
const EV_TRAP: u16 = 0x82;
const EV_IRQ: u16 = 0x83;
const EV_TICK: u16 = 0x84;

/// Snapshot layout, mirrored from `schema.SNAPSHOT_CSRS`: 32 x-registers, pc,
/// priv, then mstatus mcause mepc mtval mie mip satp in that order.
pub const SNAPSHOT_WORDS: usize = 41;
pub const SNAPSHOT_LEN: usize = SNAPSHOT_WORDS * 8;

/// zlib/IEEE CRC-32, nibble at a time.  A 256-entry table would be 1 KiB of
/// .rodata to save a few hundred nanoseconds on a wire that is already the
/// slowest thing in the system; 16 entries is the honest trade.
const CRC_TAB: [u32; 16] = [
    0x0000_0000,
    0x1db7_1064,
    0x3b6e_20c8,
    0x26d9_30ac,
    0x76dc_4190,
    0x6b6b_51f4,
    0x4db2_6158,
    0x5005_713c,
    0xedb8_8320,
    0xf00f_9344,
    0xd6d6_a3e8,
    0xcb61_b38c,
    0x9b64_c2b0,
    0x86d3_d2d4,
    0xa00a_e278,
    0xbdbd_f21c,
];

fn crc_feed(mut crc: u32, data: &[u8]) -> u32 {
    for &b in data {
        crc ^= b as u32;
        crc = (crc >> 4) ^ CRC_TAB[(crc & 0xf) as usize];
        crc = (crc >> 4) ^ CRC_TAB[(crc & 0xf) as usize];
    }
    crc
}

// Little-endian accessors.  RISC-V is little-endian and so is the wire; these
// exist so no verb ever hand-rolls a shift and gets it backwards.
pub fn put16(b: &mut [u8], o: usize, v: u16) {
    b[o..o + 2].copy_from_slice(&v.to_le_bytes());
}
pub fn put32(b: &mut [u8], o: usize, v: u32) {
    b[o..o + 4].copy_from_slice(&v.to_le_bytes());
}
pub fn put64(b: &mut [u8], o: usize, v: u64) {
    b[o..o + 8].copy_from_slice(&v.to_le_bytes());
}
pub fn get16(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes([b[o], b[o + 1]])
}
pub fn get32(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}
pub fn get64(b: &[u8], o: usize) -> u64 {
    let mut v = [0u8; 8];
    v.copy_from_slice(&b[o..o + 8]);
    u64::from_le_bytes(v)
}

/// A decoded header.  The body stays in the decoder's buffer until the next
/// `next_frame`, which is why `Frame` carries a length and not a slice: the
/// gate has one receive buffer and hands out a view of it, never a copy.
#[derive(Clone, Copy)]
pub struct Frame {
    pub kind: u8,
    pub op: u16,
    pub tag: u32,
    pub blen: usize,
}

/// Fills the 20-byte header for `body` and returns it.  Split out from `send`
/// so the host tests can check the exact bytes without a UART.
pub fn header(kind: u8, op: u16, tag: u32, body: &[u8]) -> [u8; HEADER_LEN] {
    let mut h = [0u8; HEADER_LEN];
    h[0..4].copy_from_slice(&MAGIC);
    h[4] = PROTO_VERSION;
    h[5] = kind;
    put16(&mut h, 6, op);
    put32(&mut h, 8, tag);
    put32(&mut h, 12, body.len() as u32);
    // The CRC covers bytes 4..16 of the header plus the body: the magic is
    // excluded so a resynchronising decoder can compute it before it has
    // decided the magic was real.
    let crc = !crc_feed(crc_feed(!0, &h[4..16]), body);
    put32(&mut h, 16, crc);
    h
}

/// Streaming, resynchronising receive.  Maintains the invariant that whatever
/// bytes it holds start with a prefix of `MAGIC`; anything else is dropped one
/// byte at a time, exactly as `codec.FrameDecoder` does.
pub struct Decoder {
    buf: [u8; FRAME_MAX],
    len: usize,
    /// Bytes of a frame already handed to the caller, removed lazily so the
    /// caller can still read the body it was given.
    consume: usize,
    pub dropped: u32,
    pub bad_crc: u32,
}

impl Decoder {
    pub const fn new() -> Self {
        Decoder {
            buf: [0; FRAME_MAX],
            len: 0,
            consume: 0,
            dropped: 0,
            bad_crc: 0,
        }
    }

    fn shift(&mut self, n: usize) {
        self.buf.copy_within(n..self.len, 0);
        self.len -= n;
    }

    /// Drop the leading byte and re-establish the magic-prefix invariant.
    fn drop1(&mut self) {
        self.shift(1);
        self.dropped += 1;
        loop {
            let n = if self.len < 4 { self.len } else { 4 };
            if n == 0 || self.buf[..n] == MAGIC[..n] {
                return;
            }
            self.shift(1);
            self.dropped += 1;
        }
    }

    pub fn push(&mut self, b: u8) {
        if self.consume > 0 {
            let n = self.consume;
            self.consume = 0;
            self.shift(n);
        }
        // Full and still no frame: the buffer holds garbage that merely starts
        // like a header.  Losing its first byte is the only way forward.
        if self.len == FRAME_MAX {
            self.drop1();
        }
        self.buf[self.len] = b;
        self.len += 1;
        if self.len <= 4 && self.buf[..self.len] != MAGIC[..self.len] {
            self.drop1();
        }
    }

    pub fn next_frame(&mut self) -> Option<Frame> {
        if self.consume > 0 {
            let n = self.consume;
            self.consume = 0;
            self.shift(n);
        }
        loop {
            if self.len < HEADER_LEN {
                return None;
            }
            let kind = self.buf[5];
            let blen = get32(&self.buf, 12) as usize;
            if self.buf[4] != PROTO_VERSION || blen > MAX_BODY || kind == 0 || kind > NAK {
                self.drop1();
                continue;
            }
            let total = HEADER_LEN + blen;
            if self.len < total {
                return None;
            }
            let want = get32(&self.buf, 16);
            let crc = !crc_feed(crc_feed(!0, &self.buf[4..16]), &self.buf[HEADER_LEN..total]);
            if crc != want {
                self.bad_crc += 1;
                self.drop1();
                continue;
            }
            self.consume = total;
            return Some(Frame {
                kind,
                op: get16(&self.buf, 6),
                tag: get32(&self.buf, 8),
                blen,
            });
        }
    }

    pub fn body(&self, f: &Frame) -> &[u8] {
        &self.buf[HEADER_LEN..HEADER_LEN + f.blen]
    }
}

// --------------------------------------------------------------------------
// The single instance, and the wire.
// --------------------------------------------------------------------------

static RX: Shared<Decoder> = Shared::new(Decoder::new());
/// 8-aligned: `__gate_copy` may touch it a doubleword at a time, and a
/// misaligned wide access to the gate's own buffer would fault inside the gate.
#[repr(C, align(8))]
pub struct TxBuf(pub [u8; MAX_BODY]);
static TX: Shared<TxBuf> = Shared::new(TxBuf([0; MAX_BODY]));

/// The transmit body buffer.  A verb fills it and then calls `reply`/`event`
/// with the number of bytes it wrote.
/// Use the transmit scratch while the caller owns `LOCK`.
///
/// # Safety
///
/// The caller must hold the port lock until the closure returns. Transition
/// hashing has its own buffer and must not use this one. The closure shape keeps
/// the mutable borrow scoped instead of manufacturing `&'static mut`.
pub unsafe fn with_tx<R>(f: impl FnOnce(&mut [u8; MAX_BODY]) -> R) -> R {
    f(unsafe { &mut (*TX.as_ptr()).0 })
}

/// Use the decoder while the caller owns `LOCK`.
unsafe fn with_rx<R>(f: impl FnOnce(&mut Decoder) -> R) -> R {
    f(unsafe { &mut *RX.as_ptr() })
}

#[cfg(not(test))]
pub fn send(kind: u8, op: u16, tag: u32, blen: usize) {
    let body = unsafe { &(&(*TX.as_ptr()).0)[..blen] };
    if !(crate::uart::put(&header(kind, op, tag, body)) && crate::uart::put(body)) {
        // Nobody is reading.  The frame is cut short and counted; the gate
        // keeps its clock, its locks and the silence backstop.
        DROPPED.fetch_add(1, Ordering::Relaxed);
    }
}

/// Frames abandoned on a stalled wire since boot: `sysreg portdrops`.
pub static DROPPED: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);
pub const DROPS_CSR: u16 = 0x7c3;

/// At most one frame per call, so the actuator loop keeps its turn short.
#[cfg(not(test))]
pub fn poll() -> Option<Frame> {
    unsafe {
        with_rx(|d| loop {
            if let Some(f) = d.next_frame() {
                return Some(f);
            }
            match crate::uart::getb() {
                Some(b) => d.push(b),
                None => return None,
            }
        })
    }
}

fn write_snapshot_into(tx: &mut [u8; MAX_BODY], c: &HartCtl, off: usize) -> usize {
    let regs = c.regs();
    for (i, value) in regs.iter().enumerate() {
        // x0 reads as zero on any real machine and must read as zero here too:
        // a snapshot that showed something else in x0 would be a lie about the ISA.
        put64(tx, off + 8 * i, if i == 0 { 0 } else { *value });
    }
    put64(tx, off + 8 * 32, c.pc());
    put64(tx, off + 8 * 33, c.privl());
    let csrs = [
        c.snap_mstatus(),
        c.cause(),
        c.epc(),
        c.tval(),
        c.snap_mie(),
        c.snap_mip(),
        c.snap_satp(),
    ];
    for (i, v) in csrs.iter().enumerate() {
        put64(tx, off + 8 * (34 + i), *v);
    }
    off + SNAPSHOT_LEN
}

/// Write a hart's register file into the tx buffer at `off`.  Returns the length.
///
/// Called only while verb dispatch owns the port lock.
pub unsafe fn write_snapshot(c: &HartCtl, off: usize) -> usize {
    unsafe { with_tx(|tx| write_snapshot_into(tx, c, off)) }
}

fn fill_tx(f: impl FnOnce(&mut [u8; MAX_BODY])) {
    unsafe {
        with_tx(|tx| {
            f(tx);
        })
    }
}

fn fill_tx_result<R>(f: impl FnOnce(&mut [u8; MAX_BODY]) -> R) -> R {
    unsafe { with_tx(f) }
}

// --------------------------------------------------------------------------
// Replies, refusals and events.
//
// Every frame the gate sends goes through here, and every one of them is either
// under LOCK or is the panic path that has forcibly claimed it.
// --------------------------------------------------------------------------

/// Mutual exclusion on the wire, not on the machine.
///
/// Any hart may service the port from its timer trap (that is what makes the
/// operator reachable while every hart is busy), so two harts can arrive here at
/// once.  This lock serialises *the device*, and it is a `try` lock everywhere:
/// a hart that cannot have the port right now returns and gets it a tick later.
/// A blocking lock in a trap handler would be a way to lose a hart.
/// Zero means free; otherwise the value is `mhartid + 1`.
///
/// Recording the owner lets the panic path distinguish "this hart failed while
/// holding the port" (safe to reuse its buffers) from "another hart owns the
/// port" (touching the buffers would be a data race).
static LOCK: AtomicU32 = AtomicU32::new(0);

fn try_lock() -> bool {
    let owner = crate::csr::hartid() as u32 + 1;
    LOCK.compare_exchange(0, owner, Ordering::Acquire, Ordering::Relaxed)
        .is_ok()
}

fn unlock() {
    LOCK.store(0, Ordering::Release);
}

/// Send a reply for `tag`, with `blen` bytes already in the tx buffer.
pub fn reply(op: u16, tag: u32, blen: usize) {
    send(REPLY, op, tag, blen);
}

/// Refuse `tag`, mechanically and with a reason.
///
/// A NAK is never a policy decision (§9.1) — it is the gate reporting something
/// structurally impossible.  It always carries the original tag: an unanswered
/// tag is a hung mind.
pub fn nak(tag: u32, reason: u16, detail: u64) {
    fill_tx(|tx| put64(tx, 0, detail));
    send(NAK, reason, tag, 8);
}

/// The opening event.  Everything the machine knows about itself, which is very
/// little on purpose.
pub fn send_hello(nharts: usize, boot_hart: usize, dtb_addr: u64) -> bool {
    if !try_lock() {
        return false;
    }
    let (gs, ge) = crate::platform::gate_range();
    fill_tx(|tx| {
        put16(tx, 0, PROTO_VERSION as u16);
        put16(tx, 2, crate::platform::GATE_VER);
        put32(tx, 4, nharts as u32);
        put32(tx, 8, boot_hart as u32);
        put32(tx, 12, 0);
        put64(tx, 16, gs);
        put64(tx, 24, ge - gs);
        put64(tx, 32, dtb_addr);
        put32(tx, 40, 0);
        put32(tx, 44, crate::harts::TICK_US.load(Ordering::Relaxed));
    });
    send(EVENT, EV_HELLO, 0, 48);
    unlock();
    true
}

/// A context froze.  Its whole state goes out; nothing is summarised away,
/// because the mind is the debugger and a summary is what a debugger cannot use.
pub fn send_trap(hart: usize, c: &HartCtl) -> bool {
    if !try_lock() {
        return false;
    }
    let n = fill_tx_result(|tx| {
        put32(tx, 0, hart as u32);
        put32(tx, 4, 0);
        put64(tx, 8, c.cause());
        put64(tx, 16, c.tval());
        put64(tx, 24, c.epc());
        write_snapshot_into(tx, c, 32)
    });
    send(EVENT, EV_TRAP, 0, n);
    unlock();
    true
}

pub fn send_irq(source: u32, hart: u32) -> bool {
    if !try_lock() {
        return false;
    }
    fill_tx(|tx| {
        put32(tx, 0, source);
        put32(tx, 4, hart);
    });
    send(EVENT, EV_IRQ, 0, 8);
    unlock();
    true
}

/// The heartbeat.  DESIGN.md §8, steady state: "The transcript records nothing
/// but watchdog ticks."
pub fn send_tick(count: u64) {
    if !try_lock() {
        return;
    }
    let mask = crate::harts::running_mask();
    fill_tx(|tx| {
        put64(tx, 0, count);
        put64(tx, 8, mask);
    });
    send(EVENT, EV_TICK, 0, 16);
    unlock();
}

/// A bug in the trusted base, reported as a trap with a cause no ISA defines.
///
/// `0x8000_0000_0000_00ff` cannot collide with a real `mcause`: the interrupt bit
/// is set and no interrupt number that high exists.  A mind that sees it knows the
/// gate itself failed, which is different from a workload failing and needs a
/// different response.
pub fn send_gate_panic() {
    let owner = crate::csr::hartid() as u32 + 1;
    match LOCK.compare_exchange(0, owner, Ordering::Acquire, Ordering::Relaxed) {
        Ok(_) => {}
        Err(current) if current == owner => {
            // This hart panicked inside port service; its existing lease and
            // scratch borrows are no longer live once unwinding aborted.
        }
        Err(_) => return, // another hart is still using RX/TX; do not race it
    }
    fill_tx(|tx| {
        put32(tx, 0, crate::csr::hartid() as u32);
        put32(tx, 4, 0);
        put64(tx, 8, 0x8000_0000_0000_00ff);
        put64(tx, 16, 0);
        put64(tx, 24, 0);
        for i in 0..SNAPSHOT_WORDS {
            put64(tx, 32 + 8 * i, 0);
        }
    });
    send(EVENT, EV_TRAP, 0, 32 + SNAPSHOT_LEN);
    // A panic aborts rather than unwinds, so any RX/TX borrow on this hart never
    // ends. Keep the lease forever after the final diagnostic instead of
    // letting another hart create an alias. Reset is the only sound recovery
    // from a trusted-base panic.
}

/// Drain up to `budget` frames from the port, executing each.
///
/// Returns whether anything was heard, which is how the unreachable-operator
/// backstop knows the operator is still there.  Takes the lock with `try`, so a
/// hart arriving from a timer trap while another hart is mid-verb simply leaves.
pub fn service(budget: usize) -> bool {
    if !try_lock() {
        return false;
    }
    let mut heard = false;
    let mut n = 0;
    // A `run` naming this very hart takes effect when the actuator loop
    // collects it.  Answering another frame first would describe a hart that
    // is about to run as parked, with the registers it was just given.
    let own = crate::harts::ctl(crate::csr::hartid());
    while n < budget && own.cmd.load(Ordering::Acquire) != crate::harts::CMD_RUN {
        let f = match poll() {
            Some(f) => f,
            None => break,
        };
        heard = true;
        n += 1;
        if f.kind != CMD {
            // Replies and events flow the other way.  A mind that sends one is
            // confused, and saying so beats guessing what it meant.
            nak(f.tag, crate::verbs::NAK_BAD_ARGS, f.kind as u64);
            continue;
        }
        // The body is borrowed out of the decoder, and dispatch writes into the
        // separate tx buffer, so there is no aliasing between the two.
        let after = unsafe { with_rx(|d| crate::verbs::dispatch(&f, d.body(&f))) };
        if matches!(after, crate::verbs::AfterDispatch::ParkSelf) {
            // The dispatch closure has returned, so its RX borrow is over. The
            // reply is already on the wire; now release the port before this
            // hart stops executing.
            unlock();
            crate::harts::park_loop(crate::harts::ST_PARKED);
        }
    }
    unlock();
    heard
}
