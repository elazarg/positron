# M5 exit — one NIC crosses a fenced local world transition

Date: 2026-07-30

This is the M5 device-cargo exit slice. A legacy virtio-net owner reaches a
checked no-DMA boundary, and a distinct PMP-confined world resumes the same
semantic Ethernet streams after local `become` without receiving device MMIO
until it has accepted the inherited state.

## What crossed

The predecessor stops its TX producer, drains every published frame and device
completion, disables its interrupt, writes virtio status zero, harvests final RX
already in RAM, and publishes a CRC-covered 96-byte continuation. The record
contains negotiated features, MAC, both 64-bit Ethernet-ring cursor pairs, and
monotonic RX/TX/drop observations. Virtqueue descriptor tables and 16-bit
indices do not cross.

`workloads/constructor-net` runs as ordinary S-mode cargo inside the recovery
half of an exact 256 KiB builder cell. It leaves the semantic rings in one
separately checked shared physical cell, embeds the device record as the
capsule's `DEVICE_CONTINUATIONS` payload, patches a relocated driver image,
hashes the complete 128 KiB successor, and invokes local descriptor-v3
`become`. The gate sees one RAM cell, two opaque non-executable auxiliary
cells, entry state, capsule bytes, and a hash—no NIC type or queue state.

The successor validates the inner CRC, valid ring distances, empty TX state,
and exact agreement between the record and shared ring headers using RAM alone.
It then acknowledges locally, receives MMIO authority, validates feature and
MAC identity, rebuilds fresh virtqueues, and continues at the inherited semantic
sequences. The live test sends one frame before and one after replacement and
observes both ring pairs advance exactly once.

## Authority boundary

The predecessor's direct PLIC route is explicitly withdrawn before activation.
Descriptor v3 records the exact 4 KiB virtio-mmio cell, denies predecessor RAM,
and transfers the non-executable 64 KiB ring cell without copying it into
rollbackable successor RAM. The gate withholds the MMIO cell throughout
`Provisional`; only the named successor's generation-bound `MXACKNOW` ecall
installs it while ending rollback. One live test faults an attempted provisional
MMIO load and observes `pmpio == 0`; another proves the acknowledged successor
can read that same range. A timeout test proves a provisional shared-cell write
remains after predecessor context and authority return.

The successor polls RX: the PLIC claim page is a separate physical range and
cannot honestly fit inside the current descriptor's one I/O cell. Thus this
result establishes exclusive functional device ownership, not atomic
restoration of the interrupt fast path.

Evidence is `tests/test_net_become.py`. It passed five consecutive
fresh-machine runs; the focused current network/HTTP/transition set is green.
The full regression suite is 635 tests, green. Descriptor, PMP, rollback, and
network tests cover v3. The Stage-II gate is 3044/4000 lines.

## What remains after M5

- local code constructs, invokes, and acknowledges the handoff, while the
  external operator still supplies `prepare` and finalization;
- a direct-route successor needs a generic route continuation plus separately
  checked PLIC authority, not device semantics hidden in the gate;
- PMP does not constrain DMA; moving an untrusted DMA owner waits for M6's
  physical platform and IOMMU.

The sovereignty connection is now modeled separately in
`formal/Positron/Sovereignty.lean`: accepted transition steps preserve the
recoverable gate's timer, trap-vector, port, and protected-memory reserves, and
an actuator opportunity occurs within one watchdog period under the explicit
hardware timer-delivery premise. The corresponding live test sees a heartbeat
while a provisional successor is still fenced, followed by rollback and resumed
predecessor progress.

`bench/results/M5-transition.md` now publishes guest-clocked mechanism timing:
30/30 successful 64 KiB handoffs (p50 1.583 ms, p99 2.699 ms) and 100/100
forced 5 ms-deadline rollbacks (total p50 6.912 ms, p99 8.194 ms; deadline
overshoot p99 3.194 ms). This closes the missing measurement, scoped to QEMU
TCG and the gate core rather than NIC quiescence or physical hardware.

> **Label added 2026-12-16.** With 30 handoffs the p99 quoted above is the
> largest of the 30 samples, from one machine, in a RAM-only 64 KiB probe.
> See the [label in the transition report](M5-transition.md). The NIC
> transition itself has no archived run: its evidence is
> `tests/test_net_become.py` passing.
