# Reflex scaffolding

Generic build plumbing for a `no_std` RISC-V reflex — the Cargo/linker mechanics
that are the same for every reflex regardless of what it does. Nothing here says
anything about any particular device or vector.

To use: copy this whole directory to `recipes/<your-reflex-name>/`, rename the
package in `Cargo.toml`, and write `src/main.rs`. Then:

```
python3 tools/build.py <your-reflex-name>
```

produces `build/recipes/<your-reflex-name>.elf` and a sidecar JSON with the load
address, entry point, and every symbol — which is how you find the address of
anything you declared `#[no_mangle]` without hardcoding it.

A minimal `src/main.rs` that does nothing but sit in a loop:

```rust
#![no_std]
#![no_main]
use core::arch::global_asm;
global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    "1: wfi",
    "    j 1b",
);
#[panic_handler]
fn on_panic(_: &core::panic::PanicInfo) -> ! { loop {} }
```
