//! Verb dispatch — the whole of what the machine will do for the operator.
//!
//! Eight verbs, and every one of them is an actuator: it performs the operation
//! or it says mechanically why it could not. There is no arm here that weighs one
//! request against another, no admission test, and no interpretation of what the
//! operator "meant". Anti-requirement §9.1 is satisfied by there being nothing to
//! choose between.
//!
//! Every refusal is a `NAK` carrying the original tag. An unanswered tag is a
//! hung mind, so a frame is never dropped silently — not even one naming a verb
//! this gate has never heard of.

use core::sync::atomic::Ordering;

use crate::platform::gate_range;
use crate::port::{get16, get32, get64, put32, put64, Frame, MAX_PAYLOAD};
use crate::{clint, csr, harts, port, route};

// Verb opcodes, from harness/protocol/schema.py.
const PEEK: u16 = 0x01;
const POKE: u16 = 0x02;
const REGS: u16 = 0x03;
const RUN: u16 = 0x04;
const PARK: u16 = 0x05;
const ROUTE: u16 = 0x06;
const TICK: u16 = 0x07;
const SYSREG: u16 = 0x08;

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

/// The number of registers `run` will accept in one frame.  Bounded because the
/// gate parses into no storage it did not reserve at link time.
const MAX_SETS: usize = 34;

pub fn dispatch(f: &Frame, body: &[u8]) {
    match f.op {
        PEEK => peek(f, body),
        POKE => poke(f, body),
        REGS => regs(f, body),
        RUN => run(f, body),
        PARK => park(f, body),
        ROUTE => route_verb(f, body),
        TICK => tick(f, body),
        SYSREG => sysreg(f, body),
        _ => port::nak(f.tag, NAK_UNKNOWN_VERB, f.op as u64),
    }
}

// -- peek / poke --------------------------------------------------------------

fn peek(f: &Frame, body: &[u8]) {
    if body.len() != 12 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let addr = get64(body, 0);
    let len = get32(body, 8) as usize;
    if len > MAX_PAYLOAD {
        return port::nak(f.tag, NAK_BAD_LENGTH, len as u64);
    }
    // A mind that cannot read its own trusted base cannot audit it, so `peek` of
    // the gate's range is allowed.  DESIGN.md §4 refuses only `poke`.
    let tx = port::tx();
    for i in 0..len {
        // Byte at a time, volatile.  Deliberately not widened: some MMIO
        // registers behave differently or fault on the wrong access width, and
        // this is a debugger's peek, not a memcpy.
        tx[i] = unsafe { core::ptr::read_volatile((addr as usize + i) as *const u8) };
    }
    port::reply(f.op, f.tag, len);
}

fn poke(f: &Frame, body: &[u8]) {
    if body.len() < 12 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let addr = get64(body, 0);
    let len = get32(body, 8) as usize;
    let data = &body[12..];
    if data.len() != len || len > MAX_PAYLOAD {
        return port::nak(f.tag, NAK_BAD_LENGTH, len as u64);
    }
    let (gs, ge) = gate_range();
    let lo = addr;
    let hi = addr.saturating_add(len as u64);
    if lo < ge && hi > gs {
        // The gate's one refusal about memory, and the reason the trust floor
        // exists: nothing installable may rewrite the thing that guarantees the
        // operator can come back.
        return port::nak(f.tag, NAK_GATE_RANGE, gs);
    }
    for (i, b) in data.iter().enumerate() {
        unsafe { core::ptr::write_volatile((addr as usize + i) as *mut u8, *b) };
    }
    port::reply(f.op, f.tag, 0);
}

// -- regs / run / park --------------------------------------------------------

fn regs(f: &Frame, body: &[u8]) {
    if body.len() != 4 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let hart = get32(body, 0) as usize;
    if !harts::present(hart) {
        return port::nak(f.tag, NAK_BAD_HART, hart as u64);
    }
    if harts::ctl(hart).state.load(Ordering::Acquire) == harts::ST_RUNNING {
        // A register file read out from under a running hart is not a snapshot of
        // anything.  Saying so beats handing the mind a plausible fiction.
        return port::nak(f.tag, NAK_HART_RUNNING, hart as u64);
    }
    let n = port::write_snapshot(harts::ctl(hart), 0);
    port::reply(f.op, f.tag, n);
}

