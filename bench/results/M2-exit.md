# M2 — Service. Exit report.

Date: 2026-07-30

PLAN.md M2 requires resident virtio-net and TCP/HTTP cargo whose steady-state
p50 and p99 are within 2× a minimal Linux+epoll service on the same VM, with
zero mind tokens and a published abstraction inventory.

**Met.**

| guest | p50 | p99 | QEMU CPU / request |
|---|---:|---:|---:|
| POSITRON | 0.802 ms | 1.193 ms | 2.235 ms |
| Linux | 0.712 ms | 1.963 ms | 1.760 ms |
| POSITRON / Linux | **1.128×** | **0.608×** | 1.269× |

> **What these ratios support (label added 2026-12-16).** One run per guest,
> so there is no spread and no way to tell a difference from run-to-run noise.
> Both guests ran under QEMU TCG (the runners pass no accelerator flag, and
> the report's own limits call it a TCG comparison) behind the same legacy
> virtio-mmio `virtio-net-device`, so this compares two guests' paths through
> one emulator. Recomputed from the
> `latency_ns` arrays in [`positron/verdict.json`](m2-exit/positron/verdict.json)
> and [`linux/verdict.json`](m2-exit/linux/verdict.json): 802,283 / 711,550 ns
> = 1.128×, 1,193,264 / 1,962,658 ns = 0.608×, and 2,234,668 / 1,760,407 ns
> = 1.269×.
>
> The Linux p99 sample is its first measured request. Its five largest samples
> are requests 0, 10, 18, 36 and 39 of 200, all in the first fifth of the
> window, while POSITRON's five largest are requests 90 to 167. The 0.608×
> figure therefore reflects a handful of early Linux requests after 20
> warm-ups in one run. Dropping request 0 alone does not reverse it (Linux p99
> becomes 2,188,519 ns, ratio 0.545×); at p95 the ratio is 1,108,867 /
> 1,472,135 ns = 0.753×.
>
> At the median and in CPU per request POSITRON was **slower** than a generic
> Debian kernel: 1.128× and 1.269×. The 2× bound is this milestone's exit
> threshold. [Falsification criterion 3](../../DESIGN.md#13-falsification-criteria)
> asks for a benefit over the best fixed mechanism in overhead or simplicity.
> **This data does not meet criterion 3** and leaves it open.

> **Later measurement (note added 2026-12-16).** A matched benchmark with a
> predeclared rule, 30 blocks of fresh boots, pinned CPUs and a tuned Linux
> arm is in [SPECIALIZATION-v1.md](SPECIALIZATION-v1.md). It scores
> criterion 3 as undetermined on both overhead and simplicity. The numbers
> in this report are unchanged.

Both latency ratios pass the 2× exit threshold. CPU was required to be
reported, not thresholded: POSITRON used 26.9% more QEMU CPU per request in this
run. [Host CI at 765301f](suite-765301f.json) reported 974 tests with 214 skipped.

## Controlled comparison

`bench/m2_compare.py` made 20 warmup connections and then measured 200
sequential HTTP/1.1 connections to each guest. Percentiles use nearest rank, so
p50 and p99 are observed samples rather than interpolations. Both guests used:

- QEMU 10.1.0, `virt`, `rv64`, four harts, and 1 GiB;
- the same `virtio-net-device`, MAC address, socket-netdev cable, static IPv4
  address, raw Ethernet/TCP client, GET request, and byte-exact response;
- `TCP_NODELAY` on the outer QEMU socket tunnel, so its ACK/request writes do
  not impose a shared delayed-ACK floor; and
- host-side QEMU CPU accounting summed in nanoseconds across every QEMU thread
  from `/proc/<pid>/task/*/schedstat`.

The necessary boot difference is explicit. POSITRON uses `-bios none` because
its 1,801-line gate owns M-mode. Linux uses pinned OpenSBI and a pinned Debian
13 stable RISC-V kernel.

The Linux userspace is not a distribution installation. `bench/linux/server.c`
is a freestanding 7 KiB static PID 1 using direct Linux syscalls. It loads only
the matching `virtio_net`, `virtio_mmio`, and two dependency modules, assigns
the address, and serves the same response from an actual `epoll` loop. The
kernel, OpenSBI package, installer initramfs, locally linked server, and
resulting initramfs hashes are recorded in
`bench/results/m2-exit/linux/verdict.json`.

## The zero-token claim

The POSITRON transcript sequence is sampled immediately before and after all
200 measured requests. It does not change. No mind arm is constructed or
called inside the scripted network window, so the result records:

| meter | observed |
|---|---:|
| operator commands | 0 |
| mind invocations | 0 |
| mind tokens | 0 |

This is exact by construction, not an estimate from a provider bill.

## Operator and commit evidence

Before the window, the operator reads the DTB, discovers the NIC, loads the two
ELFs, initializes both complete rings, supplies their machine facts, narrows
the PLIC source, and runs the NIC owner and HTTP cargo on separate S-mode
harts. The transcript is tied to source commit `bec1e2e`.

The ledger declares network egress irreversible. It records 661 unique TX
sequences across warmup and measurement (one ARP reply and three TCP frames per
connection), all reconciled with the driver and drained ring. The ledger audit
and transcript cross-check are clean.

The measured and declared abstraction inventory is exactly:

```text
{ethernet-ring-v1, http-wiring, uart, virtio-net-reflex}
```

No semantic inventory note was accepted without its poke, entry, route, or
backend evidence, and there is no intent/history gap.

## Limits

This is a localhost QEMU/TCG comparison of one static response and one
connection at a time. It does not establish multi-client throughput, physical
NIC performance, TLS behavior, or a broad workload distribution. The Debian
kernel is a stable generic kernel; its userspace is deliberately smaller than
Buildroot or Alpine so no unrelated daemon enters the measurement.

The result is one controlled run, not a claim that POSITRON generally
outperforms Linux. It establishes the narrower M2 statement: the resident path
does not need mind or gate mediation per request and is within the declared
latency bound.

## Artifacts

**Portable paths, 2026-12-17.** The archived
[`linux/verdict.json`](m2-exit/linux/verdict.json) now uses repository-relative
paths for four entries in `machine.argv`. Only the checkout prefix was
removed from the `-bios`, `-kernel`, `-serial` and `-initrd` arguments.
The serial argument retains its `file:` prefix. Commit `d1bf4fb` retains
the earlier copy. All other bytes in this verdict, including the full
latency samples, CPU figures and artifact hashes, are unchanged. Recheck
the archived comparison, transcript and ledger from the repository root.

```sh
python3 -m unittest tests.test_m2_benchmark.TestCommittedM2Exit
```

- `bench/results/m2-exit/verdict.json` — comparison, ratios, and all exit checks
- `bench/results/m2-exit/positron/` — transcript, blobs, raw port log, and
  detailed verdict
- `bench/results/m2-exit/linux/` — serial boot log, QEMU log, and detailed
  verdict
- `notes/m2-exit/ledger.json` — ownership, irreversible commits, assurances,
  and inventory intent
- `notes/m2-exit/journal.md` — benchmark decisions and the discarded
  delayed-ACK calibration
