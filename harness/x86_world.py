"""The interactive world of the hosted x86 rehearsal: its law, its screen and its messages.

The world is what the keyboard gate image already shows. One person sits at
the virtual machine. They press one key of the number row. The key is the
first digit of an operator code, so the gate holds it in its own entry field
and draws it. A worker on the other computer supplies the rest of the code,
which depends on the state of the world. The gate checks the code, runs the
command in ring 3 and draws the new VALUE and NEXT.

    VALUE = 4 * distance + gear          gear is 0..3

    key  move     command the worker must complete it with
    1    reset    set  gear                      distance becomes 0
    2    drive    add  4 * (gear + 1)            distance grows by gear + 1
    3    shift    xor  gear ^ ((gear + 1) & 3)   next gear, wrapping
    4    bump     fault                          VALUE unchanged
    5    wait     spin                           VALUE unchanged
    6    park     park                           the world ends
    7    tune     load BOOST                     VALUE unchanged
    8    boost    run                            needs a resident program
    0 9           no meaning: the entry is void

`step` is the reference an observer uses. It is written as arithmetic on
VALUE. The worker's rules in `harness/x86_worker.py` are written apart from
it, as operand programs, so a test can compare the two.

Nothing here does I/O. `read_entry` and `read_console` parse a screenshot.
"""
from __future__ import annotations

import re

from harness import x86_boot, x86_program as program
from harness.x86_operator import ARITHMETIC, OPS, STATES, USER_ERRORS, action, code

BOOST = "x x 3 and 1 add 40 mul add"   # distance grows by 10 * (gear + 1)
MOVES = {"1": "reset", "2": "drive", "3": "shift", "4": "bump", "5": "wait", "6": "park",
         "7": "tune", "8": "boost"}
KEYS = "0123456789"
START = 43                              # the value every boot begins with: gear 3, distance 10


def step(value, resident, key):
    """What one key must do to the world, or None when the key has no meaning in this state.

    Returns the command, the new VALUE and the program resident afterwards.
    `resident` is the program text now installed, or None.
    """
    if type(value) is not int or not 0 <= value <= program.MASK or key not in KEYS or len(key) != 1:
        raise ValueError("Expected a 64-bit value and one key")
    gear = value & 3
    if key == "1":
        return dict(command=f"set {gear}", value=gear, resident=resident)
    if key == "2":
        return dict(command=f"add {4 * (gear + 1)}", value=(value + 4 * (gear + 1)) & program.MASK,
                    resident=resident)
    if key == "3":
        mask = gear ^ ((gear + 1) & 3)
        return dict(command=f"xor {mask}", value=value ^ mask, resident=resident)
    if key in "456":
        return dict(command=OPS[int(key)], value=value, resident=resident)
    if key == "7":
        return dict(command="load " + BOOST, value=value, resident=BOOST)
    if key == "8" and resident:
        return dict(command="run", value=program.evaluate(resident, value), resident=resident)
    return None


def key_of(command):
    """The key a command answers: the first digit of every code for it."""
    return str(action(command)[0])


def describe(value):
    return dict(gear=value & 3, distance=value >> 2)


# ---------------------------------------------------------------------------
# The screen. `bench.x86_link.read_screen` reads identity, value, operation and
# status. The entry field is read here, because in this world it is the input
# queue: the keys the gate holds and has not yet accepted or rejected.

_WHITE, _DIM = bytes.fromhex("eff7ff"), bytes.fromhex("91aabf")


def read_entry(ppm):
    """The digits in the gate's entry field, oldest first. Raises ValueError when unreadable.

    Up to eight digits are drawn large in two groups. Nine or more are drawn
    small on a grid, sixteen to a row.
    """
    header = re.match(rb"P6\n(\d+) (\d+)\n255\n", ppm)
    if not header:
        raise ValueError("Unexpected framebuffer")
    w, h = map(int, header.groups())
    data = memoryview(ppm)[header.end():]
    k = min(w // 512, h // 360)
    if k < 1 or len(data) != 3 * w * h:
        raise ValueError("Invalid frame size")
    width = min(w // k - 32, 656)
    x0, y0 = (w - width * k) // 2, (h - min(h // k - 32, 416) * k) // 2

    def glyph(x, y, scale, color=_WHITE):
        rows = []
        for r in range(7):
            row = 0
            for c in range(5):
                i = ((y0 + k * (y + scale * r)) * w + x0 + k * (x + scale * c)) * 3
                row = (row << 1) | (data[i:i + 3] == color)
            rows.append(row)
        return x86_boot.GLYPHS.get(tuple(rows), "?" if any(rows) else " ")

    # The gate labels the field OPERATOR CODE or RETRY CODE only in the large layout.
    if glyph(0, 210, 2, _DIM) in "OR":
        digits = "".join(glyph(24 * i + (24 if i >= 4 else 0), 233, 4) for i in range(8)).rstrip()
        if digits and not digits.isdecimal():
            raise ValueError(f"Unreadable entry {digits!r}")
        return digits
    digits = "".join(glyph((i % 16) * 12 + (i % 16) // 4 * 10, 210 + (i // 16) * 16, 2)
                     for i in range(8 + 2 * program.LIMIT)).rstrip()
    if not digits.isdecimal() or len(digits) < 9:
        raise ValueError(f"Unreadable entry {digits!r}")
    return digits


def read_console(ppm):
    """Everything the gate's screen says: `read_screen` plus the entry digits."""
    from bench.x86_link import read_screen   # the one existing reader of this screen
    screen = read_screen(ppm)
    screen["entry"] = "" if screen["exit"] else read_entry(ppm)
    return screen


CORE = ("session", "next", "value", "last", "state")


def core(screen):
    """The part of a screen or an observation that names the state of the gate."""
    return {name: screen[name] for name in CORE}


# ---------------------------------------------------------------------------
# Messages between the relay and the worker. All are JSON objects.

RESIDENT = ("none", "known", "unknown")


def check_observation(obs):
    """Validate what a relay says the virtual machine shows.

    `input` is the one key the gate is holding, or None. `resident` says
    whether the relay knows the installed program: the keyboard image never
    displays it, so the text comes from the relay's records.
    """
    if (not isinstance(obs, dict)
            or set(obs) - {"program"} != {*CORE, "input", "resident"}
            or not isinstance(obs["session"], str) or type(obs["next"]) is not int
            or type(obs["value"]) is not int or not 0 <= obs["value"] <= program.MASK
            or obs["last"] not in OPS or obs["state"] not in STATES or obs["resident"] not in RESIDENT
            or (obs["state"] in USER_ERRORS and (obs["last"] not in ARITHMETIC or not 2 <= obs["next"] <= 10000))
            or (obs["input"] is not None and (not isinstance(obs["input"], str) or len(obs["input"]) != 1
                                              or obs["input"] not in KEYS))
            or ("program" in obs) != (obs["resident"] == "known")):
        raise ValueError("Invalid observation")
    code(obs["session"], min(obs["next"], 9999), "park")
    if "program" in obs:
        program.evaluate(obs["program"], 0)
    return obs


def decision(obs, command=None):
    """The worker's answer to one observation. No command means the pending key is void."""
    answer = dict(session=obs["session"], next=obs["next"], input=obs["input"])
    if command is None:
        if obs["input"] is None:
            raise ValueError("Nothing to void")
        return dict(answer, void=True)
    if obs["input"] is not None and key_of(command) != obs["input"]:
        raise ValueError("The command does not complete the pending key")
    return dict(answer, command=command)
