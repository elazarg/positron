//! Verb dispatch — the whole of what the machine will do for the operator.
//!
//! Twelve verbs, and every one of them is an actuator: it performs the operation
//! or it says mechanically why it could not. There is no arm here that weighs
//! one request against another, no admission test, and no interpretation of what
//! the operator "meant". Anti-requirement §9.1 is satisfied by there being
//! nothing to choose between.
//!
//! Every refusal is a `NAK` carrying the original tag. An unanswered tag is a
//! hung mind, so a frame is never dropped silently — not even one naming a verb
//! this gate has never heard of.

use core::sync::atomic::Ordering;

use crate::platform::gate_range;
use crate::port::{get16, get32, get64, put32, put64, Frame, MAX_PAYLOAD};
use crate::{clint, csr, harts, port, route, transition};

// Verb opcodes, from harness/protocol/schema.py.
const PEEK: u16 = 0x01;
const POKE: u16 = 0x02;
const REGS: u16 = 0x03;
const RUN: u16 = 0x04;
const PARK: u16 = 0x05;
const ROUTE: u16 = 0x06;
const TICK: u16 = 0x07;
const SYSREG: u16 = 0x08;
const PREPARE: u16 = 0x09;
const ACTIVATE: u16 = 0x0a;
const ACK: u16 = 0x0b;
const FINALIZE: u16 = 0x0c;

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
const MAX_SETS: usize = 34;

pub enum AfterDispatch {
    Continue,
    ParkSelf,
}

pub fn dispatch(f: &Frame, body: &[u8]) -> AfterDispatch {
    match f.op {
        PEEK => peek(f, body),
        POKE => poke(f, body),
        REGS => regs(f, body),
        RUN => run(f, body),
        PARK => return park(f, body),
        ROUTE => route_verb(f, body),
        TICK => tick(f, body),
        SYSREG => sysreg(f, body),
        PREPARE => prepare(f, body),
        ACTIVATE => activate(f, body),
        ACK => ack(f, body),
        FINALIZE => finalize(f, body),
        _ => port::nak(f.tag, NAK_UNKNOWN_VERB, f.op as u64),
    }
    AfterDispatch::Continue
}

// -- Stage-II transition -----------------------------------------------------

/// The refusal as the port spells it.  A refused *local* call has no reply to
/// carry this, so `trap.rs` reports the reason as the frozen caller's `tval`.
pub fn refusal(refusal: transition::Refusal) -> (u16, u64) {
    match refusal {
        transition::Refusal::Unauthorized(detail) => (NAK_UNAUTHORIZED, detail),
        transition::Refusal::BadState(detail) => (NAK_BAD_STATE, detail),
        transition::Refusal::BadArgs(detail) => (NAK_BAD_ARGS, detail),
        transition::Refusal::Stale(detail) => (NAK_STALE, detail),
        transition::Refusal::HashMismatch(detail) => (NAK_HASH_MISMATCH, detail),
        transition::Refusal::AccessFault(detail) => (NAK_ACCESS_FAULT, detail),
        transition::Refusal::Busy(detail) => (NAK_BUSY, detail),
    }
}

fn transition_nak(f: &Frame, why: transition::Refusal) {
    let (reason, detail) = refusal(why);
    port::nak(f.tag, reason, detail);
}

fn mutation_guard(f: &Frame) -> Option<transition::Mutation> {
    match transition::ordinary_mutation() {
        Ok(guard) => Some(guard),
        Err(refusal) => {
            transition_nak(f, refusal);
            None
        }
    }
}

fn prepare(f: &Frame, body: &[u8]) {
    // Empty: only the port may activate.  Eight bytes name the one hart that
    // may also `become` locally, and for how many microseconds.
    let constructor = match body.len() {
        0 => None,
        8 => Some((get32(body, 0) as usize, get32(body, 4))),
        n => return port::nak(f.tag, NAK_BAD_LENGTH, n as u64),
    };
    match transition::prepare(constructor) {
        Ok((generation, capability)) => {
            unsafe {
                port::with_tx(|tx| {
                    put64(tx, 0, generation);
                    put64(tx, 8, capability);
                });
            }
            port::reply(f.op, f.tag, 16);
        }
        Err(refusal) => transition_nak(f, refusal),
    }
}

fn activate(f: &Frame, body: &[u8]) {
    match transition::activate(body) {
        Ok(()) => port::reply(f.op, f.tag, 0),
        Err(refusal) => transition_nak(f, refusal),
    }
}

fn ack(f: &Frame, body: &[u8]) {
    if body.len() != 8 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    match transition::ack(get64(body, 0)) {
        Ok(()) => port::reply(f.op, f.tag, 0),
        Err(refusal) => transition_nak(f, refusal),
    }
}

