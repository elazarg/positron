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
