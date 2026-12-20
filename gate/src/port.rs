//! RV64 port ownership, UART transport and event delivery.
//! The shared decoder owns one receive buffer. TX is locked across dispatch.

use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use crate::{harts::HartCtl, Shared};

pub use crate::shared::wire::*;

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

pub(crate) fn write_snapshot_into(tx: &mut [u8; MAX_BODY], c: &HartCtl, off: usize) -> usize {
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
// Both sampling and testing are inside the port lock. A tick on another
// hart cannot declare silence while a command is still being served.
static LAST_HEARD: AtomicU64 = AtomicU64::new(0);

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
    let period = crate::harts::TICK_US.load(Ordering::Relaxed);
    let silence = crate::clint::us_to_ticks(period) * crate::harts::UNREACHABLE_TICKS;
    if crate::clint::mtime().saturating_sub(LAST_HEARD.load(Ordering::Relaxed)) > silence {
        crate::harts::park_everything();
    }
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
/// Takes the lock with `try`, so a
/// hart arriving from a timer trap while another hart is mid-verb simply leaves.
pub fn service(budget: usize) {
    if !try_lock() {
        return;
    }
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
            LAST_HEARD.store(crate::clint::mtime(), Ordering::Relaxed);
            unlock();
            crate::harts::park_loop(crate::harts::ST_PARKED);
        }
    }
    if n != 0 {
        LAST_HEARD.store(crate::clint::mtime(), Ordering::Relaxed);
    }
    unlock();
}
