//! The gate — a machine handed to an intelligence at debugger level.
//!
//! DESIGN.md §3: "an event loop: execute verbs arriving on the port, forward
//! events to the port. It never chooses among alternatives; it has no policies to
//! consult."
//!
//! Read `actuator()` at the bottom of this file first. It is nine lines, and if
//! this project is right, it is the whole of the operating system that has to be
//! on the machine.
//!
//! ## Boot, and the one handshake
//!
//! Every hart arrives at `_start` simultaneously — QEMU's reset vector sends all
//! of them to the kernel entry. The boot hart has to zero `.bss` before anything
//! reads it, and the secondaries have to wait for that, so there is exactly one
//! synchronisation point in the gate's whole lifetime: `BSS_READY`, a single word
//! that lives in `.data.boot` (loaded, not zeroed) because a flag in `.bss` would
//! be cleared out from under the harts waiting on it.
//!
//! Hart counting is mechanism, not discovery: each hart marks itself present and
//! the boot hart reports whoever answered inside a bounded window. A hart that
//! never answers does not exist as far as this machine is concerned.

#![no_std]
#![no_main]

mod clint;
mod csr;
mod harts;
mod platform;
mod pmp;
mod port;
mod route;
mod sha256;
mod shared;
mod transition;
mod trap;
mod uart;
mod verbs;

use core::arch::{asm, global_asm};
use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};

/// Interior storage for the few gate objects protected by an explicit lock.
///
/// This type intentionally exposes only a raw pointer.  A safe accessor handing
/// back `&'static mut T` would let two harts hold aliased mutable references even
/// when the publication protocol makes their actual loads and stores
/// non-overlapping, and that is undefined behaviour in Rust before hardware
/// ordering is even considered.
///
/// Each owner now has to establish its lock invariant at the unsafe dereference:
/// the port uses `port::LOCK`, and transition state uses `transition::Guard`.
pub struct Shared<T>(core::cell::UnsafeCell<T>);
unsafe impl<T: Send> Sync for Shared<T> {}
impl<T> Shared<T> {
    pub const fn new(v: T) -> Self {
        Shared(core::cell::UnsafeCell::new(v))
    }

    pub const fn as_ptr(&self) -> *mut T {
        self.0.get()
    }
}

/// log2 of the per-hart stack size.  Must match `STACK_SIZE` in link.ld, which is
/// what actually reserves the space; this side only divides it up.
const STACK_SHIFT: u32 = 12;

/// Set by the boot hart once `.bss` is zeroed.  In `.data.boot` so it is part of
/// the loaded image: see the module docstring and link.ld.
#[used]
#[link_section = ".data.boot"]
static BSS_READY: AtomicU32 = AtomicU32::new(0);

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    // a1 holds the device tree pointer QEMU's reset ROM put there, and this is
    // the only moment it is guaranteed intact.  Stored to `.data.boot`, not
    // `.bss`: the boot hart is about to zero `.bss`.
    "    la    t0, {dtb}",
    "    sd    a1, 0(t0)",
    // No interrupts until this hart has a trap vector.  A trap taken before
    // `mtvec` is set goes to address 0 and the machine is gone before it started.
    "    csrw  mie, zero",
    "    csrci mstatus, 8",
    "    csrr  a0, mhartid",
    "    li    t0, {maxharts}",
    "    bgeu  a0, t0, 9f",
    // Stack first: hart n gets [__stack_top - (n+1)*4096, __stack_top - n*4096),
    // so its initial `sp` is the *top* of its own slot, not the bottom.  Shifting
    // by n+1 here would hand every hart the slot below its own and leave the last
    // hart starting at __stack_bottom, where its first prologue writes into the
    // tail of `.bss`.  The same number is `HartCtl.stack`, which the trap stub
    // reloads into `sp` on every trap from S/U mode — one off-by-one, corruption
    // in two places.
    "    la    sp, __stack_top",
    "    slli  t1, a0, {stackshift}",
    "    sub   sp, sp, t1",
    "    li    t0, {boothart}",
    "    bne   a0, t0, 2f",
    // Boot hart: zero .bss, then release the others.
    "    la    t0, __bss_start",
    "    la    t1, __bss_end",
    "1:  bgeu  t0, t1, 3f",
    "    sd    zero, 0(t0)",
    "    addi  t0, t0, 8",
    "    j     1b",
    "3:  fence w, w",
    "    la    t0, {ready}",
    "    li    t1, 1",
    "    sw    t1, 0(t0)",
    "    mv    a1, sp",
    "    j     boot_main",
    // Secondary: wait for .bss, then claim yourself and park.
    "2:  la    t0, {ready}",
    "4:  lw    t1, 0(t0)",
    "    beqz  t1, 4b",
    "    fence r, r",
    "    mv    a1, sp",
    "    j     secondary_main",
    // More harts than the table has room for.  It cannot be given a mailbox, so
    // it is never present, never counted, and never told to do anything.
    "9:  wfi",
    "    j     9b",
    maxharts = const platform::MAX_HARTS,
    boothart = const platform::BOOT_HART,
    stackshift = const STACK_SHIFT,
    ready = sym BSS_READY,
    dtb = sym DTB_PTR,
);

