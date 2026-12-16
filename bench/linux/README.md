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

## The tuned arm

`python3 bench/linux/build.py --tuned` also builds a second initramfs,
`build/bench/linux/initramfs-tuned.cpio.gz`, around `server_tuned.c`. The
firmware, kernel and modules are the same pinned files. The M2 server and
initramfs above are not changed by it and rebuild to the same digests.

`server_tuned.c` is the same freestanding PID 1 with tunings that the kernel
command line switches on through `positron.tune=`: `s` a non-blocking spin
loop in place of `epoll`, `aN` pin the server to hart N, `iN` route the NIC
interrupt to hart N, `hN` a spinning child on hart N, `bN` kernel busy
polling for N microseconds, and `m` send the response with `MSG_MORE`. It
prints each setting back on the console as `POSITRON_TUNE ...` after reading
it from the kernel, so a tuning that did not take effect is visible. Which
combination the specialization benchmark uses, and why, is recorded in
[`bench/specialization/PREDECLARATION.md`](../specialization/PREDECLARATION.md).
