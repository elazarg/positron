# Hosted gate verification

Run `cargo xtask check` from the repository root with QEMU installed.
To check a Linux cross-build, run `cargo xtask linux` and execute
`./build/positron-linux verify` on Linux. Use
`./build/positron-linux rv64 build/gate/gate.elf` after building the
reference ELF with `python -m tools.build gate`.

| Operator | Gate | Observed |
| --- | --- | --- |
| Windows x86-64 | Hosted child | 1 hart, gate 1, passed |
| Windows x86-64 | QEMU virt | 2 harts, gate 4, passed |
| Linux x86-64 musl in WSL | Hosted child | 1 hart, gate 1, passed |
| Linux x86-64 musl in WSL | QEMU virt | 2 harts, gate 4, passed |

The [Rust operator](../../hosted/src/operator.rs) checked the protected
write refusal, installed and read back instructions at 0x80200000,
and verified a breakpoint, register state and the result at 0x80201000.
It obtained 5050 for 1 through 100, parked a deliberate infinite loop,
then installed another program and obtained 55 for 1 through 10.

The Windows release executable was 440,832 bytes and the static Linux
build was 599,984 bytes with Rust 1.97.1. These checks exercise the five
shared commands. They give no evidence of physical board execution or
hardware isolation on the hosted platform.

The later [workspace exercise](WORKSPACE.md#switching-count-providers)
reused both gate targets for successive text statistics requests from
Linux. The Windows observations above cover the original console exercise.
