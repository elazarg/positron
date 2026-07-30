# M5 progress — one NIC crosses a local world transition

Date: 2026-07-30

This is the first complete device-cargo slice, not M5 exit. A legacy virtio-net
owner now reaches a checked no-DMA boundary, and a distinct PMP-confined world
resumes the same semantic Ethernet streams after local `become`.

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

The successor validates the inner CRC, feature and MAC identity, valid ring
distances, empty TX state, and exact agreement between the record and shared
ring headers before enabling the device. It rebuilds fresh virtqueues and
continues at the inherited semantic sequences. The live test sends one frame
before and one after replacement and observes both ring pairs advance exactly
once.

## Authority boundary

The predecessor's direct PLIC route is explicitly withdrawn before activation.
Descriptor v3 transfers the exact 4 KiB virtio-mmio cell, denies predecessor
RAM, and transfers the non-executable 64 KiB ring cell without copying it into
rollbackable successor RAM. A live timeout test proves a provisional
successor's write remains after the predecessor context and shared authority
return. This supplies a concrete non-rewinding mapping for trusted sequence
state; it does not stop malicious cargo from writing a smaller value.

The successor polls RX: the PLIC claim page is a separate physical range and
cannot honestly fit inside the current descriptor's one I/O cell. Thus this
result establishes exclusive functional device ownership, not atomic
restoration of the interrupt fast path.

Evidence is `tests/test_net_become.py`. It passed five consecutive
fresh-machine runs; the focused current network/HTTP/transition set is green.
The full regression suite is 630 tests, green. Descriptor, PMP, rollback, and
network tests cover v3. The Stage-II gate is 2954/4000 lines.

## What remains before M5 exit

- descriptor v3 now gives trusted cargo a concrete non-rewinding physical
  mapping, but machine-enforced monotonic writes or a provisional-effect fence
  remains open;
- local code still constructs and invokes the handoff, while the external
  operator supplies `prepare`, acknowledgement, and finalization;
- a direct-route successor needs a generic route continuation plus separately
  checked PLIC authority, not device semantics hidden in the gate;
- PMP does not constrain DMA; moving an untrusted DMA owner waits for M6's
  physical platform and IOMMU.

The sovereignty connection is now modeled separately in
`formal/Maxwell/Sovereignty.lean`: accepted transition steps preserve the
recoverable gate's timer, trap-vector, port, and protected-memory reserves, and
an actuator opportunity occurs within one watchdog period under the explicit
hardware timer-delivery premise. The corresponding live test sees a heartbeat
while a provisional successor is still fenced, followed by rollback and resumed
predecessor progress.

`bench/results/M5-transition.md` now publishes guest-clocked mechanism timing:
30/30 successful 64 KiB handoffs (p50 2.435 ms, p99 3.865 ms) and 100/100
forced 5 ms-deadline rollbacks (total p50 7.424 ms, p99 8.230 ms; deadline
overshoot p99 3.230 ms). This closes the missing measurement, scoped to QEMU
TCG and the gate core rather than NIC quiescence or physical hardware.
