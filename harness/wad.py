"""Read named lumps out of the operator's IWAD. Host side, read only.

`media-v1` publishes *indexed* pixels: one byte per pixel, and the byte is an
index into a palette the contract does not carry. That is the right split — the
machine should not be shipping 768 bytes of colour table through a frame ring
every time it draws — but it means a display reflex showing real colour has to
get the palette from somewhere.

It gets it from here. The operator already holds the IWAD: they passed its path
to `--iwad`, and the world loaded it into the machine's immutable region. The
same file, read on the host, says what the indices mean. No gate verb, no
protocol change, and nothing new on the machine.

This is a parser for exactly as much of the WAD format as that needs: the
twelve-byte header and the lump directory. It does not know what a level is.
"""

from __future__ import annotations

import struct
from pathlib import Path

HEADER = struct.Struct("<4sii")
ENTRY = struct.Struct("<ii8s")

#: One palette is 256 RGB triples.
PALETTE_BYTES = 256 * 3


class WadError(Exception):
    pass


def lump(path: Path | str, name: str) -> bytes:
    """Return the first lump called `name`, or raise `WadError`.

    Lump names are at most eight characters, upper case, and padded with NULs;
    the comparison here is case-insensitive so callers can write `"playpal"`.
    """
    path = Path(path)
    with path.open("rb") as handle:
        head = handle.read(HEADER.size)
        if len(head) < HEADER.size:
            raise WadError(f"{path}: too short to be a WAD")
        magic, count, directory = HEADER.unpack(head)
        if magic not in (b"IWAD", b"PWAD"):
            raise WadError(f"{path}: not a WAD (magic {magic!r})")
        if count < 0 or directory < 0:
            raise WadError(f"{path}: negative lump count or directory offset")
        handle.seek(directory)
        table = handle.read(count * ENTRY.size)
        if len(table) < count * ENTRY.size:
            raise WadError(f"{path}: lump directory is truncated")
        wanted = name.upper().encode("ascii")
        for index in range(count):
            offset, size, raw = ENTRY.unpack_from(table, index * ENTRY.size)
            if raw.split(b"\0", 1)[0].upper() != wanted:
                continue
            if offset < 0 or size < 0:
                raise WadError(f"{path}: lump {name} has a negative offset or size")
            handle.seek(offset)
            data = handle.read(size)
            if len(data) < size:
                raise WadError(f"{path}: lump {name} is truncated")
            return data
    raise WadError(f"{path}: no lump named {name}")


def playpal(path: Path | str, index: int = 0) -> bytes:
    """Return one 768-byte RGB palette from the WAD's `PLAYPAL`.

    Doom keeps fourteen of them and swaps between them for the damage and
    item-pickup washes. `media-v1` has no channel for saying which is in force,
    so a reflex can only show palette 0 — normal play, without the red flash.
    Adding that channel is a protocol change, not a display fix.
    """
    data = lump(path, "PLAYPAL")
    start = index * PALETTE_BYTES
    if len(data) < start + PALETTE_BYTES:
        raise WadError(
            f"PLAYPAL holds {len(data) // PALETTE_BYTES} palettes; no index {index}"
        )
    return data[start : start + PALETTE_BYTES]
