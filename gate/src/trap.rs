//! The M-mode trap vector: save, classify, then either service or freeze.
//!
//! Classification is **not a decision** — it is a lookup. Four causes belong to
//! the gate because it kept them (the machine timer, its own IPI, the external
//! interrupts it did not delegate); everything else is somebody else's business
//! and becomes an event. There is no priority ordering here, no queue, no choice
//! among runnable things: anti-requirement §9.1 is satisfied by there being
//! nothing to choose between.
//!
//! The assembly stub is the only place in the gate that must be exactly right for
//! reasons the type system cannot check, so it is written out longhand rather
//! than generated: 31 stores in, 31 loads out, and `mscratch` holding this hart's
//! `HartCtl` for the whole of the gate's life.

use core::arch::global_asm;
use core::sync::atomic::Ordering;

use crate::harts::{self, HartCtl, CMD_NONE, CMD_PARK, OFF_FIXUP, OFF_PC, OFF_REGS, OFF_STACK};
use crate::{clint, csr, port, route, transition};

global_asm!(
    ".section .text",
    ".globl __trap_stub",
    ".balign 4",
    "__trap_stub:",
    // mscratch holds &HartCtl for this hart, always.  Swap it with t0 so we have
    // a scratch register and a pointer without touching the interrupted stack —
    // which may not be a stack at all.
    "    csrrw t0, mscratch, t0",
    "    sd x1,  {r}+8(t0)",
    "    sd x2,  {r}+16(t0)",
    "    sd x3,  {r}+24(t0)",
    "    sd x4,  {r}+32(t0)",
    "    sd x6,  {r}+48(t0)",
    "    sd x7,  {r}+56(t0)",
    "    sd x8,  {r}+64(t0)",
    "    sd x9,  {r}+72(t0)",
    "    sd x10, {r}+80(t0)",
    "    sd x11, {r}+88(t0)",
    "    sd x12, {r}+96(t0)",
    "    sd x13, {r}+104(t0)",
    "    sd x14, {r}+112(t0)",
    "    sd x15, {r}+120(t0)",
    "    sd x16, {r}+128(t0)",
    "    sd x17, {r}+136(t0)",
    "    sd x18, {r}+144(t0)",
    "    sd x19, {r}+152(t0)",
    "    sd x20, {r}+160(t0)",
    "    sd x21, {r}+168(t0)",
    "    sd x22, {r}+176(t0)",
    "    sd x23, {r}+184(t0)",
    "    sd x24, {r}+192(t0)",
    "    sd x25, {r}+200(t0)",
    "    sd x26, {r}+208(t0)",
    "    sd x27, {r}+216(t0)",
    "    sd x28, {r}+224(t0)",
    "    sd x29, {r}+232(t0)",
    "    sd x30, {r}+240(t0)",
    "    sd x31, {r}+248(t0)",
    // Recover the interrupted t0 from mscratch, store it, and put &HartCtl back
    // where it lives.  After this mscratch is an invariant again.
    "    csrr  t1, mscratch",
    "    sd    t1, {r}+40(t0)",
    "    csrw  mscratch, t0",
    // The interrupted pc.  Saved into the same field `run` sets, so a frozen
    // context and a fresh one are described identically.
    "    csrr  t1, mepc",
    "    sd    t1, {pc}(t0)",
    // Onto the gate's own stack for this hart — but only if we were not already
    // on it.  A hart interrupted *inside gate code* (the actuator loop taking its
    // own watchdog tick) must keep its current stack and nest, because resetting
    // sp to the top would overwrite the frames of the code we are going to return
    // into.  MPP tells us which case this is, and getting it wrong is silent stack
    // corruption in the trusted base.
    "    csrr  t1, mstatus",
    "    li    t2, 0x1800",
    "    and   t1, t1, t2",
    "    beq   t1, t2, 8f",
    "    ld    sp, {st}(t0)",
    "8:",
    "    mv    a0, t0",
    "    call  trap_rust",
    // Falling through means "resume the context you interrupted".
    ".globl __trap_return",
    "__trap_return:",
    "    csrr  t0, mscratch",
    "    ld    t1, {pc}(t0)",
    "    csrw  mepc, t1",
    "    ld x1,  {r}+8(t0)",
    "    ld x2,  {r}+16(t0)",
    "    ld x3,  {r}+24(t0)",
    "    ld x4,  {r}+32(t0)",
    "    ld x6,  {r}+48(t0)",
    "    ld x7,  {r}+56(t0)",
    "    ld x8,  {r}+64(t0)",
    "    ld x9,  {r}+72(t0)",
    "    ld x10, {r}+80(t0)",
    "    ld x11, {r}+88(t0)",
    "    ld x12, {r}+96(t0)",
    "    ld x13, {r}+104(t0)",
    "    ld x14, {r}+112(t0)",
    "    ld x15, {r}+120(t0)",
    "    ld x16, {r}+128(t0)",
    "    ld x17, {r}+136(t0)",
    "    ld x18, {r}+144(t0)",
    "    ld x19, {r}+152(t0)",
    "    ld x20, {r}+160(t0)",
    "    ld x21, {r}+168(t0)",
    "    ld x22, {r}+176(t0)",
    "    ld x23, {r}+184(t0)",
    "    ld x24, {r}+192(t0)",
    "    ld x25, {r}+200(t0)",
    "    ld x26, {r}+208(t0)",
    "    ld x27, {r}+216(t0)",
    "    ld x28, {r}+224(t0)",
    "    ld x29, {r}+232(t0)",
    "    ld x30, {r}+240(t0)",
    "    ld x31, {r}+248(t0)",
    // t0 last: it is the pointer everything above was reached through.
    "    ld x5,  {r}+40(t0)",
    "    mret",
    r = const OFF_REGS,
    pc = const OFF_PC,
    st = const OFF_STACK,
);

