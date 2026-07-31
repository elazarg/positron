# Doom on interactive-v0

Yes in architecture; not with the byte-terminal contract alone.

The released Doom engine is ordinary portable C above a small platform edge.
The maintained `doomgeneric` adaptation makes that edge especially clear:
`DG_Init`, `DG_DrawFrame`, `DG_SleepMs`, `DG_GetTicksMs`, and `DG_GetKey`.
Its upstream README is the porting contract:
[doomgeneric](https://gitlab.com/weinholt/doomgeneric). The original engine
source is published by id Software:
[id-Software/DOOM](https://github.com/id-Software/DOOM).

A POSITRON port should map those functions to negotiated cargo, not add them to
the gate:

| Doom edge | POSITRON mapping |
|---|---|
| `DG_GetKey` | bounded key-event input ring |
| `DG_GetTicksMs` | the existing read-only monotonic counter |
| `DG_SleepMs` | initially deadline polling; later a timer/wake reflex |
| `DG_DrawFrame` | a new bounded 320×200 pixel/frame contract |
| WAD data | externally supplied immutable region first; storage cargo later |
| allocation/C runtime | linked into the application cargo |
| sound | optional later reflex; not required for first acceptance |

The missing primitive is efficient display output. Sending every frame through
the 4 KiB terminal ring would work only as a pathological proof and would
exercise the wrong design. The right next slice is a `framebuffer-v1` contract
with ownership, dimensions, format, frame sequence, and bounded overwrite or
backpressure semantics. On QEMU, a replaceable display reflex can initially
present that buffer through a host window; later it can own virtio-gpu or a
physical scanout device.

First Doom acceptance should therefore require:

1. the unmodified game loop runs as the hart-3 application;
2. input, time, pixels, and immutable WAD bytes are its only world contracts;
3. the NIC/terminal cargo can be removed without changing the Doom port;
4. no gate command is needed per frame;
5. the gate can freeze and recover the complete running state;
6. no proprietary WAD is committed—the operator supplies game data separately.

QEMU's configured RAM and RISC-V CPU are ample for the original engine. The
remaining work is a small platform/runtime port and a real pixel channel, not a
new scheduler, syscall table, filesystem, or conventional kernel.