fn finalize(f: &Frame, body: &[u8]) {
    if body.len() != 8 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    match transition::finalize(get64(body, 0)) {
        Ok(()) => port::reply(f.op, f.tag, 0),
        Err(refusal) => transition_nak(f, refusal),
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
    //
    // The copy goes through the fault-tolerant helper: the operator is allowed to
    // ask about an address that does not exist, and the answer to that question
    // must be a NAK rather than a frozen hart and a permanently held port lock.
    let w = crate::trap::access_width(addr, len);
    let got = unsafe {
        port::with_tx(|tx| crate::trap::__gate_copy(tx.as_mut_ptr() as u64, addr, len, w))
    };
    if got != len {
        return port::nak(f.tag, NAK_ACCESS_FAULT, addr + got as u64);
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
    if let Some(base) = crate::pmp::device(lo, hi) {
        // The same refusal as `sysreg(mtvec)`: one stored word in `mtimecmp` or
        // the UART is the end of the operator's way back.  Reads stay allowed.
        return port::nak(f.tag, NAK_SOVEREIGNTY, base);
    }
    let Some(_mutation) = mutation_guard(f) else {
        return;
    };
    // Staged through the tx buffer so the copy-out helper has a stable source: the
    // rx buffer it arrived in is the same one the decoder is still holding.
    let w = crate::trap::access_width(addr, len);
    let got = unsafe {
        port::with_tx(|tx| {
            tx[..len].copy_from_slice(data);
            crate::trap::__gate_copy(addr, tx.as_ptr() as u64, len, w)
        })
    };
    if got != len {
        return port::nak(f.tag, NAK_ACCESS_FAULT, addr + got as u64);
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
    let n = unsafe { port::write_snapshot(harts::ctl(hart), 0) };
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
    for (i, slot) in sets.iter_mut().enumerate().take(nsets) {
        let off = 8 + 16 * i;
        *slot = (get16(body, off), get64(body, off + 8));
    }
    let pc = sets[..nsets]
        .iter()
        .find(|&&(r, _)| r == 32)
        .map(|&(_, v)| v)
        .unwrap_or(0);
    let Some(mutation) = mutation_guard(f) else {
        return;
    };
    let staged = harts::stage_run(hart, pc, privl, &sets[..nsets]);
    drop(mutation);
    let outcome = staged.and_then(harts::commit_run);
    match outcome {
        Ok(()) => port::reply(f.op, f.tag, 0),
        Err(harts::Refusal::BadHart) => port::nak(f.tag, NAK_BAD_HART, hart as u64),
        Err(harts::Refusal::Running) => port::nak(f.tag, NAK_HART_RUNNING, hart as u64),
        Err(harts::Refusal::Busy) => port::nak(f.tag, NAK_BUSY, hart as u64),
        Err(harts::Refusal::Sovereignty) => port::nak(f.tag, NAK_SOVEREIGNTY, privl),
        Err(harts::Refusal::BadArgs) => port::nak(f.tag, NAK_BAD_ARGS, hart as u64),
    }
}

fn park(f: &Frame, body: &[u8]) -> AfterDispatch {
    if body.len() != 4 {
        port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
        return AfterDispatch::Continue;
    }
    let hart = get32(body, 0) as usize;
    let Some(mutation) = mutation_guard(f) else {
        return AfterDispatch::Continue;
    };
    match harts::park(hart) {
        Ok(harts::Parked::Done) => {
            let n = unsafe { port::write_snapshot(harts::ctl(hart), 0) };
            port::reply(f.op, f.tag, n);
            AfterDispatch::Continue
        }
        Ok(harts::Parked::SelfAfterReply) => {
            // Answer now, but let `port::service` end its decoder borrow and
            // release the wire before stopping this hart.
            let n = unsafe { port::write_snapshot(harts::ctl(hart), 0) };
            port::reply(f.op, f.tag, n);
            drop(mutation);
            AfterDispatch::ParkSelf
        }
        Err(harts::Refusal::BadHart) => {
            port::nak(f.tag, NAK_BAD_HART, hart as u64);
            AfterDispatch::Continue
        }
        Err(harts::Refusal::Busy) => {
            port::nak(f.tag, NAK_BUSY, hart as u64);
            AfterDispatch::Continue
        }
        Err(_) => {
            port::nak(f.tag, NAK_BAD_ARGS, hart as u64);
            AfterDispatch::Continue
        }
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
    let Some(_mutation) = mutation_guard(f) else {
        return;
    };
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
    let Some(_mutation) = mutation_guard(f) else {
        return;
    };
    let got = clint::clamp(want);
    harts::TICK_US.store(got, Ordering::Relaxed);
    clint::arm(csr::hartid(), got);
    unsafe {
        port::with_tx(|tx| put32(tx, 0, got));
    }
    // The reply carries what was *installed*, not what was asked for.  The
    // watchdog can be moved inside its window and can never be switched off, and
    // an operator who asked for zero is told what it actually got.
    port::reply(f.op, f.tag, 4);
    if want != got {
        let _ = NAK_OUT_OF_RANGE; // clamping is not a refusal; the reply is the answer
    }
}

fn sysreg(f: &Frame, body: &[u8]) {
    if body.len() != 16 {
        return port::nak(f.tag, NAK_BAD_LENGTH, body.len() as u64);
    }
    let hart = get32(body, 0) as usize;
    let num = get16(body, 4);
    let write = body[6] != 0;
    let value = get64(body, 8);
    let _mutation = if write {
        let Some(guard) = mutation_guard(f) else {
            return;
        };
        Some(guard)
    } else {
        None
    };
    match harts::sysreg(hart, num, write, value) {
        Ok(v) => {
            unsafe {
                port::with_tx(|tx| put64(tx, 0, v));
            }
            port::reply(f.op, f.tag, 8);
        }
        Err(harts::Refusal::BadHart) => port::nak(f.tag, NAK_BAD_HART, hart as u64),
        Err(harts::Refusal::Running) => port::nak(f.tag, NAK_HART_RUNNING, hart as u64),
        Err(harts::Refusal::Sovereignty) => port::nak(f.tag, NAK_SOVEREIGNTY, num as u64),
        Err(harts::Refusal::Busy) => port::nak(f.tag, NAK_BUSY, hart as u64),
        Err(_) => port::nak(f.tag, NAK_BAD_ARGS, num as u64),
    }
}
