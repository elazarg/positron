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
use crate::port::{get16, get32, get64, put32, put64, Frame};
use crate::{clint, csr, harts, port, route, transition};

pub use crate::shared::*;
pub enum AfterDispatch {
    Continue,
    ParkSelf,
}

pub fn dispatch(f: &Frame, body: &[u8]) -> AfterDispatch {
    match f.op {
        ROUTE => route_verb(f, body),
        TICK => tick(f, body),
        SYSREG => sysreg(f, body),
        PREPARE => prepare(f, body),
        ACTIVATE => activate(f, body),
        ACK => ack(f, body),
        FINALIZE => finalize(f, body),
        _ => {
            // The RX lease and TX scratch are disjoint. No port operation
            // runs inside the shared dispatcher, including on refusal.
            let response =
                unsafe { port::with_tx(|tx| crate::shared::dispatch(&mut Board, f, body, tx)) };
            match response {
                Ok(r) => {
                    port::reply(f.op, f.tag, r.len);
                    if r.park_self {
                        return AfterDispatch::ParkSelf;
                    }
                }
                Err((reason, detail)) => port::nak(f.tag, reason, detail),
            }
        }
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

struct Board;
impl Machine for Board {
    fn gate_range(&self) -> (u64, u64) {
        gate_range()
    }
    fn read(&mut self, addr: u64, dst: &mut [u8]) -> Result<(), Refusal> {
        let w = crate::trap::access_width(addr, dst.len());
        let got = unsafe { crate::trap::__gate_copy(dst.as_mut_ptr() as u64, addr, dst.len(), w) };
        if got != dst.len() {
            return Err((NAK_ACCESS_FAULT, addr.wrapping_add(got as u64)));
        }
        Ok(())
    }
    fn write(&mut self, addr: u64, data: &[u8], scratch: &mut [u8]) -> Result<(), Refusal> {
        if let Some(base) = crate::pmp::device(addr, addr.saturating_add(data.len() as u64)) {
            let _mutation = transition::ordinary_mutation().map_err(refusal)?;
            if crate::platform::narrow_supervisor(addr, data) {
                return Ok(());
            }
            return Err((NAK_SOVEREIGNTY, base));
        }
        let _mutation = transition::ordinary_mutation().map_err(refusal)?;
        let w = crate::trap::access_width(addr, data.len());
        scratch[..data.len()].copy_from_slice(data);
        let got = unsafe { crate::trap::__gate_copy(addr, scratch.as_ptr() as u64, data.len(), w) };
        if got != data.len() {
            return Err((NAK_ACCESS_FAULT, addr.wrapping_add(got as u64)));
        }
        Ok(())
    }
    fn run(&mut self, hart: usize, privl: u64, sets: &[(u16, u64)]) -> Result<(), Refusal> {
        let pc = sets
            .iter()
            .find(|&&(r, _)| r == 32)
            .map(|&(_, v)| v)
            .unwrap_or(0);
        let mutation = transition::ordinary_mutation().map_err(refusal)?;
        let staged = harts::stage_run(hart, pc, privl, sets);
        drop(mutation);
        staged.and_then(harts::commit_run).map_err(|why| match why {
            harts::Refusal::BadHart => (NAK_BAD_HART, hart as u64),
            harts::Refusal::Running => (NAK_HART_RUNNING, hart as u64),
            harts::Refusal::Busy => (NAK_BUSY, hart as u64),
            harts::Refusal::Sovereignty => (NAK_SOVEREIGNTY, privl),
            harts::Refusal::BadArgs => (NAK_BAD_ARGS, hart as u64),
        })
    }
    fn snapshot(
        &mut self,
        hart: usize,
        park: bool,
        tx: &mut [u8; port::MAX_BODY],
    ) -> Result<bool, Refusal> {
        let _mutation = if park {
            Some(transition::ordinary_mutation().map_err(refusal)?)
        } else {
            None
        };
        let mut park_self = false;
        if park {
            match harts::park(hart) {
                Ok(harts::Parked::Done) => {}
                Ok(harts::Parked::SelfAfterReply) => park_self = true,
                Err(harts::Refusal::BadHart) => return Err((NAK_BAD_HART, hart as u64)),
                Err(harts::Refusal::Busy) => return Err((NAK_BUSY, hart as u64)),
                Err(_) => return Err((NAK_BAD_ARGS, hart as u64)),
            }
        } else if !harts::present(hart) {
            return Err((NAK_BAD_HART, hart as u64));
        } else if harts::ctl(hart).state.load(Ordering::Acquire) == harts::ST_RUNNING {
            return Err((NAK_HART_RUNNING, hart as u64));
        }
        port::write_snapshot_into(tx, harts::ctl(hart), 0);
        Ok(park_self)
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
    let lease = if write {
        transition::ordinary_mutation()
    } else {
        transition::inspection()
    };
    let mut lease = match lease {
        Ok(guard) => guard,
        Err(why) => return transition_nak(f, why),
    };
    let outcome = if let Some(status) = lease.status(num) {
        if !harts::present(hart) {
            Err(harts::Refusal::BadHart)
        } else if write {
            Err(harts::Refusal::Sovereignty)
        } else {
            Ok(status)
        }
    } else {
        harts::sysreg(hart, num, write, value)
    };
    match outcome {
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