/// The device tree blob pointer, captured from `a1` at `_start`.  QEMU's reset
/// ROM is the only thing that will ever tell this machine where the blob is, and
/// it says so exactly once.  In `.data.boot` for the same reason `BSS_READY` is:
/// the boot hart zeroes `.bss` after this has been written.
#[used]
#[link_section = ".data.boot"]
static DTB_PTR: AtomicU64 = AtomicU64::new(0);

fn dtb_ptr() -> u64 {
    DTB_PTR.load(Ordering::Relaxed)
}

#[no_mangle]
extern "C" fn secondary_main(_hart: usize, stack_top: u64) -> ! {
    if !harts::init_self(stack_top) {
        fail_stop();
    }
    harts::park_loop(harts::ST_PARKED)
}

#[no_mangle]
extern "C" fn boot_main(_hart: usize, stack_top: u64) -> ! {
    if !harts::init_self(stack_top) {
        fail_stop();
    }
    uart::init();

    // Give the secondaries a bounded window to mark themselves present.  This is
    // the whole of hart "discovery": no probing, no topology, no opinions.
    let deadline = clint::mtime().wrapping_add(clint::us_to_ticks(20_000));
    while clint::mtime() < deadline && harts::count() < platform::MAX_HARTS {
        core::hint::spin_loop();
    }

    // The device tree pointer QEMU left in a1 at reset.  It is *saved*, not read:
    // the gate does not know what a device tree is (§9.4), and `dtb_len` goes out
    // as zero so the mind reads the FDT header itself.
    while !port::send_hello(harts::count(), csr::hartid(), dtb_ptr()) {}

    // Serve the port if this hart won the election; otherwise park like any other.
    // The boot hart is not privileged here — it is simply the one that had the
    // device tree pointer to pass on.
    let won = harts::try_become_actuator();
    harts::BOOT_DONE.store(1, Ordering::Release);
    if won {
        actuator_loop()
    }
    harts::park_loop(harts::ST_PARKED)
}

/// A hart whose gate protection did not read back exactly must never advertise
/// itself or enter lower privilege.  There may not be a working UART yet, so the
/// only honest boot failure is a local, non-present stop.
fn fail_stop() -> ! {
    csr::set_mie(0);
    csr::set_mstatus(csr::mstatus() & !csr::MSTATUS_MIE);
    loop {
        csr::wfi();
    }
}

/// The actuator loop.
///
/// Nothing here chooses among runnable things (§9.1): it drains what has arrived,
/// in arrival order, tells the mind about any hart that froze, and sleeps. It has
/// no queue to prioritise and no notion of importance.
///
/// It polls rather than sleeping on a UART interrupt, deliberately. The gate never
/// enables the 16550's interrupt for itself, which is what keeps UART0's PLIC
/// source available for the operator to `route` to a reflex. The cost is that an
/// idle machine burns a hart spinning; the alternative is that the operator waits
/// up to a watchdog period for every verb, and an operator kept waiting by its own
/// machine is a worse failure than a warm CPU.
pub(crate) fn actuator_loop() -> ! {
    let hart = csr::hartid();
    let c = harts::ctl(hart);
    // We are already inside the gate, polling the only things an interrupt would
    // bring us back to poll. Do not take nested M-mode interrupts here. The trap
    // stub's HartCtl is the parked workload context; using it as a nested gate
    // frame would overwrite the very snapshot `park` promised to preserve. A
    // running workload still gets the hardware watchdog interrupt in `resume`;
    // the actuator instead advances the same watchdog epochs directly from
    // `mtime`, while keeping its parked context untouched.
    clint::disarm(hart);
    csr::set_mie(0);
    csr::set_mstatus(csr::mstatus() & !csr::MSTATUS_MIE);
    let mut seen_epoch = u64::MAX;
    loop {
        let epoch = harts::watchdog_epoch();
        if epoch != seen_epoch {
            seen_epoch = epoch;
            trap::watchdog(hart);
            // A parked actuator cannot take a nested M external interrupt
            // without overwriting the parked cargo frame in HartCtl.  Drain
            // gate-owned PLIC sources here instead; running harts still take
            // the ordinary hardware interrupt path.
            route::service_external(hart);
        }
        // Probe without the lock.  Spinning *inside* the lock would starve the
        // heartbeat and the frozen-hart reports, which both need a turn on the
        // wire.
        if uart::has_byte() && port::service(usize::MAX) {
            harts::LAST_HEARD.store(clint::mtime(), Ordering::Relaxed);
        }
        harts::drain_reports();
        transition::poll_timeout();
        // Another hart servicing the port from its timer trap may address a
        // `sysreg` to this one.  Nothing else on this hart reads the mailbox.
        harts::service_sysreg(c);
        // A `run` naming this hart cannot resume from inside the verb — the reply
        // had not been sent yet — so it was left in the mailbox for here.
        if c.cmd.load(Ordering::Acquire) == harts::CMD_RUN {
            c.cmd.store(harts::CMD_NONE, Ordering::Release);
            harts::resume_self();
        }
    }
}

/// A panic is a bug in the trusted base.  Say so on the port if the port still
/// works, then park: a gate that silently spins has taken the machine with it.
#[panic_handler]
fn on_panic(_info: &core::panic::PanicInfo) -> ! {
    port::send_gate_panic();
    loop {
        unsafe { asm!("wfi") }
    }
}
