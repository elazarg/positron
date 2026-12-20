"""Independently check the notebook pixels. Retain no typed bytes or images."""

import asyncio
import time

from bench.cockpit_focus import BLUE, GREEN
from bench.cockpit_witness import DIM, HEADER, PANEL, PITCH, WHITE, reader

WORKERS = ("WORKER  A  /  FORWARD", "WORKER  B  /  BACKWARD")


def layout(text):
    lines = [""]
    for ch in text:
        if ch != "\n":
            lines[-1] += ch
        if ch == "\n" or len(lines[-1]) == 30:
            lines.append("")
    if len(lines) > 5:
        raise ValueError("Text outside the note page")
    return lines


def caret(ppm, lines):
    """Check all five full strips, including the erased previous cursor."""
    for row in range(5):
        start = len(HEADER) + (40 + 2 * (147 + 33 * row)) * PITCH + 6 * 49
        expected = PANEL * 1080
        if row == len(lines) - 1:
            x = 36 * len(lines[-1])
            expected = PANEL * x + GREEN * 30 + PANEL * (1080 - x - 30)
        for offset in range(start, start + 4 * PITCH, PITCH):
            if ppm[offset : offset + len(expected)] != expected:
                return False
    return True


def inspect(ppm, text, worker, now, next_step):
    """Require one complete, coherent frame, including the pinned CPU sample."""
    read = reader(ppm)
    lines = layout(text)
    rows = [read(49, 124 + row * 33, 30, WHITE, 3) for row in range(5)]
    age = read(497, 464, 10, WHITE)
    value = read(454, 421, 10, WHITE)
    return {
        "note": read(29, 68, 4, WHITE, 2) == "NOTE",
        "text": rows == [s.rstrip(" ") for s in lines] + [""] * (5 - len(lines)),
        "caret": caret(ppm, lines),
        "length": read(511, 299, 3, WHITE) == f"{len(text):3d}",
        "worker": read(439, 72, 25, BLUE) == WORKERS[worker],
        "now": read(660, 85, 22, WHITE, 2) == now,
        "next": read(660, 178, 22, WHITE, 2) == next_step,
        "pin": read(454, 406, 1, GREEN) == "2",
        "graph": bool(
            read(454, 464, 5, DIM) == "AGE"
            and age
            and age.strip().isdigit()
            and int(age) < 2000
            and value
            and value.strip().isdigit()
            and int(value) > 0
        ),
    }


async def observe(capture, text, worker, now, next_step):
    end = time.monotonic() + 2
    while True:
        shot = capture()
        result = inspect(shot, text, worker, now, next_step)
        missed = [key for key, ok in result.items() if not ok]
        if not missed:
            return shot
        if time.monotonic() >= end:
            raise ValueError(f"Frame mismatch after {len(text)} bytes: {missed}")
        await asyncio.sleep(0.025)
