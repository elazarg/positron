//! Compile the gate's allocation-free mechanisms directly on the host.
#![no_std]
#[path = "../../gate/src/shared.rs"]
mod shared;
pub use shared::*;

impl Default for wire::Decoder {
    fn default() -> Self {
        Self::new()
    }
}
