//! Allocation-free gate mechanisms. A platform owns the resources and
//! implements access, scheduling and recovery within its authority.
#[path = "wire.rs"]
pub mod wire;
use wire::*;

// Verb opcodes, from harness/protocol/schema.py.
pub const PEEK: u16 = 0x01;
pub const POKE: u16 = 0x02;
pub const REGS: u16 = 0x03;
pub const RUN: u16 = 0x04;
pub const PARK: u16 = 0x05;
pub const ROUTE: u16 = 0x06;
pub const TICK: u16 = 0x07;
pub const SYSREG: u16 = 0x08;
pub const PREPARE: u16 = 0x09;
pub const ACTIVATE: u16 = 0x0a;
pub const ACK: u16 = 0x0b;
pub const FINALIZE: u16 = 0x0c;

// Nak reasons, likewise.
pub const NAK_BAD_LENGTH: u16 = 2;
pub const NAK_UNKNOWN_VERB: u16 = 3;
pub const NAK_BAD_ARGS: u16 = 4;
pub const NAK_GATE_RANGE: u16 = 5;
pub const NAK_BAD_HART: u16 = 6;
pub const NAK_HART_RUNNING: u16 = 7;
pub const NAK_OUT_OF_RANGE: u16 = 9;
pub const NAK_SOVEREIGNTY: u16 = 10;
pub const NAK_BUSY: u16 = 11;
/// The address does not exist.  An *answer*, not a failure: probing an address
/// you are not sure about is the first thing an operator does (DESIGN.md §8).
pub const NAK_ACCESS_FAULT: u16 = 12;
pub const NAK_BAD_STATE: u16 = 13;
pub const NAK_HASH_MISMATCH: u16 = 14;
pub const NAK_STALE: u16 = 15;
/// Never sent as a reply: the reason a refused local `become` freezes with.
pub const NAK_UNAUTHORIZED: u16 = 16;

/// The number of registers `run` will accept in one frame.  Bounded because the
/// gate parses into no storage it did not reserve at link time.
pub const MAX_SETS: usize = 34;

pub type Refusal = (u16, u64);
pub trait Machine {
    fn gate_range(&self) -> (u64, u64);
    fn read(&mut self, address: u64, dst: &mut [u8]) -> Result<(), Refusal>;
    fn write(&mut self, address: u64, data: &[u8], scratch: &mut [u8]) -> Result<(), Refusal>;
    fn run(&mut self, hart: usize, privilege: u64, sets: &[(u16, u64)]) -> Result<(), Refusal>;
    /// Return true only if the serving hart must park itself after replying.
    fn snapshot(
        &mut self,
        hart: usize,
        park: bool,
        dst: &mut [u8; MAX_BODY],
    ) -> Result<bool, Refusal>;
}

pub struct Reply {
    pub len: usize,
    pub park_self: bool,
}

/// The caller owns the wire and sends exactly one tagged response after
/// releasing its mutable TX borrow. Other verbs belong to platform extensions.
pub fn dispatch(
    machine: &mut impl Machine,
    f: &Frame,
    body: &[u8],
    tx: &mut [u8; MAX_BODY],
) -> Result<Reply, Refusal> {
    let bad = (NAK_BAD_LENGTH, body.len() as u64);
    let mut reply = Reply {
        len: 0,
        park_self: false,
    };
    if f.kind != CMD {
        return Err((NAK_BAD_ARGS, f.kind as u64));
    }
    match f.op {
        PEEK | POKE => {
            if body.len() < 12 || (f.op == PEEK && body.len() != 12) {
                return Err(bad);
            }
            let addr = get64(body, 0);
            let len = get32(body, 8) as usize;
            if len > MAX_PAYLOAD || (f.op == POKE && body.len() != 12 + len) {
                return Err((NAK_BAD_LENGTH, len as u64));
            }
            if f.op == PEEK {
                machine.read(addr, &mut tx[..len])?;
                reply.len = len;
            } else {
                let (gs, ge) = machine.gate_range();
                if addr < ge && addr.saturating_add(len as u64) > gs {
                    return Err((NAK_GATE_RANGE, gs));
                }
                machine.write(addr, &body[12..], tx)?;
            }
        }
        REGS | PARK => {
            if body.len() != 4 {
                return Err(bad);
            }
            reply.park_self = machine.snapshot(get32(body, 0) as usize, f.op == PARK, tx)?;
            reply.len = SNAPSHOT_LEN;
        }
        RUN => {
            if body.len() < 8 {
                return Err(bad);
            }
            let n = get16(body, 6) as usize;
            if n > MAX_SETS || body.len() < 8 + 16 * n {
                return Err((NAK_BAD_LENGTH, n as u64));
            }
            let mut sets = [(0, 0); MAX_SETS];
            for (i, slot) in sets[..n].iter_mut().enumerate() {
                *slot = (get16(body, 8 + 16 * i), get64(body, 16 + 16 * i));
            }
            machine.run(get32(body, 0) as usize, body[4] as u64, &sets[..n])?;
        }
        _ => return Err((NAK_UNKNOWN_VERB, f.op as u64)),
    }
    Ok(reply)
}
