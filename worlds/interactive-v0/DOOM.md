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
| `DG_DrawFrame` | `media-v1`'s bounded 320×200 indexed frame ring |
| WAD data | externally supplied immutable region first; storage cargo later |
| allocation/C runtime | linked into the application cargo |
| sound | `media-v1`'s bounded 44.1 kHz stereo PCM ring and host media stream |

The media contracts are now specified in [`protocols/media-v1.md`](../../protocols/media-v1.md)
and covered by the host codec tests. Sending every frame through the 4 KiB
terminal ring would work only as a pathological proof and would exercise the
wrong design. The media reflex instead presents the two-slot frame region and
drains PCM into a host window/audio sink (or an operator-selected physical
device later). Overruns are observable drops, never hidden blocking or gate
calls.

First Doom acceptance should therefore require:

1. the unmodified game loop runs as the hart-3 application;
2. input, time, pixels, and immutable WAD bytes are its only world contracts;
3. the NIC/terminal cargo can be removed without changing the Doom port;
4. no gate command is needed per frame;
5. the gate can freeze and recover the complete running state;
6. no proprietary WAD is committed—the operator supplies game data separately.

That acceptance path is now runnable in QEMU. Build the freestanding cargo
with `tools/build_doom.py`, then launch:

```sh
./pos world doom --iwad /path/to/freedoom1.wad
```

The default presentation is an operator-side ANSI renderer (80×50 grayscale)
with keyboard forwarding; captured signed 16-bit PCM is written to
`doom-audio.pcm` on exit. `--smoke-seconds N` runs the same world headlessly for
acceptance and records frame/audio sequence evidence. The renderer is a
replaceable host reflex, not a Doom or gate dependency.

Physical host reflexes are opt-in:

```sh
./pos world doom --iwad /path/to/freedoom1.wad \
  --display /dev/fb0 --speaker default
```

`--display` writes scaled RGB pixels through Linux fbdev (16- or 32-bit,
minimum 320×200). `--speaker` streams the bounded PCM ring to ALSA `aplay`.
Both devices are opened by the operator-side reflex, never by Doom or the
gate; unsupported devices fail explicitly. On systems without fbdev/ALSA, use
the ANSI/PCM presentation or install a different reflex against `media-v1`.

QEMU's configured RAM and RISC-V CPU are ample for the original engine. The
remaining work is a small platform/runtime port and a real pixel channel, not a
new scheduler, syscall table, filesystem, or conventional kernel.
