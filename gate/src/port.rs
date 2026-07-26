//! The port: framing, CRC and the resynchronising receive state machine.
//!
//! Byte-for-byte mirror of `harness/protocol/codec.py`.  When the two disagree,
//! `tests/data/golden_frames.json` decides which one is wrong — the `#[cfg(test)]`
//! block at the bottom of this file replays all 46 golden frames through this
//! codec on the host, so the disagreement is found by `cargo test` and not by a
//! silent hang on a serial line at three in the morning.
//!
//! This module contains no MMIO and no assembly above the `uart` calls at the
//! very end, and those are `#[cfg(not(test))]`.  That is deliberate: the codec
//! must be testable on the host, and a codec that cannot be tested off-target
//! is a codec that gets tested by the machine.
//!
//! Two static buffers only (§9.2 — no allocation, ever): the decoder owns one
//! frame's worth of receive buffer, and `TX` holds the body of the frame being
//! sent.  Anything larger than `MAX_PAYLOAD` is chunked by the mind.

use crate::Shared;

pub const MAGIC: [u8; 4] = *b"MXWL";
pub const PROTO_VERSION: u8 = 1;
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

/// zlib/IEEE CRC-32, nibble at a time.  A 256-entry table would be 1 KiB of
/// .rodata to save a few hundred nanoseconds on a wire that is already the
/// slowest thing in the system; 16 entries is the honest trade.
const CRC_TAB: [u32; 16] = [
    0x0000_0000, 0x1db7_1064, 0x3b6e_20c8, 0x26d9_30ac, 0x76dc_4190, 0x6b6b_51f4, 0x4db2_6158,
    0x5005_713c, 0xedb8_8320, 0xf00f_9344, 0xd6d6_a3e8, 0xcb61_b38c, 0x9b64_c2b0, 0x86d3_d2d4,
    0xa00a_e278, 0xbdbd_f21c,
];

fn crc_feed(mut crc: u32, data: &[u8]) -> u32 {
    for &b in data {
        crc ^= b as u32;
        crc = (crc >> 4) ^ CRC_TAB[(crc & 0xf) as usize];
        crc = (crc >> 4) ^ CRC_TAB[(crc & 0xf) as usize];
    }
    crc
}

pub fn crc32(data: &[u8]) -> u32 {
    !crc_feed(!0, data)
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
        Decoder { buf: [0; FRAME_MAX], len: 0, consume: 0, dropped: 0, bad_crc: 0 }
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
            return Some(Frame { kind, op: get16(&self.buf, 6), tag: get32(&self.buf, 8), blen });
        }
    }

    pub fn body(&self, f: &Frame) -> &[u8] {
        &self.buf[HEADER_LEN..HEADER_LEN + f.blen]
    }

    /// True while a frame is half-received.  The actuator loop uses this to stay
    /// awake mid-frame instead of sleeping until the next watchdog tick.
    pub fn partial(&self) -> bool {
        self.len > self.consume
    }
}

// --------------------------------------------------------------------------
// The single instance, and the wire.
// --------------------------------------------------------------------------

static RX: Shared<Decoder> = Shared::new(Decoder::new());
static TX: Shared<[u8; MAX_BODY]> = Shared::new([0; MAX_BODY]);

/// The transmit body buffer.  A verb fills it and then calls `reply`/`event`
/// with the number of bytes it wrote.
pub fn tx() -> &'static mut [u8; MAX_BODY] {
    TX.get()
}

pub fn rx() -> &'static mut Decoder {
    RX.get()
}

#[cfg(not(test))]
pub fn send(kind: u8, op: u16, tag: u32, blen: usize) {
    let body = &TX.get()[..blen];
    crate::uart::put(&header(kind, op, tag, body));
    crate::uart::put(body);
}

