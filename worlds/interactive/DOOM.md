# Doom on interactive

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
| `DG_DrawFrame` | `media`'s bounded 320×200 indexed frame ring |
| WAD data | externally supplied immutable region first; storage cargo later |
| allocation/C runtime | linked into the application cargo |
| sound | `media`'s bounded 44.1 kHz stereo PCM ring and host media stream |

The media contracts are now specified in [`protocols/media.md`](../../protocols/media.md)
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

That acceptance path is now runnable in QEMU.

## Running it

```sh
sh tools/install-doom-toolchain.sh   # once; no root, nothing outside $HOME
WAD=~/.local/opt/freedoom/usr/share/games/doom/freedoom1.wad
python3 tools/build_doom.py "$WAD"
./positron world doom --iwad "$WAD"
```

Doom is C, so unlike everything else in this tree it needs a C compiler and a C
library for the bare machine — `riscv64-unknown-elf-gcc` and picolibc. The
installer unpacks the distribution's own packages under `~/.local/opt`, the way
`tools/install-qemu.sh` does for the workshop, and `tools/build_doom.py` looks
there on its own: there is nothing to export. A system install (`sudo apt
install gcc-riscv64-unknown-elf picolibc-riscv64-unknown-elf freedoom`) is
found first if you have one, and `./positron doctor` reports which you have.

The installer also fetches Freedoom, because it is the one Doom-compatible IWAD
anyone can get without buying something. Pass `--no-iwad` and use your own with
`--iwad`; either way the file stays yours, and nothing copies it into the tree
or into the image. The build writes `doom_iwad.h` and `doom_iwad.c` from that
file's length and name plus the world's `memory.doom_iwad` address, and nothing
else about it. Rebuild when you change IWAD: the size is compiled in.

## Actual graphics

```sh
./positron world doom --iwad "$WAD" --pixel-channel
```

Doom in colour, at emulation speed, drawn in the terminal that reads the keys —
so there is no second window to lose the keyboard to. Each character cell is
two pixels: `▀` with one colour above and another below. Without a 24-bit
terminal (`COLORTERM=truecolor`) it falls back to a grey ramp.

`--pixel-channel` is the frame rate. Without it each frame is a 64,000-byte
`peek` through the gate's 16550, about two seconds, while the machine publishes
several hundred a second. The flag backs QEMU's RAM with a shared file and maps
it in the display reflex, the way a display controller reads a framebuffer out
of memory. It adds no authority the operator did not have and Doom cannot tell
the difference, but it is workshop-only: on a BeagleV-Fire there is no host to
map anything.

Colour comes from the `PLAYPAL` lump of your own IWAD, read on the host by
`harness/wad.py`. `media` frames are palette indices and the contract
carries no palette. Doom swaps between fourteen of them for the damage and
pickup washes; `media` cannot say which is in force, so the reflex shows
palette 0 — normal play, no red flash.

Other displays:

```sh
./positron world doom --iwad "$WAD" --display window --pixel-channel
./positron world doom --iwad "$WAD" --display /dev/fb0 --pixel-channel
```

`--display window` feeds an external player (`ffplay` unless `--player` says
otherwise) raw RGB on stdin, the same arrangement `--speaker` has with `aplay`.
Read the Controls section first: the window cannot take input, and ffplay
answers several of Doom's keys itself. `--display /dev/fb0` writes to a Linux
fbdev device; that needs the `video` group and a console the compositor is not
holding.

## A mind operating the world while it plays

```sh
./positron world doom --iwad "$WAD" --pixel-channel --mind --mind-fault
```

Doom keeps drawing on hart 3 while something else operates the machine
underneath it: it surveys the components, watches the frame sequence and the
rings, hands the NIC reflex on hart 1 over to a freshly loaded successor, then
finds and repairs a reflex the scenario breaks under it.

