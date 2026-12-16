# Minimal Linux baseline

M2 compares POSITRON with Linux on the same QEMU `virt` machine and raw socket
NIC. This directory keeps the Linux side intentionally narrow:

- `server.c` is a freestanding RISC-V PID 1. It assigns `10.0.2.15/24` to
  `eth0`, listens on port 80, and serves the same static response through
  `epoll`.
- `server.ld` creates a static Linux executable without a cross libc.
- `build.py` compiles that server, creates a deterministic `newc` initramfs,
  and downloads a SHA-256-pinned Debian stable installer kernel and OpenSBI
  firmware from an immutable Debian snapshot. It extracts only the matching
  kernel's `virtio_net`, `virtio_mmio`, and two failover dependency modules
  from Debian's pinned installer initramfs.

There is no shell, package manager, filesystem service, DHCP client, or
background daemon in the measured guest. Linux contributes its kernel, driver,
and TCP/IP implementation; everything else in the comparison is shared.

Build it with:

```sh
python3 bench/linux/build.py
```

Generated files live under `build/bench/linux/` and are not authoritative.

The builder prefers `clang` and `rust-lld` on PATH. It also recognizes
`clang-21`, the EFI builder's cached local Clang 21 and the pinned Rust
toolchain's host linker. No compiler is downloaded by this lookup.
Use `python3 -m unittest tests.test_m2_benchmark` to check the baseline.
