# Stream ring v1

This is a negotiated SPSC byte-stream interface, not a gate ABI. An operator
may replace both endpoints and the layout together.

Each ring occupies 4,160 bytes: a 64-byte header followed by 4,096 bytes.

| offset | width | value |
|---:|---:|---|
| `0x00` | 8 | magic `0x00314d5254535850` (little-endian `PXSTRM1\0`) |
| `0x08` | 8 | capacity `4096` |
| `0x10` | 8 | producer sequence, initially zero |
| `0x18` | 8 | consumer sequence, initially zero |
| `0x20` | 32 | reserved zero |
| `0x40` | 4096 | byte storage |

Available bytes are `producer - consumer`, modulo 2⁶⁴, and must never exceed
capacity. The producer writes bytes and then publishes the new producer with
Release ordering. The consumer observes it with Acquire ordering, reads bytes,
then publishes the new consumer with Release ordering. Storage wraps modulo
4096; sequence numbers do not reset during a world.

The input ring has `terminal-stream` as producer and the application as
consumer. The output ring reverses those roles. A full ring applies
backpressure; neither endpoint overwrites unread data.
