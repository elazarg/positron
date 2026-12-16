//! The record service: bounded immutable records on a disk it owns.
//!
//! Everything is in `service/`, which `workloads/record-store-earlyack`
//! compiles a second time with one constant changed.

#![no_main]
#![no_std]

/// Release the receipt only after the commit marker has been flushed.
pub const ACK_BEFORE_SECOND_FLUSH: bool = false;

mod service;
