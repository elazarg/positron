# Positron on Windows and Linux

From the repository root, run `cargo xtask run`. Rustup reads the pinned
[toolchain](../rust-toolchain.toml). You need a working native Rust linker.
The [Cargo alias](../.cargo/config.toml) builds [xtask](xtask/src/main.rs)
from this workspace. The Windows build uses the windows-sys bindings to User32 and GDI.

The console first verifies the connection and runs two programs with a
loop recovery between them. At the prompt, try these commands in order.

```text
sum 42
peek 80201000 8
run 02a00513 00100073
regs
park-loop
quit
```

The sum is 903. Memory holds `87 03 00 00 00 00 00 00` in little-endian
order. The two hexadecimal instruction words put 42 into x10 and break.
Check x10 and the stopped PC at 0x80200004. Use `park` to stop a running
program, `poke 80201000 ab cd` to write two bytes, and `help` for syntax.

| Command | Result |
| --- | --- |
| `cargo xtask build` | Produce `build/Positron.exe` on Windows or `build/positron` on Linux |
| `cargo xtask run` | Build and open the local console |
| `cargo xtask display` | Open a fullscreen Windows surface on the Philips or primary display |
| `cargo xtask display-test` | Present two verified frames on Windows and close automatically |
| `cargo xtask display-efi` | Build the [x86 display experiment](../gate/x86/README.md#display-build) |
| `cargo xtask test` | Run Rust tests and exercise the local release executable |
| `cargo xtask rv64` | Build the freestanding gate and exercise it in QEMU |
| `cargo xtask rv64-shell` | Open the same console on the QEMU gate |
| `cargo xtask check` | Run both `test` and `rv64` |
| `cargo xtask linux` | Cross-build a static x86-64 `build/positron-linux` |

For QEMU tasks, put `qemu-system-riscv64` on PATH or set `QEMU_RISCV64`
to its executable path. For the static Linux build, install
`rustup target add x86_64-unknown-linux-musl`. When cross-compiling,
set `CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER` to the toolchain's
`rust-lld` executable if the default linker cannot target Linux.

## Windows display

Run `.\build\Positron.exe display` directly or use the task above.
The [Windows backend](src/windows.rs) looks up PHLC0D2 on the current
desktop. It opens a borderless window without changing the monitor mode.
Space increments the input and runs the summation program again. Each
result has passed the operator's register, trap and memory checks. Esc
closes the window. A display configuration change also closes it.
The [renderer](../gate/x86/panel.rs) writes the same pixel formats on
Windows and UEFI. The Windows program uses the installed graphics driver.

## Where execution happens

* [main.rs](src/main.rs) runs the [operator](src/operator.rs) and starts
  the same executable with `gate` as a child. The child exchanges binary
  PXPT v2 frames on stdin and stdout. A separate client can launch it
  directly. Use `shell` for scripted console input or `verify` for a
  noninteractive check. The RV64 modes connect to QEMU's serial port
  over loopback. The operator owns its child immediately after spawning
  it, including while setting up a socket or waiting for HELLO. If setup
  fails it stops and reaps the child. On Linux,
  `cargo test --manifest-path hosted/Cargo.toml failed_setup` checks
  cleanup after a simulated error with a disposable child process.
* Both builds compile [the wire codec](../gate/src/wire.rs) and
  [the command dispatcher](../gate/src/shared.rs) from the same Rust
  source. PEEK, POKE, RUN, PARK and REGS use a platform implementation
  of the Machine trait.
* [The hosted platform](src/platform.rs) provides one user context and
  4 MiB of guest memory. The first 4 KiB at 0x80000000 describe the gate
  and are read-only. Guest RAM extends from 0x80001000 through 0x803fffff.
  The platform checks for commands after at most 256 instructions. It
  shares the [RV64I decoder](../workloads/reflex-lab/src/rv64.rs) with
  the [resident simulator](../workloads/reflex-lab/README.md). Each
  supplies its own memory accesses. Neither exposes host pointers or
  devices to the interpreted program.
* [The board implementation](../gate/src/verbs.rs) uses hardware traps,
  per-hart control and physical memory protection. Privileged operations
  and Stage II remain specific to the freestanding gate. Use
  `rv64-shell GATE_ELF` with the executable to operate a prebuilt gate.
  The Python editor can optionally start this operator as a service.

## Text statistics

The [workspace](../worlds/native/README.md#count-text) can use this
operator through the [text-stats/1 contract](../worlds/native/README.md#implement-a-provider).
Launch `build/positron stats` for a hosted child or
`build/positron rv64-stats build/cargo/riscv64imac-unknown-none-elf/release/gate`
for QEMU. Substitute `build/Positron.exe` on Windows. These modes expect
binary requests. Use the editor or its terminal for interactive input.

The [service](src/operator/stats.rs) installs one RV64I program per
session. It checks the UTF-8 input and writes up to 65,536 bytes into
guest memory in chunks of up to 4,080 bytes. It reads each chunk back
before running. The program counts non-continuation bytes and line
feeds, including a final unterminated line. It places the line count
in the upper half of a 64-bit result and the character count in the
lower half. The operator checks the breakpoint address, compares x10
in the trap, register and parked snapshots with guest RAM, then compares
both counts with Rust's string operations. The child lives until the
session closes. These modes use existing PXPT commands throughout.

See the [verification record](../bench/results/HOSTED-GATE.md).