global_asm!(
    // Fault-tolerant access to an address the *operator* chose, at the access
    // width that address implies.
    //
    // Two problems solved by one loop.
    //
    // **Faults.** `peek` and `poke` dereference whatever the mind asked for, and
    // the mind is entitled to ask about an address that turns out not to exist —
    // probing the machine is step one of DESIGN.md §8. A fault taken inside the
    // port's critical section would freeze the servicing hart and leave the lock
    // held forever, so this loop publishes a fixup address in `HartCtl.fixup` for
    // its duration. `trap_rust` resumes at the fixup instead of freezing, and the
    // loop reports how far it got.
    //
    // **Width.** This was byte-at-a-time, on the reasoning that "some MMIO
    // registers fault on the wrong access width". True, and backwards for the
    // device that found it: QEMU's goldfish RTC accepts only 4-byte accesses, so
    // `poke` of its IRQ_ENABLED register faulted and the mind could not arm the
    // one interrupting device on the machine. A verb set that DESIGN.md §4 calls
    // the MMIO path has to be able to reach MMIO.
    //
    // So the caller passes the width implied by the address and the length, and
    // this is mechanism rather than policy: `poke(0x101010, 4 bytes)` is a word
    // access because that is what a 4-aligned 4-byte write *means*. A byte-wide
    // register is still reached a byte at a time, because a 1-byte request is
    // 1-aligned.
    //
    // One loop serves both directions: `peek` and `poke` differ only in which
    // pointer is the operator's, and the fixup does not care which side faulted.
    ".section .text",
    ".globl __gate_copy",
    ".balign 4",
    "__gate_copy:",                     // a0=dst a1=src a2=len a3=width -> a0=copied
    "    csrr  t5, mscratch",
    "    lla   t3, 9f",
    "    sd    t3, {fx}(t5)",
    "    mv    t0, a0",
    "    mv    t1, a1",
    "    li    t2, 0",
    "    li    t6, 8",
    "    beq   a3, t6, 4f",
    "    li    t6, 4",
    "    beq   a3, t6, 3f",
    "    li    t6, 2",
    "    beq   a3, t6, 2f",
    "1:  bgeu  t2, a2, 8f",
    "    lbu   t4, 0(t1)",
    "    sb    t4, 0(t0)",
    "    addi  t0, t0, 1",
    "    addi  t1, t1, 1",
    "    addi  t2, t2, 1",
    "    j     1b",
    "2:  bgeu  t2, a2, 8f",
    "    lhu   t4, 0(t1)",
    "    sh    t4, 0(t0)",
    "    addi  t0, t0, 2",
    "    addi  t1, t1, 2",
    "    addi  t2, t2, 2",
    "    j     2b",
    "3:  bgeu  t2, a2, 8f",
    "    lwu   t4, 0(t1)",
    "    sw    t4, 0(t0)",
    "    addi  t0, t0, 4",
    "    addi  t1, t1, 4",
    "    addi  t2, t2, 4",
    "    j     3b",
    "4:  bgeu  t2, a2, 8f",
    "    ld    t4, 0(t1)",
    "    sd    t4, 0(t0)",
    "    addi  t0, t0, 8",
    "    addi  t1, t1, 8",
    "    addi  t2, t2, 8",
    "    j     4b",
    "8:  sd    zero, {fx}(t5)",
    "    mv    a0, t2",
    "    ret",
    // The fault path. Every register is as it was at the faulting instruction —
    // the trap stub saved them and `__trap_return` restored them — so `t2` holds
    // exactly the count reached before the address stopped existing.
    "9:  csrr  t5, mscratch",
    "    sd    zero, {fx}(t5)",
    "    mv    a0, t2",
    "    ret",
    fx = const OFF_FIXUP,
);

