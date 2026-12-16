//! The record service with one deliberate defect, for the cut tests to catch.
//!
//! It is `workloads/record-store` compiled with the receipt released as soon
//! as the commit marker has been written, before the flush that makes the
//! marker durable. Never install it to hold records.

#![no_main]
#![no_std]

/// The defect: the receipt leaves before the second flush.
pub const ACK_BEFORE_SECOND_FLUSH: bool = true;

#[path = "../../record-store/src/service/mod.rs"]
mod service;