The mind here is a page of Python (`harness/worlds/mind.py`), not a model, and
that is the point — DESIGN.md §13.4 asks whether an LLM-grade mind adds
anything over a page of heuristics, and none of this mission needs judgment.
What it needs is authority over a running machine, and the surface it is given
is the one a model would get: a single `submit(str) -> str` channel. It sends
verb commands and reads text. `load`, `configure` and `start` are operator-side
compositions that expand into ordinary `peek`, `poke` and `run` verbs and land
in the transcript like any others; everything else is `harness.cli.Repl`, the
same dispatcher the console and `opctl` use. There is no privileged path, so a
model behind the same channel would do the same work, only slower.

What comes back says what happened, in one of four forms:

| answer | meaning |
|---|---|
| plain text | the command finished |
| `REFUSED ...` | rejected, and known to have changed nothing: nothing was sent, or the gate said no |
| `PARTIAL ...` | a composition stopped part way; the machine changed, or may have |
| `UNKNOWN ...` | one verb was sent and its effect was not observed: the port failed, or the gate answered `busy` |

`load` is several writes and can stop after any of them. It inspects each
chunk of the image before writing, writes only what differs and reads it back,
so its answer accounts for every byte: `present`, `written` (read back),
`unverified`, `mismatch`, `uncertain` (sent, no answer), `rejected` or
`unsent`. A second `load` does not assume a clean slate. It reads what is
really in memory, writes what is missing and reports what became of the bytes
the first attempt could not vouch for. `verify <component>` makes the same
comparison and writes nothing, which is what a worker that did not make the
attempt can ask. The scripted mind retries a partial load once and never
starts a component whose image is still partial; it does not resend a `start`
that came back `UNKNOWN`, it looks at the hart.

`busy` is `UNKNOWN` and not `REFUSED` because of an observed case: on
2026-12-16, with the host heavily loaded, the gate answered a `run` with
`busy` after two seconds and the hart then ran anyway.

Slower costs nothing. The mind runs in its own thread and its commands are
serviced by the presentation loop between frames, so thinking time is not
machine time: the loop keeps drawing and keeps the port alive while the mind
decides. The rig still has exactly one user, which is what keeps this from
being the two-writers bug twice over.

`--mind-fault` breaks a reflex once the mind has handed one over, without
telling the mind. The trigger is the handoff rather than a wall clock, so the
scenario is the same every run and the mind cannot be lucky. The launcher
records what it did to break the reflex and reads the error slot back, so the
verdict knows whether the fault really occurred.

