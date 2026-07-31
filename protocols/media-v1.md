# POSITRON media-v1

`media-v1` is an operator-installed cargo contract for applications that need
video or audio. It is deliberately not a device, syscall, or gate service.
The producer owns the application side of the rings; a replaceable media
reflex owns the host/device side. A stalled consumer may drop media, but it
may not stop the producer or the gate.

## Frame ring

The frame region is little-endian and 64-byte aligned:

| offset | size | meaning |
|---:|---:|---|
| 0 | 8 | magic `0x0031_5246_5849_5050` (`PXIFR1\0`) |
| 8 | 8 | width, currently `320` |
| 16 | 8 | height, currently `200` |
| 24 | 8 | format `1` = indexed 8-bit pixels |
| 32 | 8 | slot count, currently `2` |
| 40 | 8 | published sequence (release store) |
| 48 | 8 | consumed sequence (release store) |
| 64 | 64,000 × 2 | slot payloads, row-major pixels |

Sequence zero means that no frame is published. To publish sequence `n`, the
producer writes slot `(n - 1) % 2`, then release-stores `n` at offset 40. The
consumer may retain the last complete frame and release-store its sequence at
offset 48. A producer never overwrites the slot currently being consumed.

## Audio ring

The audio region is a bounded byte ring:

| offset | size | meaning |
|---:|---:|---|
| 0 | 8 | magic `0x0031_4455_5849_5050` (`PXI AUD1` without the space) |
| 8 | 8 | sample rate (`44_100`) |
| 16 | 8 | channels (`2`) |
| 24 | 8 | format `1` = signed little-endian 16-bit PCM |
| 32 | 8 | capacity in bytes |
| 40 | 8 | producer byte sequence (release store) |
| 48 | 8 | consumer byte sequence (release store) |
| 64 | capacity | interleaved PCM bytes |

The producer may drop the oldest samples when the ring is full; the reflex
reports an overrun counter. Audio is therefore best effort and bounded, just
like a robot's telemetry path. It is not a hidden scheduler or a blocking
write primitive.

## Host stream

The media reflex may expose frames and PCM on any operator-chosen transport.
The reference TCP presentation uses a fixed 24-byte little-endian header:

```
magic[8] = "PXMED1\0"
kind: u8       1 = frame, 2 = audio
flags: u8      reserved, zero
header_len: u16 (24)
payload_len: u32
sequence: u64
timestamp: u64 (machine clock ticks)
```

Payloads are never interpreted by the gate. A host bridge can write frame
payloads to a window or PPM sequence and PCM payloads to an `aplay` stream or
WAV file. This keeps presentation replaceable and keeps sound on the same
explicit reflex boundary as pixels.
