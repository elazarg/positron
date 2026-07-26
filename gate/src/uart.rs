//! The port's transport: a polled 16550.  Nothing else lives here.
//!
//! Registers are 8-bit with stride 1 on QEMU `virt`.  The gate uses five of
//! them and never takes a UART interrupt — `IER = 0` on purpose.  That is what
//! keeps UART0's PLIC source (10) *available to `route`*: an operator that wants
//! a UART reflex must be able to bind interrupt 10 to its own code, and it
//! cannot if the gate has already claimed the line for itself (DESIGN.md §4:
//! "the gate ... sees only what defaults to it").
//!
//! The cost of polling is that an idle gate learns about an arriving frame at
//! the next watchdog tick.  See `main::actuator_loop` for the short spin that
//! keeps a *burst* of frames flowing at wire speed once one byte has arrived.

use crate::platform::UART0;
use core::ptr::{read_volatile, write_volatile};

const THR: usize = 0; // write: transmit holding.  read: receive buffer (RBR)
const IER: usize = 1;
const FCR: usize = 2;
const LCR: usize = 3;
const LSR: usize = 5;

const LSR_DR: u8 = 0x01; // receive data ready
const LSR_THRE: u8 = 0x20; // transmit holding register empty

fn reg(off: usize) -> *mut u8 {
    (UART0 + off) as *mut u8
}

pub fn init() {
    unsafe {
        write_volatile(reg(IER), 0x00); // polled: the gate takes no UART IRQ
        write_volatile(reg(LCR), 0x03); // 8N1
        write_volatile(reg(FCR), 0x07); // enable FIFOs, clear both
    }
}

pub fn putb(b: u8) {
    unsafe {
        while read_volatile(reg(LSR)) & LSR_THRE == 0 {}
        write_volatile(reg(THR), b);
    }
}

pub fn put(bytes: &[u8]) {
    for &b in bytes {
        putb(b);
    }
}

/// One byte, or `None` if the receive FIFO is empty.  Never blocks: the actuator
/// loop must stay able to reach `wfi` even on a silent wire.
pub fn getb() -> Option<u8> {
    unsafe {
        if read_volatile(reg(LSR)) & LSR_DR == 0 {
            None
        } else {
            Some(read_volatile(reg(THR)))
        }
    }
}

/// Is there a byte waiting?  Read-only, no side effects, and safe to call without
/// holding the port lock — which is what lets the actuator loop spin here instead
/// of inside the lock, leaving the heartbeat able to get a turn.
pub fn has_byte() -> bool {
    unsafe { read_volatile(reg(LSR)) & LSR_DR != 0 }
}
