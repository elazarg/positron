# Ethernet ring v1

This is the negotiated interface between one `virtio-net` driver and one
Ethernet consumer. It is recipe cargo, not a gate ABI: an operator may install a
different layout by loading a different pair of programs.

Each direction is a single-producer/single-consumer ring in coherent physical
RAM. The operator allocates and zeroes 16,448 bytes, then writes this 64-byte
header:

| offset | width | value |
|---:|---:|---|
| `0x00` | 8 | magic `0x31474e495257584d` (little-endian `MXWRING1`) |
| `0x08` | 8 | capacity `8` |
| `0x10` | 8 | slot stride `2048` |
| `0x18` | 8 | producer sequence, initially `0` |
| `0x20` | 8 | consumer sequence, initially `0` |
| `0x28` | 24 | reserved zero |

Eight 2,048-byte slots follow at offset `0x40`. A slot is:

| offset | width | meaning |
|---:|---:|---|
| `0x00` | 8 | commit sequence, equal to producer + 1 |
| `0x08` | 8 | Ethernet frame length, 14–2032 |
| `0x10` | 2032 | complete Ethernet frame, without a virtio header |

The producer reads the consumer with Acquire ordering and refuses to overwrite
when `producer - consumer == 8`. It writes the slot, then publishes
`producer + 1` with Release ordering. The consumer reads producer with Acquire,
validates the slot sequence and length, processes it, then publishes
`consumer + 1` with Release. Counters wrap modulo 2⁶⁴; slot selection is sequence
modulo eight.

RX has the driver as producer and the workload as consumer. TX reverses those
roles. Only the driver sees virtio headers, descriptors, queue indices, or MMIO.
Backpressure is explicit: a full RX ring drops at the driver; a full TX ring
stalls the workload.

The sequence is the commit marker. Publishing an index before its slot is
complete, reusing an occupied slot, accepting an out-of-range length, or
observing more than eight outstanding entries is a protocol violation. The
driver contains malformed TX entries by dropping them without DMA and records
the observation in `STATS`.

## Device continuation v1

The Ethernet-ring counters are the semantic queue state across a device reset.
The virtqueue descriptor tables and 16-bit available/used indices are
implementation state and are rebuilt from zero by the new owner. After draining
TX and resetting the device, the old owner publishes this 96-byte little-endian
record:

| offset | width | meaning |
|---:|---:|---|
| `0x00` | 8 | magic `MXNETC1\0` |
| `0x08` | 2 | version `1` |
| `0x0a` | 2 | record length `96` |
| `0x0c` | 4 | flags, zero |
| `0x10` | 8 | negotiated feature bits |
| `0x18` | 8 | MAC in the low six bytes; high bytes zero |
| `0x20` | 8 | RX-ring producer |
| `0x28` | 8 | RX-ring consumer |
| `0x30` | 8 | TX-ring producer |
| `0x38` | 8 | TX-ring consumer |
| `0x40` | 8 | cumulative NIC RX observations |
| `0x48` | 8 | cumulative NIC TX submissions |
| `0x50` | 8 | cumulative drops |
| `0x58` | 4 | IEEE CRC-32 over bytes `0x00..0x57` |
| `0x5c` | 4 | reserved zero |

The constructor must stop the TX producer before asking the device owner to
quiesce. At acknowledgement, both producer/consumer distances must be valid and
TX must be empty. The record can then be carried as an opaque device
continuation in the world capsule. The successor validates it, rebuilds the
legacy virtqueues, and resumes at the shared rings' existing 64-bit sequences.
`constructor-net` is the first concrete producer of that capsule section, and
`tests/test_net_become.py` verifies that the next post-transition frame advances
both carried sequence pairs exactly once.
