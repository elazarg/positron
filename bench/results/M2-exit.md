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

- `bench/results/m2-exit/verdict.json` — comparison, ratios, and all exit checks
- `bench/results/m2-exit/positron/` — transcript, blobs, raw port log, and
  detailed verdict
- `bench/results/m2-exit/linux/` — serial boot log, QEMU log, and detailed
  verdict
- `notes/m2-exit/ledger.json` — ownership, irreversible commits, assurances,
  and inventory intent
- `notes/m2-exit/journal.md` — benchmark decisions and the discarded
  delayed-ACK calibration
