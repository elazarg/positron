# M5 transition mechanism measurement

Date: 2026-07-30

One fresh QEMU `virt` machine completed 30 successful descriptor-v3 handoffs
and 100 forced provisional rollbacks without failure.

| machine-clock interval | samples | p50 | p95 | p99 | max |
|---|---:|---:|---:|---:|---:|
| successful handoff | 30 | 1.583 ms | 2.514 ms | 2.699 ms | 2.699 ms |
| rollback, including 5 ms deadline | 100 | 6.912 ms | 7.775 ms | 8.194 ms | 8.449 ms |
| rollback overshoot past deadline | 100 | 1.912 ms | 2.775 ms | 3.194 ms | 3.449 ms |

All percentiles are nearest-rank observed samples. The machine reported a
10 MHz timebase and a 100 ms watchdog period. Every p99 stayed below one
watchdog period, every failed generation crossed its configured deadline, and
all 130 allocated generations were strictly increasing.

> **What these numbers support (label added 2026-12-16).** With 30 samples the
> nearest-rank p99 is the 30th of 30: the handoff "p99" **is the maximum**
> (26,985 ticks of 100 ns), and the p95 is the second largest (25,142). That
> maximum was the first handoff after boot. Read "2.699 ms" as the worst of 30
> on one machine. It is not an estimate of a tail. For the 100 rollbacks the
> p99 is the 99th of 100 (81,935 ticks) and the maximum is 84,490. The probe is
> RAM-only: one 64 KiB cell, no device, no quiescence, one QEMU 10.1.0 TCG
> machine, guest clock. Recomputed from `successful_handoff_ticks` and
> `rollback_total_ticks` in [`verdict.json`](m5-transition/verdict.json); all
> ten table cells in the first two rows match. That file was replaced twice
> after first publication; the [index](EXPERIMENTS.md#raw-artifacts-rewritten-after-publication)
> lists the commits.

## What the clock brackets

`workloads/transition-probe` is a 90-byte position-independent S-mode image. Its
steady loop publishes the RISC-V `time` CSR into a descriptor-v3 shared cell.
On successor entry, its first timestamp is subtracted from the predecessor's
last publication. The successful-handoff interval therefore contains gate
parking and context capture, SHA-256 over one 64 KiB cell, rollback-safe PMP
authority transfer, and successor entry. Host UART staging and polling are
outside it. This RAM-only benchmark uses external acknowledgement after the
interval; the separate live NIC test exercises successor-local acknowledgement
and the withheld-I/O grant.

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
`port.bin`, QEMU log, and the exact gate and probe ELF inputs are in the same
directory. The measuring instrument is tested by `tests/test_m5_transition.py`.
