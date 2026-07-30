# M5 transition mechanism measurement

Date: 2026-07-30

One fresh QEMU `virt` machine completed 30 successful descriptor-v3 handoffs
and 100 forced provisional rollbacks without failure.

| machine-clock interval | samples | p50 | p95 | p99 | max |
|---|---:|---:|---:|---:|---:|
| successful handoff | 30 | 2.435 ms | 3.680 ms | 3.865 ms | 3.865 ms |
| rollback, including 5 ms deadline | 100 | 7.424 ms | 7.790 ms | 8.230 ms | 8.479 ms |
| rollback overshoot past deadline | 100 | 2.424 ms | 2.790 ms | 3.230 ms | 3.479 ms |

All percentiles are nearest-rank observed samples. The machine reported a
10 MHz timebase and a 100 ms watchdog period. Every p99 stayed below one
watchdog period, every failed generation crossed its configured deadline, and
all 130 allocated generations were strictly increasing.

## What the clock brackets

`workloads/transition-probe` is a 90-byte position-independent S-mode image. Its
steady loop publishes the RISC-V `time` CSR into a descriptor-v3 shared cell.
On successor entry, its first timestamp is subtracted from the predecessor's
last publication. The successful-handoff interval therefore contains gate
parking and context capture, SHA-256 over one 64 KiB cell, PMP authority
transfer, and successor entry. Host UART staging and polling are outside it.

For rollback, an arm/seen handshake resets the loop's maximum-gap observation
immediately before activation. The candidate spins without acknowledging. When
the deadline expires, the exact predecessor resumes inside its publishing loop
and records the total missing-time interval. Subtracting the configured 5 ms
deadline yields the reported overshoot.

## Scope

This measures the transition mechanism under QEMU 10.1.0 TCG, not physical
interrupt latency and not a device quiescence protocol. The successful cells
are 64 KiB; the current NIC constructor hashes 128 KiB and has additional
cargo-side work before invoking `become`. The benchmark is evidence for bounded
gate downtime and repeated rollback reliability, not a claim that arbitrary
worlds or real hardware share these exact timings.

The checked verdict is
`bench/results/m5-transition/verdict.json`; the complete wire history,
`port.bin`, and QEMU log are in the same directory. The measuring instrument is
tested by `tests/test_m5_transition.py`.
