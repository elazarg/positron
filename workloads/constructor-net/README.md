# constructor-net — build a reset-safe NIC successor locally

`constructor-net` is the first device-aware ordinary constructor. It receives
only recovery-cell inputs: a relocatable `virtio-net` flat image, snapshots of
the two semantic Ethernet rings, and the quiesced owner's 96-byte continuation.
It validates those inputs, constructs a fixed 128 KiB successor cell, embeds the
continuation as the capsule's `DEVICE_CONTINUATIONS` section, patches the
successor's physical configuration, hashes the complete cell, and invokes local
descriptor-v2 `become`.

The fixed successor layout is:

| offset | bytes | content |
|---:|---:|---|
| `0x0000` | `< 0x1000` | position-independent `virtio-net` image |
| `0x1000`, `0x3000` | `0x2000` each | rebuilt RX/TX virtqueues |
| `0x5000`, `0x9000` | `0x4000` each | eight RX/TX DMA buffers |
| `0xd000`, `0x12000` | `0x4040` each | carried Ethernet rings |
| `0x17000` | `224` | capsule; NIC record begins at `0x17080` |
| `0x20000` | — | initial stack top |

The constructor and successor are the two exact 128 KiB halves of a 256 KiB
builder PMP cell. Only the virtio-mmio range crosses as `pmpio`; the PLIC is a
separate physical range, so the successor starts with RX polling and no direct
route. That is a safe functional handoff, not the final interrupt handoff.
Adding hidden PLIC authority merely to preserve the old fast path would defeat
the point of the transition check.