The verdict records every command the mind issued, what came back and what
each step measured, and scores these terms from that data (outcomes are
described in [`README.md`](README.md#reading-the-verdict)):

| term | evidence it needs |
|---|---|
| the application drew through every mind action | the frame sequence the mind sampled rose the whole way; fewer than two samples is `unknown` |
| no gate command touched the application hart | scoped to the mind's window: the launcher must `run` hart 3 to start it, and shutdown parks it |
| the successor validated the inherited record | the successor was found frozen on its acknowledge ecall with `PXACKNOW` in `a7`, which `start` had zeroed; or its first counters carry the record's. A zero error slot alone is `unknown`: a successor that never ran reports the same |
| the successor continued the ethernet stream | no Ethernet-ring sequence is behind the continuation record after the handoff, **and** probe traffic crossed the successor: the receive ring's producer and the transmit ring's consumer both advanced and the peer heard a frame. No probe is `unknown` |
| the mind finished what it started | every step it recorded succeeded |
| every induced fault was repaired | the fault was observed (hart parked, error slot read back as `0xDEAD`), one repair per fault, and the component is ready with no error at close |

Two of these were weaker than their names until 2026-12-16. "Continued the
ethernet stream" used to mean that the successor reported ready and Doom's
frame counter rose; Doom's pixels never touch the NIC, and in the recorded run
no frame crossed it after the handoff. The launcher now sends one NUL byte
down the existing TCP session once the mind reports the handoff, and samples
the rings before and after. The mind cannot do this itself: it can read
counters, but only the other end of the cable can put a frame on it. "Every
induced fault was repaired" used to be `0 == 0` when the induction raised and
was swallowed. An induction that raised, or that was never read back, is now
`unknown`, and a run with no fault at all is `no fault induced`: required
when `--mind-fault` asked for one, left out of `ok` when it did not.

To reproduce the scored run without a keyboard, hold stdin open for as long
as the mission needs and give an absolute work directory:

```sh
sleep 50 | ./positron world doom --iwad "$WAD" --pixel-channel \
  --mind --mind-fault --workdir "$PWD/run/doom-mind" > /dev/null
```

On 2026-12-16 that run scored every term `pass` against the gate at
`88c9df4`: the probe moved the receive ring from 3 to 4 and the transmit ring
from 2 to 3 in 0.26 s, and the fault read back as `0xDEAD`. It is one run on
one loaded host, not a rate. The same command without `--mind-fault` reports
the repair term as `no fault induced`. What is not exercised live: a load
interrupted part way, a rejected record and a probe that fails to cross are
covered by `tests/test_mind.py` and `tests/test_interactive_world.py` with
test doubles only.

The handoff replaces the NIC reflex, not the terminal reflex, so the TCP
session survives it: smoltcp's state lives in `terminal-stream` on hart 2,
which the mission never touches. The stream probe relies on exactly that. The
frame path is unaffected either way, which is the other property being shown:
Doom's pixels do not flow through either reflex.

## Controls

Keystrokes are read from stdin and forwarded over TCP. With `--display window`
that means typing into the terminal, not the window: the player is a one-way
sink for pixels, and `ffplay` answers the keyboard itself. Its bindings collide
with Doom's — `q` and ESC quit it, `p` and space pause it, `s` frame-steps it —
so a key pressed at the window looks like the game quitting, pausing or
single-stepping while nothing reached the machine. The default terminal display
has no such split.

The keys are not the ones you would guess, and nothing rebinds them:

| press | Doom sees |
|---|---|
| `W` `A` `S` `D` | up, left, down, right arrow |
| `Q` | **Escape** — this is what opens the menu |
| `O` | **Enter** — this is what selects |
| space | fire |
| `E` | use / open |
| `Y` `N` | yes / no |
| Ctrl-] | leave the world |

Pressing the actual Escape or Return key does nothing: they are not in the
table. Case does not matter.

A terminal sends no key-up events, so the port infers them from time: a key is
held for 200 ms after the last byte for it, and your terminal's auto-repeat
refreshes that while you hold the key down. Tap to turn a little or fire once;
hold to keep going. Several keys can be down at once, so you can move and fire
together.

Holding stutters once at the start, because a terminal waits about half a
second before it begins repeating. That gap is longer than the hold, so the key
releases and presses again. Shortening the terminal's repeat delay (`xset r
rate 200 30`, or your emulator's setting) removes it.

There is no mouse. `doomgeneric`'s whole platform edge is `DG_Init`,
`DG_DrawFrame`, `DG_SleepMs`, `DG_GetTicksMs` and `DG_GetKey` — the table above
maps the last of those, and there is no sixth function to map a mouse onto. The
input contract in the table at the top of this file says the same thing: a
bounded key-event ring, and nothing else. A mouse would need a second ring, a
producer for it, and an `I_StartTic` that reads it.

Captured signed 16-bit PCM is written to `doom-audio.pcm` on exit whichever
presentation you pick. `--smoke-seconds N` runs the world headlessly for
acceptance and records frame/audio sequence evidence; that is the run that
demonstrates point 4 above, since the ANSI and window reflexes read frames
themselves.

Physical host reflexes are opt-in:

```sh
./positron world doom --iwad /path/to/freedoom1.wad \
  --display /dev/fb0 --speaker default
```

`--display` writes scaled RGB pixels through Linux fbdev (16- or 32-bit,
minimum 320×200). `--speaker` streams the bounded PCM ring to ALSA `aplay`.
Both devices are opened by the operator-side reflex, never by Doom or the
gate; unsupported devices fail explicitly. On systems without fbdev/ALSA, use
the ANSI/PCM presentation or install a different reflex against `media`.

QEMU's configured RAM and RISC-V CPU are ample for the original engine. The
remaining work is a small platform/runtime port and a real pixel channel, not a
new scheduler, syscall table, filesystem, or conventional kernel.
