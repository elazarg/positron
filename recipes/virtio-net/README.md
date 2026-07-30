# virtio-net — Ethernet echo with the mind and gate off the packet path

## What it proves

The mind can discover and configure a virtio NIC once, install a small S-mode
reflex, and then become idle:

```text
host frame → virtio RX queue → PLIC → _net_reflex
           → virtio TX queue → host frame
```

No gate code and no operator verb executes per packet. This is the first resident
M2 network mechanism; it deliberately echoes Ethernet rather than implementing IP
or TCP so queue ownership, interrupt delivery, and cost can be tested separately
from protocol policy.

`harness/devices/virtio_net.py` is the zero-resident baseline. It drives the same
queues through `peek` and `poke`; its measured round trips explain why this reflex
is installed.

## Wiring

The operator reads the virtio-mmio and PLIC addresses from the DTB, allocates two
legacy virtqueues and their buffers, and fills `CONFIG`:

| field | meaning |
|---|---|
| `mmio` | legacy virtio-mmio NIC base |
| `claim` | PLIC claim/complete address for the chosen S-mode hart |
| `rx_queue`, `tx_queue` | page-aligned queue regions |
| `rx_buffers`, `tx_buffers` | eight 2048-byte packet buffers each |

It then routes the NIC's PLIC source to `_net_reflex` and runs `_net_start` with a
stack. The recipe negotiates only `VIRTIO_NET_F_MAC`; it assumes nothing else.

`STATS` contains seven 64-bit words: ready, error, received frames, transmitted
frames, drops, RX used index, and TX available index.

## Limits

- legacy virtio-mmio version 1 only;
- Ethernet frames only, no IP/TCP and no shared consumer ring yet;
- one queue pair, eight descriptors, one hart;
- echo is a reversible test behavior, not an actuator commit path;
- the reflex clobbers caller-saved registers and may interrupt only its own idle
  context.

## Assurance: `tested`

The recipe is exercised against QEMU's real virtio-net device and socket backend.
It is recoverable by the gate, not proved and not safe to treat as a general NIC
driver.