extern "C" {
    fn __trap_stub();
    /// Copy `len` bytes between a gate buffer and an operator-supplied address,
    /// `width` bytes at a time.  Returns how many were copied before any fault.
    pub fn __gate_copy(dst: u64, src: u64, len: usize, width: usize) -> usize;
    /// Enter the context described by this hart's `HartCtl`.  Never returns.
    pub fn __trap_return() -> !;
}

pub fn stub_addr() -> u64 {
    __trap_stub as *const () as u64
}

/// Restore and `mret`.  Wraps the assembly so `harts::resume` reads as prose.
pub unsafe fn restore_and_mret() -> ! {
    __trap_return()
}

/// The access width an address and a length imply.
///
/// Not a policy about devices — the gate knows nothing about devices. It is what
/// the request already says: a 4-aligned request for 4 bytes is a word access,
/// because that is the only thing a 4-aligned 4-byte access can be. A device with
/// byte registers is read one byte at a time because the mind asks for one byte.
pub fn access_width(addr: u64, len: usize) -> usize {
    let bits = addr | len as u64;
    if bits % 8 == 0 {
        8
    } else if bits % 4 == 0 {
        4
    } else if bits % 2 == 0 {
        2
    } else {
        1
    }
}

const IRQ_M_SOFT: u64 = 3;
const IRQ_M_TIMER: u64 = 7;
const IRQ_M_EXT: u64 = 11;
const EXC_ECALL_U: u64 = 8;
const EXC_ECALL_S: u64 = 9;