fn run(f: &Frame, body: &[u8]) {
    if body.len() < 8 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let hart = get32(body, 0) as usize;
    let privl = body[4] as u64;
    let nsets = get16(body, 6) as usize;
    if nsets > MAX_SETS || body.len() < 8 + 16 * nsets {
        return port::nak(f.tag, NAK_BAD_LENGTH, nsets as u64);
    }
    let mut sets = [(0u16, 0u64); MAX_SETS];
    for i in 0..nsets {
        let off = 8 + 16 * i;
        sets[i] = (get16(body, off), get64(body, off + 8));
    }
    let pc = sets[..nsets]
        .iter()
        .find(|&&(r, _)| r == 32)
        .map(|&(_, v)| v)
        .unwrap_or(0);

    match harts::run(hart, pc, privl, &sets[..nsets]) {
        Ok(()) => port::reply(f.op, f.tag, 0),
        Err(harts::Refusal::BadHart) => port::nak(f.tag, NAK_BAD_HART, hart as u64),
        Err(harts::Refusal::Running) => port::nak(f.tag, NAK_HART_RUNNING, hart as u64),
        Err(harts::Refusal::Busy) => port::nak(f.tag, NAK_BUSY, hart as u64),
        Err(harts::Refusal::Sovereignty) => port::nak(f.tag, NAK_SOVEREIGNTY, privl),
    }
}

fn park(f: &Frame, body: &[u8]) {
    if body.len() != 4 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let hart = get32(body, 0) as usize;
    match harts::park(hart) {
        Ok(()) => {
            let n = port::write_snapshot(harts::ctl(hart), 0);
            port::reply(f.op, f.tag, n);
        }
        Err(harts::Refusal::BadHart) => port::nak(f.tag, NAK_BAD_HART, hart as u64),
        Err(harts::Refusal::Busy) => port::nak(f.tag, NAK_BUSY, hart as u64),
        Err(_) => port::nak(f.tag, NAK_BAD_ARGS, hart as u64),
    }
}

// -- route / tick / sysreg ----------------------------------------------------

fn route_verb(f: &Frame, body: &[u8]) {
    if body.len() != 12 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let vec = get16(body, 0);
    let kind = body[2];
    let privl = body[3];
    let pc = get64(body, 4);
    match route::set(vec, kind, pc, privl) {
        Ok(()) => port::reply(f.op, f.tag, 0),
        Err(route::Refusal::BadArgs) => port::nak(f.tag, NAK_BAD_ARGS, vec as u64),
        Err(route::Refusal::Sovereignty) => port::nak(f.tag, NAK_SOVEREIGNTY, vec as u64),
        Err(route::Refusal::Full) => port::nak(f.tag, NAK_OUT_OF_RANGE, vec as u64),
    }
}

fn tick(f: &Frame, body: &[u8]) {
    if body.len() != 4 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let want = get32(body, 0);
    let got = clint::clamp(want);
    harts::TICK_US.store(got, Ordering::Relaxed);
    clint::arm(csr::hartid(), got);
    let tx = port::tx();
    put32(tx, 0, got);
    // The reply carries what was *installed*, not what was asked for.  The
    // watchdog can be moved inside its window and can never be switched off, and
    // an operator who asked for zero is told what it actually got.
    port::reply(f.op, f.tag, 4);
    if want != got {
        let _ = NAK_OUT_OF_RANGE; // clamping is not a refusal; the reply is the answer
    }
}

fn sysreg(f: &Frame, body: &[u8]) {
    if body.len() != 12 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let num = get16(body, 0);
    let write = body[2] != 0;
    let value = get64(body, 4);
    let got = if write { csr::write(num, value) } else { csr::read(num) };
    match got {
        Some(v) => {
            let tx = port::tx();
            put64(tx, 0, v);
            port::reply(f.op, f.tag, 8);
        }
        // Not a silent zero: this gate genuinely cannot name that register, and
        // the reason is §9.8 forbidding it from generating the instruction.
        None => port::nak(f.tag, NAK_BAD_ARGS, num as u64),
    }
}
