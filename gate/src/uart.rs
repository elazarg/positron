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

pub fn init() {
    crate::platform::uart_init()
}

/// False if the wire stalled; the bytes after the stall are not sent.
pub fn put(bytes: &[u8]) -> bool {
    bytes.iter().all(|&b| crate::platform::uart_putb(b))
}

/// One byte, or `None` if the receive FIFO is empty.  Never blocks: the actuator
/// loop must stay able to reach `wfi` even on a silent wire.
pub fn getb() -> Option<u8> {
    crate::platform::uart_getb()
}

/// Is there a byte waiting?  Read-only, no side effects, and safe to call without
/// holding the port lock — which is what lets the actuator loop spin here instead
/// of inside the lock, leaving the heartbeat able to get a turn.
pub fn has_byte() -> bool {
    crate::platform::uart_has_byte()
}