/// Called with this hart's `HartCtl` already fully saved.
///
/// Returns to resume the interrupted context; does not return when the context is
/// frozen or parked instead.
#[no_mangle]
extern "C" fn trap_rust(ctl: *mut HartCtl) {
    let c = unsafe { &mut *ctl };
    let hart = csr::hartid();
    let cause = csr::mcause();
    let tval = csr::mtval();
    let epc = c.pc;
    let mstatus = csr::mstatus();

    if cause >> 63 == 0 {
        // Was the gate itself touching an address the operator supplied?  Then this
        // is not a fault in a workload, it is an answer to a question: the address
        // does not exist.  Resume at the fixup so the verb can say so.
        let fixup = c.fixup;
        if fixup != 0 {
            c.fixup = 0;
            c.pc = fixup;
            return;
        }
    }

    // The snapshot belongs to the hart that trapped, so capture its CSR bank
    // here, while executing on that hart.  Serialising it later from the port
    // hart used to splice two harts into one plausible-looking snapshot.
    let from_priv = (mstatus & csr::MSTATUS_MPP_MASK) >> csr::MSTATUS_MPP_SHIFT;
    if from_priv != 3 {
        c.privl = from_priv;
        c.cause = cause;
        c.tval = tval;
        c.epc = epc;
        c.snap_mstatus = mstatus;
        c.snap_mie = csr::read(0x304).unwrap_or(0);
        c.snap_mip = csr::read(0x344).unwrap_or(0);
        c.snap_satp = csr::read(0x180).unwrap_or(0);
    }

    if cause == EXC_ECALL_S && from_priv == 1 && c.regs[17] == transition::LOCAL_BECOME_MAGIC {
        match transition::activate_local(c.regs[10], c.regs[11], c.regs[12] as usize, c.regs[13]) {
            Ok(()) => harts::park_loop(harts::ST_PARKED),
            Err(_) => harts::freeze(hart, cause, tval, epc),
        }
    }

    let local_ack = (cause == EXC_ECALL_U && from_priv == 0
        || cause == EXC_ECALL_S && from_priv == 1)
        && c.regs[17] == transition::LOCAL_ACK_MAGIC;
    if local_ack {
        match transition::ack_local(c.regs[10]) {
            Ok(()) => {
                c.regs[10] = 0;
                c.pc = c.pc.wrapping_add(4);
                c.epc = c.epc.wrapping_add(4);
                return;
            }
            Err(_) => harts::freeze(hart, cause, tval, epc),
        }
    }

    if cause >> 63 == 0 {
        // An exception with no installed route.  Freeze the context exactly as it
        // is and let the mind hold the conversation (DESIGN.md §7).  Nothing is
        // killed, nothing is "handled", and nothing is resumed on a guess.
        harts::freeze(hart, cause, tval, epc);
    }

    match cause & !(1u64 << 63) {
        IRQ_M_TIMER => {
            let period = harts::TICK_US.load(Ordering::Relaxed);
            clint::arm(hart, period);
            // Delegation and `stvec` are per-hart, so a hart that was already
            // running when the operator bound a route catches up here.
            route::sync();
            watchdog(hart);
        }
        IRQ_M_SOFT => {
            clint::clear_ipi(hart);
        }
        IRQ_M_EXT => {
            route::service_external(hart);
        }
        other => {
            // An interrupt the gate neither kept nor delegated.  It has no
            // installed answer, so it becomes an event and the context freezes —
            // the same rule as an exception, for the same reason.
            harts::freeze(hart, (1u64 << 63) | other, tval, epc);
        }
    }

    // A `sysreg` mailbox is serviced on this hart so per-hart CSRs are not read
    // from whichever hart happened to receive the UART frame.
    harts::service_sysreg(c);

    // Whatever brought us here, honour a pending park request before returning.
    // This is the second half of the sovereignty guarantee: the IPI is the fast
    // path, and the timer trap is the path that cannot be masked by anything
    // S-mode can do.
    //
    // Only CMD_PARK is consumed.  A blanket `swap(CMD_NONE)` would silently eat a
    // pending CMD_RUN that the actuator loop had not reached yet, and the operator
    // would see a `run` succeed and nothing happen.
    if c.cmd
        .compare_exchange(CMD_PARK, CMD_NONE, Ordering::AcqRel, Ordering::Acquire)
        .is_ok()
    {
        harts::park_loop(harts::ST_PARKED);
    }
}

/// The watchdog tick.  "Runs the actuator loop regardless of what is executing."
pub(crate) fn watchdog(hart: usize) {
    let n = harts::TICKS.fetch_add(1, Ordering::Relaxed) + 1;
    let now = clint::mtime();
    let epoch = harts::watchdog_epoch();

    // Service the port from whichever hart got here, under a lock.  This is why
    // the gate needs no hart of its own: the operator is reachable while any
    // hart is executing anything at all.
    if port::service(4) {
        harts::LAST_HEARD.store(now, Ordering::Relaxed);
    }
    harts::drain_reports();

    // The heartbeat, and the backstop.  Emitted by whichever hart got here first
    // in this period — *not* by hart 0, which the operator may have been given.
    // One event per period on a machine of any size: the epoch is derived from
    // `mtime`, so four harts ticking do not produce four heartbeats.
    if harts::TICK_EPOCH.swap(epoch, Ordering::AcqRel) != epoch {
        port::send_tick(n);
        let last = harts::LAST_HEARD.load(Ordering::Relaxed);
        let period = harts::TICK_US.load(Ordering::Relaxed);
        let silence = clint::us_to_ticks(period).saturating_mul(harts::UNREACHABLE_TICKS);
        if now.wrapping_sub(last) > silence {
            harts::park_everything();
        }
    }
    let _ = hart;
}
