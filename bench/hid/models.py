"""Sensor schedules and the byte-level oracle, independent of the RV32 emitter."""

from __future__ import annotations

import random
from collections import Counter
from itertools import pairwise

from bench.hid.firmware import (
    BUTTON,
    CONF,
    CONTACT,
    COUNT,
    FRAMES,
    ID,
    INPUT,
    STRIDE,
    TIME,
    TIP,
    X,
    Y,
)
from bench.hid.transfer import Report

TRAIN = ("pad", "mouse", "stick")
SWITCH = ("rapid", "held")
CHALLENGES = ("packed", "twin", "silent", "crossed", *SWITCH)
SLOT = (CONF, TIP, ID, X, Y)
TRAILER = (TIME, COUNT, BUTTON)
ROLES = (X, Y, BUTTON)
BLOCK = 12
CALIBRATE = 4 * BLOCK


def generated(domain, index, seed):
    """Training axes are byte-aligned. Challenge fields start off a byte boundary."""
    # Replay the *same* debouncing device under two probing schedules.
    name = f"switch-{index}" if domain in SWITCH else f"{domain}-{index}"
    rng = random.Random(f"{seed}/{name}/layout")
    relative = domain == "mouse"
    if domain == "pad":
        tags = [*SLOT, *TRAILER]
    elif relative:
        tags = [BUTTON, BUTTON + 1, BUTTON + 2, X, Y]
    elif domain == "stick":
        tags = [X, Y, BUTTON, BUTTON + 1, BUTTON + 2]
    elif domain in CHALLENGES:
        tags = [*SLOT, *TRAILER, BUTTON + 1]
        rng.shuffle(tags)
    else:
        raise ValueError(domain)
    signals = []
    pos = 8
    for tag in tags:
        if domain in CHALLENGES:
            pos += rng.randint(1, 5)
        elif tag in (X, Y, TIME):
            pos = ((pos + 7) // 8) * 8
        lo, hi, width = 0, 1, 1
        if tag in (X, Y):
            if relative:
                width = rng.randint(6, 16)
                hi = 2 ** (width - 1) - 1
                lo = -hi
            else:
                width = rng.randint(11, 16)
                hi = rng.randint(2 ** (width - 1), 2**width - 1)
        elif tag == TIME:
            width, hi = 16, 65535
        elif tag in (ID, COUNT):
            width = rng.randint(3, 6)
            hi = 2**width - 1
        signals.append((pos, width, lo, hi, int(lo < 0)))
        pos += width
    return Report(
        name, domain, rng.randint(1, 255), (pos + 7) // 8, tuple(signals), tuple(tags)
    )


def samples(report, seed):
    """Horizontal, vertical, button, idle, then a mixed check hidden from fitting."""
    rng = random.Random(f"{seed}/{report.device}/motion")
    x, y = rng.randint(20000, 44000), rng.randint(20000, 44000)
    button = 0
    jitter = report.domain in CHALLENGES
    for tick in range(FRAMES):
        phase = tick // BLOCK
        mixed = tick >= CALIBRATE
        if not mixed and report.domain == "crossed" and phase in (0, 1):
            phase = 1 - phase
        speed = rng.choice((-12, -8, -5, 0, 4, 7, 11))
        dx = speed if mixed or phase == 0 else 0
        dy = rng.choice((-11, -6, -4, 0, 3, 6, 10)) if mixed or phase == 1 else 0
        if jitter and rng.random() < 0.08:
            dx += rng.choice((-1, 1))
            dy += rng.choice((-1, 1))
        x = min(65535, max(0, x + dx * 64))
        y = min(65535, max(0, y + dy * 64))
        if phase == 2 and report.domain in SWITCH:
            duration = 1 if report.domain == "rapid" else 3
            button = int(tick // duration % 2 == 0)
        elif (mixed or phase == 2 and report.domain != "silent") and rng.random() < 0.7:
            button ^= 1
        mirror = int(button and not mixed and report.domain == "twin")
        v = [x, y, 1, 1, 1] + [0] * 20 + [button, mirror, 0, 1, dx, dy, 0]
        yield INPUT.pack(*v)


def expected(report, tick, values):
    """Pack as one little-endian integer, without the guest's word boundaries."""
    counts = Counter()
    bits = report.number
    for (start, width, lo, hi, relative), tag in zip(
        report.signals, report.labels, strict=True
    ):
        slot = counts[tag]
        counts[tag] += 1
        if tag == TIME:
            value = (tick + 1) * (report.number + 1)
        elif tag == COUNT:
            value = values[28]
        elif tag in (BUTTON, BUTTON + 1, BUTTON + 2):
            value = values[25 + tag - BUTTON]
        elif relative:
            value = values[29 if tag == X else 30]
        else:
            value = values[5 * slot + CONTACT.index(tag)]
            if tag in (X, Y):
                value = (hi + 1) * value // 65536
        if not lo <= value <= hi:
            raise ValueError("Reference sample outside advertised range")
        bits |= (value % (2**width)) << start
    return bits.to_bytes(report.size, "little").ljust(STRIDE, b"\0")


def check(report, raw, packet, *, debounce=False):
    if len(raw) != FRAMES * INPUT.size or len(packet) != FRAMES * STRIDE:
        raise ValueError("Incomplete sample series")
    previous = stable = 0
    future = []
    for i, values in enumerate(INPUT.iter_unpack(raw)):
        if debounce:
            if previous == values[25]:
                stable = previous
            previous = values[25]
            values = (*values[:25], stable, *values[26:])
        if packet[i * STRIDE : (i + 1) * STRIDE] != expected(report, i, values):
            raise ValueError(f"Firmware mismatch at {report.device} sample {i}")
        if i >= CALIBRATE:
            # The scoring target comes from the stimulus, never from a
            # second read of the predicted offsets in the output packet.
            for axis, tag in enumerate((X, Y)):
                _, width, _, high, relative = report.signals[report.labels.index(tag)]
                future.append(
                    values[29 + axis] % (1 << width)
                    if relative
                    else values[axis] * (high + 1) // 65536
                )
            future.append(values[25])
    return tuple(future)


def observations(signals, packet):
    """Only scalar boundaries and the initial 48 reports reach the classifier."""
    if len(packet) != CALIBRATE * STRIDE:
        raise ValueError("Expected only calibration frames")
    values = [
        int.from_bytes(packet[i : i + STRIDE], "little")
        for i in range(0, len(packet), STRIDE)
    ]
    changes = [a ^ b for a, b in pairwise(values)]
    for start, width, *_ in signals:
        mask = ((1 << width) - 1) << start
        yield tuple(
            sum(bool(v & mask) for v in changes[j : j + BLOCK - 1])
            for j in range(0, CALIBRATE, BLOCK)
        )