/// At most one frame per call, so the actuator loop keeps its turn short.
#[cfg(not(test))]
pub fn poll() -> Option<Frame> {
    let d = RX.get();
    loop {
        if let Some(f) = d.next_frame() {
            return Some(f);
        }
        match crate::uart::getb() {
            Some(b) => d.push(b),
            None => return None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every `"hex": "..."` value in the golden file, in order.  A four-line
    /// scanner instead of a JSON parser, because the gate crate has no
    /// dependencies and the test must read the same file the harness writes.
    fn golden() -> Vec<Vec<u8>> {
        let src = include_str!("../../tests/data/golden_frames.json");
        let mut out = Vec::new();
        for part in src.split("\"hex\": \"").skip(1) {
            let hex = &part[..part.find('"').unwrap()];
            out.push(
                (0..hex.len() / 2)
                    .map(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).unwrap())
                    .collect::<Vec<u8>>(),
            );
        }
        out
    }

    #[test]
    fn crc_matches_zlib() {
        assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
        assert_eq!(crc32(b""), 0);
    }

    #[test]
    fn golden_file_is_complete() {
        assert_eq!(golden().len(), 46, "golden_frames.json changed shape");
    }

    /// Decode every golden frame, then re-encode it from the decoded header and
    /// body.  Byte equality in both directions is the whole contract.
    #[test]
    fn golden_frames_round_trip() {
        for (i, raw) in golden().iter().enumerate() {
            let mut d = Decoder::new();
            for &b in raw {
                d.push(b);
            }
            let f = d.next_frame().unwrap_or_else(|| panic!("frame {i} did not decode"));
            assert_eq!(HEADER_LEN + f.blen, raw.len(), "frame {i} length");
            let body = d.body(&f).to_vec();
            assert_eq!(&body[..], &raw[HEADER_LEN..], "frame {i} body");
            let h = header(f.kind, f.op, f.tag, &body);
            assert_eq!(&h[..], &raw[..HEADER_LEN], "frame {i} header re-encode");
            assert!(d.next_frame().is_none());
            assert_eq!(d.dropped, 0, "frame {i} lost bytes");
        }
    }

    /// Back-to-back frames with garbage smeared between them: the decoder must
    /// find every one, exactly as the Python decoder does.
    #[test]
    fn resynchronises_across_garbage() {
        let frames = golden();
        let mut wire: Vec<u8> = Vec::new();
        for (i, f) in frames.iter().enumerate() {
            wire.extend_from_slice(&[0x00, 0x4d, 0x58, 0xff, (i as u8)]);
            wire.extend_from_slice(f);
        }
        let mut d = Decoder::new();
        let mut seen = 0usize;
        for &b in &wire {
            d.push(b);
            while let Some(f) = d.next_frame() {
                assert_eq!(d.body(&f), &frames[seen][HEADER_LEN..]);
                seen += 1;
            }
        }
        assert_eq!(seen, frames.len());
    }

    /// A corrupted body must be rejected, and the *next* frame must still be
    /// found: a bad CRC may not wedge the port.
    #[test]
    fn bad_crc_is_dropped_not_wedged() {
        let frames = golden();
        let mut bad = frames[3].clone();
        *bad.last_mut().unwrap() ^= 0xff;
        let good = &frames[0];
        let mut d = Decoder::new();
        for &b in bad.iter().chain(good.iter()) {
            d.push(b);
        }
        let f = d.next_frame().expect("good frame after a bad one");
        assert_eq!(d.body(&f), &good[HEADER_LEN..]);
        assert!(d.bad_crc >= 1);
    }

    /// A header claiming a body larger than MAX_BODY is not a frame; the
    /// decoder must not reserve for it and must not stall.
    #[test]
    fn oversized_blen_is_hunted_past() {
        let mut junk = Vec::new();
        junk.extend_from_slice(&MAGIC);
        junk.extend_from_slice(&[1, 1, 1, 0, 0, 0, 0, 0]);
        junk.extend_from_slice(&0xffff_ffffu32.to_le_bytes());
        junk.extend_from_slice(&[0, 0, 0, 0]);
        let good = &golden()[0];
        let mut d = Decoder::new();
        for &b in junk.iter().chain(good.iter()) {
            d.push(b);
        }
        assert!(d.next_frame().is_some());
    }
}
