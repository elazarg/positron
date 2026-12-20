"""Independently check the notebook pixels. Retain no typed bytes or images."""

import asyncio
from hashlib import sha256
import json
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


def _caret_hash(ppm=None, lines=None):
    """Hash all five full strips, including the erased previous cursor."""
    digest = sha256()
    for row in range(5):
        start = len(HEADER) + (40 + 2 * (147 + 33 * row)) * PITCH + 6 * 49
        expected = PANEL * 1080
        if lines is not None and row == len(lines) - 1:
            x = 36 * len(lines[-1])
            expected = PANEL * x + GREEN * 30 + PANEL * (1080 - x - 30)
        for offset in range(start, start + 4 * PITCH, PITCH):
            digest.update(expected if ppm is None else ppm[offset : offset + len(expected)])
    return digest.hexdigest()


def _lines_hash(rows):
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def sample(ppm):
    """Read the pixels without knowing the expected script or note."""
    read = reader(ppm)
    rows = [read(49, 124 + row * 33, 30, WHITE, 3) for row in range(5)]
    return {
        "note": read(29, 68, 4, WHITE, 2),
        "text": _lines_hash(rows),
        "caret": _caret_hash(ppm=ppm),
        "length": read(511, 299, 3, WHITE),
        "worker": read(439, 72, 25, BLUE),
        "now": read(660, 85, 22, WHITE, 2),
        "next": read(660, 178, 22, WHITE, 2),
        "pin": read(454, 406, 1, GREEN),
        "label": read(454, 464, 5, DIM),
        "age": read(497, 464, 10, WHITE),
        "value": read(454, 421, 10, WHITE),
    }


def expected(text, worker, now, next_step):
    lines = layout(text)
    return {
        "note": "NOTE",
        "text": _lines_hash([s.rstrip(" ") for s in lines] + [""] * (5 - len(lines))),
        "caret": _caret_hash(lines=lines),
        "length": f"{len(text):3d}",
        "worker": WORKERS[worker],
        "now": now,
        "next": next_step,
        "pin": "2",
        "label": "AGE",
    }


def compare(observed, text, worker, now, next_step):
    wanted = expected(text, worker, now, next_step)
    age, value = observed.get("age"), observed.get("value")
    graph = all(isinstance(s, str) and len(s) <= 10 and s.isascii()
                and s.strip().isdigit() for s in (age, value))
    return {
        **{k: observed.get(k) == v for k, v in wanted.items()},
        "graph": graph and int(age) < 2000 and int(value) > 0,
    }


def inspect(ppm, text, worker, now, next_step):
    """Require one complete, coherent frame, including the pinned CPU sample."""
    return compare(sample(ppm), text, worker, now, next_step)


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
