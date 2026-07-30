# constructor-net — build a reset-safe NIC successor locally

`constructor-net` is the first device-aware ordinary constructor. It receives
one recovery-cell image and continuation, plus two semantic Ethernet rings in a
separately checked shared cell. It validates those inputs, constructs a fixed
128 KiB successor cell, embeds the continuation as the capsule's
`DEVICE_CONTINUATIONS` section, patches the successor to use the rings in
place, hashes the complete cell, and invokes local descriptor-v3 `become`.

The fixed successor layout is:

| offset | bytes | content |
|---:|---:|---|
| `0x0000` | `< 0x1000` | position-independent `virtio-net` image |
| `0x1000`, `0x3000` | `0x2000` each | rebuilt RX/TX virtqueues |
| `0x5000`, `0x9000` | `0x4000` each | eight RX/TX DMA buffers |
| `0x17000` | `224` | capsule; NIC record begins at `0x17080` |
| `0x20000` | — | initial stack top |

The constructor and successor are the two exact 128 KiB halves of a 256 KiB
builder PMP cell. The virtio-mmio range is named by `pmpio`, while `pmpshared`
transfers a distinct non-executable cell containing both rings. The gate
withholds `pmpio` while the successor validates the capsule and ring cursors
using RAM alone. Its generation-bound `MXACKNOW` ecall atomically ends rollback
and grants MMIO before device initialization. A failed provisional world returns
the shared cell's authority to recovery without rewinding its bytes, so sequence
cursors have one physical history across rollback. The gate treats both
auxiliary cells opaquely.

The PLIC is a separate physical range, so the successor starts with RX polling
and no direct route. That is a safe functional handoff, not the final interrupt
handoff. Adding hidden PLIC authority merely to preserve the old fast path
would defeat the point of the transition check.
