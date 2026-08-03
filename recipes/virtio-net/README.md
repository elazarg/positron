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
| `claim` | PLIC claim/complete address, or zero for route-independent polling |
| `rx_queue`, `tx_queue` | page-aligned queue regions |
| `rx_buffers`, `tx_buffers` | eight 2048-byte virtio buffers each |
| `rx_ring`, `tx_ring` | ring-v1 bases for ordinary Ethernet frames |
| `continuation` | optional 96-byte device continuation consumed at world entry |

`route` is machine-wide and initially enables a PLIC source in every S-mode
context. A multi-hart deployment therefore narrows that source's PLIC enable bit
to the chosen driver hart, as `tests/test_virtio_net.py` demonstrates. The
operator normally routes the source to `_net_reflex`, runs `_net_start` on that
hart, and runs a consumer with the two ring addresses. RX is also polled with
`SEIE` masked around the non-reentrant queue walker. A successor with
`claim = 0` therefore needs only the NIC MMIO cell and can start before an
interrupt route exists.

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

At world entry, a nonzero `CONFIG.continuation` is checked for exact format and
CRC, valid ring distances, an empty TX ring, and exact agreement with both
physical ring headers. These checks touch RAM only. The successor then invokes
the gate's generation-bound `PXACKNOW` aperture, which ends rollback and grants
its previously withheld MMIO cell. Only then does it read offered features and
MAC, confirm device identity, and rebuild the implementation-specific
virtqueues and RX postings. A same-world resume
uses its already-live ring headers rather than replaying the inherited record.
A frame arriving at the host-facing device while reset may be queued or dropped
by the platform; no promise is made about it.

Malformed TX entries are consumed and dropped before a virtio descriptor is
published, so an untrusted length cannot become DMA. This is bounds containment,
not isolation: both programs can still address the same physical RAM until an
operator installs PMP or paging.

## Limits

- legacy virtio-mmio version 1 only;
- Ethernet frames only, no IP or TCP;
- one queue pair and two eight-slot rings;
- RX and TX poll because shared RAM has no wakeup primitive; direct RX
  interrupts reduce latency but do not change the ring contract;
- RX ring overflow drops rather than applying policy;
- the interrupt wrapper preserves the complete integer context, but no floating
  point or vector context;
- this is a reversible service test, not an actuator commit path.

## Assurance: `tested`

The two-hart path is exercised against QEMU's real virtio-net device. The test
parks policy without resetting the NIC, injects malformed TX metadata, and wraps
both rings across 32 frames with no port call in the packet window. It also
quiesces with a stopped producer, validates and round-trips the continuation,
observes no queue DMA while reset, resumes, and carries fresh traffic. The idle
loop's interrupt-enable operand is declared to the compiler rather than hidden
inside the inline assembly, which is what keeps it from being clobbered.

`tests/test_net_become.py` then withdraws the old direct route, gives a local
S-mode constructor exact builder and NIC authority, enters a distinct confined
copy of this driver through `become`, decodes the NIC record from the live
capsule, locally acknowledges before its first MMIO access, finalizes, and
exchanges another frame on the next ring sequences. The
recipe remains sovereign-recoverable, not proved and not a general NIC driver.
The successor polls: atomic transfer of the direct PLIC path remains separate
work because the PLIC claim page is not inside descriptor v2's one I/O cell.
