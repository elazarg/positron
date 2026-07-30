# virtio-net — a single-owner NIC behind Ethernet rings

## What it proves

The mind can discover and configure a virtio NIC once, install a small S-mode
driver, and hand protocol policy to a different program:

```text
host → virtio RX → PLIC reflex → RX ring
                                      ↓
                           consumer workload
                                      ↓
host ← virtio TX ← driver poll ← TX ring
```

The driver owns every virtio descriptor and MMIO operation. It publishes and
accepts only bounded Ethernet frames through the SPSC contract in
[`RING.md`](RING.md). `workloads/ether-echo` is the first consumer and runs on a
different hart. Parking that workload stops echo policy while the driver
continues to receive and buffer.

No gate code and no operator verb executes per packet.
`harness/devices/virtio_net.py` remains the zero-resident baseline whose verb
cost explains why this code is installed.

## Wiring

The operator reads the virtio-mmio and PLIC addresses from the DTB, allocates two
legacy virtqueues, their buffers, and two initialized ring-v1 regions, then fills
`CONFIG`:

| field | meaning |
|---|---|
| `mmio` | legacy virtio-mmio NIC base |
| `claim` | PLIC claim/complete address for the driver hart's S-mode context |
| `rx_queue`, `tx_queue` | page-aligned queue regions |
| `rx_buffers`, `tx_buffers` | eight 2048-byte virtio buffers each |
| `rx_ring`, `tx_ring` | ring-v1 bases for ordinary Ethernet frames |

`route` is machine-wide and initially enables a PLIC source in every S-mode
context. A multi-hart deployment therefore narrows that source's PLIC enable bit
to the chosen driver hart, as `tests/test_virtio_net.py` demonstrates. The
operator routes the source to `_net_reflex`, runs `_net_start` on that hart, and
runs a consumer with the two ring addresses.

The recipe negotiates only `VIRTIO_NET_F_MAC`. `STATS` contains ten 64-bit words:
ready, startup error, NIC RX, NIC TX, drops, RX used index, TX available index,
RX-ring producer, TX-ring consumer, and malformed-ring observations.

## Quiescence and continuation

`CONTROL` is a four-state request/acknowledgement word: running (`0`), quiesce
requested (`1`), quiesced (`2`), and resume requested (`3`). Before requesting
quiescence, a constructor must stop the TX-ring producer and keep it stopped.
The driver then consumes all published TX frames, waits for every submitted
descriptor to complete, disables its external interrupt, and writes virtio
status zero. For this legacy transport, status zero synchronously withdraws the
queue PFNs and is the DMA boundary. The driver performs one final harvest of RX
completions already present in RAM, publishes `CONTINUATION`, and acknowledges
state `2`.

`CONTINUATION` is a CRC-covered 96-byte device-specific record containing the
negotiated features and MAC, both Ethernet-ring cursor pairs, and monotonic NIC
RX/TX/drop observations. Its exact layout is in [`RING.md`](RING.md); the host
codec is `VirtioNetContinuation` in `harness/devices/virtio_net.py`. It is
ordinary `DEVICE_CONTINUATIONS` capsule payload, not a gate structure.

Resume resets and rebuilds both implementation-specific virtqueues and RX
postings, but preserves the semantic Ethernet rings and their sequence
counters. A frame arriving at the host-facing device while reset may be queued
or dropped by the platform; no promise is made about it. Fresh traffic after
resume uses the preserved ring state.

Malformed TX entries are consumed and dropped before a virtio descriptor is
published, so an untrusted length cannot become DMA. This is bounds containment,
not isolation: both programs can still address the same physical RAM until an
operator installs PMP or paging.

## Limits

- legacy virtio-mmio version 1 only;
- Ethernet frames only, no IP or TCP;
- one queue pair and two eight-slot rings;
- TX busy-polls because shared RAM has no wakeup primitive; a later timer/IPI
  recipe can sleep the hart without changing the ring contract;
- RX ring overflow drops rather than applying policy;
- the interrupt wrapper preserves the complete integer context, but no floating
  point or vector context;
- this is a reversible service test, not an actuator commit path.

## Assurance: `tested`

The two-hart path is exercised against QEMU's real virtio-net device. The test
parks policy without resetting the NIC, injects malformed TX metadata, and wraps
both rings across 32 frames with no port call in the packet window. It also
quiesces with a stopped producer, validates and round-trips the continuation,
observes no queue DMA while reset, resumes, and carries fresh traffic. It exposed
a hidden inline-assembly register clobber when the old idle loop first became
active; the interrupt-enable operand is now visible to the compiler.

The recipe remains sovereign-recoverable, not proved and not a general NIC
driver. Its direct PLIC route is still predecessor-world state: an actual
`become` must withdraw or transfer that route before this is a complete
cross-world device handoff.
