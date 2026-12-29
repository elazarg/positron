//! Rehearse a proposed reflex on a partial, fallible machine.
#![no_std]
#![forbid(unsafe_code)]

pub mod learn;
pub mod pad;
mod rv64;
pub mod sim;

#[cfg(test)]
mod tests;
