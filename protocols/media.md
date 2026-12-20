# POSITRON media

`media` is an operator-installed cargo contract for applications that need
video or audio. It is deliberately not a device, syscall, or gate service.
The producer owns the application side of the rings; a replaceable media
reflex owns the host/device side. A stalled consumer may drop media, but it
may not stop the producer or the gate.

## Frame ring

The frame region starts on a 64-byte boundary. The first eight words
are little-endian unsigned 64-bit integers. The reference `media-sink`
checks the first five values before it signals readiness. A packed
width and height at offset 8 fails that check with error 2.

| offset | size | value at launch | meaning |
|---:|---:|---:|---|
| 0 | 8 | `0x0031_5246_5849_5050` | magic `PPIXFR1\0` |
| 8 | 8 | `320` | width |
| 16 | 8 | `200` | height |
| 24 | 8 | `1` | one channel of 8-bit palette indices |
| 32 | 8 | `2` | slot count |
| 40 | 8 | `0` | published sequence |
| 48 | 8 | `0` | consumed sequence |
| 56 | 8 | `0` | reserved |
| 64 | 64 | unused at launch | producer scratch space |
| 128 | 64,000 × 2 | unused at launch | slot payloads, row-major pixels |

The legacy port uses offsets 64 and 68 for its own packed 32-bit pixel
and text dimensions. Old builds wrote them at 8 and 16, overwriting the
header. Rebuild the producer before attaching a header-checking sink.

Sequence zero means that no frame is published. To publish sequence `n`, the
producer writes slot `(n - 1) % 2`, then stores `n` at offset 40. The
consumer acknowledges at offset 48. The reference producer alternates
slots without waiting. The mapped host reader checks the sequence before
and after copying and drops the frame if it changed. Slow port reads
can straddle an overwrite. The producer uses volatile stores. The sink
uses acquire loads and release stores. No portable memory-ordering
guarantee has been verified for the pair.

## Audio ring

The audio region is a bounded byte ring:

| offset | size | value at launch | meaning |
|---:|---:|---:|---|
| 0 | 8 | `0x0031_4455_5849_5050` | magic `PPIXUD1\0` |
| 8 | 8 | `44_100` | samples per second |
| 16 | 8 | `2` | channels |
| 24 | 8 | `1` | signed little-endian 16-bit PCM |
| 32 | 8 | `65_536` | capacity in bytes |
| 40 | 8 | `0` | producer byte sequence |
| 48 | 8 | `0` | consumer byte sequence |
| 56 | 8 | `0` | reserved |
| 64 | capacity | unused at launch | interleaved PCM bytes |

The sink checks the first four words and requires at least 1,024 bytes
of capacity. A bad header gives error 3. The reference producer skips
new samples when full. The sink counts an overrun if the producer gets
more than one capacity ahead.

Run `python3 -m tools.build gate media-sink` and then
`python3 -m unittest tests.test_media_presentation.FrameRingLayoutTests`.
The tests construct the headers from these tables and compare them with
the launcher. The QEMU test checks the actual sink on valid and invalid
geometry, using simulated producer writes. It requires no application
assets and does not measure display timing.

## Host stream

The media reflex may expose frames and PCM on any operator-chosen transport.
The reference TCP presentation uses a fixed 32-byte little-endian header:

```
magic[8] = "PXMED1\0\0"
kind: u8       1 = frame, 2 = audio
flags: u8      reserved, zero
header_len: u16 (32)
payload_len: u32
sequence: u64
timestamp: u64 (machine clock ticks)
```

Payloads are never interpreted by the gate. A host bridge can write frame
payloads to a window or PPM sequence and PCM payloads to an `aplay` stream or
WAV file. This keeps presentation replaceable and keeps sound on the same
explicit reflex boundary as pixels.
