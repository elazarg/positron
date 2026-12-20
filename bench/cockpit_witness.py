"""Read the Predator dashboard from a QMP screendump, without a radio reply."""

import re
from functools import cache

from harness.live.font import FONT

HEADER = b"P6\n1920 1080\n255\n"
PITCH = 1920 * 3
PANEL = bytes.fromhex("0a2030")
WHITE = bytes.fromhex("e1f5ff")
DIM = bytes.fromhex("8db0c6")


@cache
def _alphabet(size, ink):
    """Index full RGB cells, including the gutters and every scaled pixel."""
    cells = {}
    for code in range(32, 127):
        start = (code - 32) * 8
        bitmap = b""
        for bits in FONT[start : start + 7]:
            row = b"".join(
                (ink if bits & mask else PANEL) * size for mask in (16, 8, 4, 2, 1, 0)
            )
            bitmap += row * size
        cells[bitmap] = chr(code)
    return cells


def reader(ppm: bytes):
    """Read glyphs from known fields in the test screenshot."""
    if not ppm.startswith(HEADER) or len(ppm) != len(HEADER) + 1080 * PITCH:
        raise ValueError("Expected a complete 1920 by 1080 QMP screendump")

    def read(x, y, n, ink, scale=1):
        # Two physical pixels per logical pixel below a 40-pixel status strip.
        start = len(HEADER) + (40 + 2 * y) * PITCH + 2 * x * 3
        size = 2 * scale
        width = 6 * size * 3
        alphabet = _alphabet(size, ink)
        chars = []
        for _ in range(n):
            cell = b"".join(
                ppm[i : i + width]
                for i in range(start, start + 7 * size * PITCH, PITCH)
            )
            if cell not in alphabet:
                return None
            chars.append(alphabet[cell])
            start += width
        return "".join(chars).rstrip(" ")

    return read


def observe(ppm: bytes, marker: str, *, target="PREDATOR") -> dict:
    """Count exact, complete event messages. Only trust counts with log_visible.

    No log contents, keyboard data or screen header leave this reader.
    """
    if not re.fullmatch(r"HANDOFF [0-9A-F]{6}", marker):
        raise ValueError("Expected HANDOFF followed by six uppercase hex digits")
    read = reader(ppm)
    # A mixed frame during a switch can have a new title and old content.
    title = read(29, 68, 11, WHITE, 2)
    legend = read(39, 346, 6, DIM) == "ACTIVE"
    samples = read(191, 72, 15, DIM) == "LAST 60 SAMPLES"
    view = "unknown"
    if title == target and legend and not samples:
        view = "map"
    if title == "PERFORMANCE" and samples and not legend:
        view = "performance"

    rows = [read(102, 431 + 18 * i, 52, DIM if i else WHITE) for i in range(4)]
    visible = read(29, 396, 9, WHITE, 2) == "EVENT LOG" and None not in rows
    return {
        "log_visible": visible,
        "occurrences": rows.count(marker) if visible else 0,
        "view": view,
    }
