# Doom operator cargo

This directory documents the first real Doom image used by POSITRON. The
engine sources are vendored under `third_party/rvdoom/doom` with their GPL
license. They are built as freestanding RISC-V cargo by the operator's Doom
builder, not linked into the gate.

The IWAD is never embedded in the executable. Before installation the operator
places an IWAD (the acceptance run uses Freedoom) at the immutable region
declared by the world and sets `DOOM_SIZE` to its byte length. The engine's WAD
reader then reads that region directly.

The platform edge publishes indexed 320×200 frames to `media-v1`, consumes the
existing bounded keyboard ring, and emits bounded PCM effects/music through
the audio ring. Save/config files are intentionally unavailable until an
operator chooses storage cargo.

The builder is deliberately separate from `tools/build.py` until the C
toolchain is made a pinned operator dependency; see `tools/build_doom.py`.
