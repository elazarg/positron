//! PXPT v2 framing, shared by the operator and both gate implementations.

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
pub const EV_HELLO: u16 = 0x81;
pub const EV_TRAP: u16 = 0x82;
pub const EV_IRQ: u16 = 0x83;
pub const EV_TICK: u16 = 0x84;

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
