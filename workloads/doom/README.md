# Doom operator cargo

The Doom engine is **not in this repository**, and that is a licensing decision
rather than a size one. POSITRON is MIT; the engine is GPL. Vendoring GPL
sources into an MIT tree does not make the MIT code GPL — but it does make the
boundary something a reader has to reconstruct, and a boundary nobody can see is
one nobody can rely on. So the engine is treated exactly the way the IWAD
already is: **named, pinned, and fetched onto the operator's own machine.**

`tools/build_doom.py` downloads the pin in [`UPSTREAM.json`](UPSTREAM.json),
verifies its SHA-256 before unpacking anything, applies this directory on top,
and builds into `build/doom/`. Nothing it produces is committed.

## What is here, and under which terms

| path | license | why |
|---|---|---|
| `port/positron_sys.c` | **MIT** | Freestanding syscall and stdio stubs for picolibc. Includes no Doom header, derives from no Doom code. |
| `port/positron_world.h` | **MIT** | The world's ring addresses and clock rate. Addresses, not engine code. |
| `patches/positron_sound.c` | **GPL-2.0-or-later** | Includes `i_sound.h`, `w_wad.h`, `z_zone.h` and implements Doom's sound interface — a derivative work of the engine. |
| `patches/0001-positron-port.patch` | **GPL-2.0-or-later** | Modifications to ten upstream files. |

The split is the point. `port/` can be copied into any project under MIT terms.
`patches/` cannot, and does not pretend it can.

Linking `port/positron_sys.c` into the built binary makes **the binary** GPL. It
does not make the file GPL, and it does not reach anything else in this
repository: the gate, the recipes, the other workloads and the harness contain
no GPL code and are never linked against any.

## What the port does

The platform edge publishes indexed 320×200 frames to [`media`](../../protocols/media.md),
consumes the existing bounded keyboard ring, and emits bounded PCM
effects and music through the audio ring. Save and config files are deliberately
unavailable until an operator chooses storage cargo.

The IWAD is never embedded in the executable. The operator places one (the
acceptance run uses Freedoom) at the immutable region the world declares, and
the engine's WAD reader reads that region directly. Upstream's `make iwad`
target, which compiles the whole WAD into a C array, is deliberately unused.

## Why it is not in `./positron build`

It needs a RISC-V C toolchain and picolibc, which are ordinary operator cargo
rather than pinned project dependencies. `./positron doctor` reports on both.
The gate, the recipes and every other workload build with the Rust toolchain
alone, from a clean clone, with no network access.

## Upgrading the pin

Change `commit`, `tarball` and `tarball_sha256` in `UPSTREAM.json`, then
re-generate the patch against the new tree. The build refuses to proceed when
the downloaded bytes do not match the recorded hash — a build that quietly
accepted a different upstream would make every hash downstream of it worthless.
