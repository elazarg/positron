"""Validate terminal transcripts and recompute each decision with the shipped rule."""

import json
import struct
import subprocess
import tempfile
from pathlib import Path

from .wire import CUES, LIMIT, LINKS, SOURCES, check

HERE = Path(__file__).resolve().parent
WHY = (
    "none",
    "silent",
    "too short",
    "unclear axes",
    "wrong direction",
    "unclear button",
    "source or format changed",
    "report limit",
    "unresolved sweep",
)
ACCESS = (
    "opened",
    "unavailable",
    "multiple matches",
    "partial scan",
    "could not start",
    "waiting for plug",
)


def verify(commands):
    with tempfile.TemporaryDirectory() as temp:
        exe = Path(temp) / "replay"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                HERE / "replay.c",
                HERE / "learn.c",
                HERE / "layout.c",
                "-o",
                exe,
            ],
            check=True,
        )
        run = subprocess.run(
            [exe], input=commands, stdout=subprocess.PIPE, timeout=10, check=False
        )
        check(not run.returncode, "Replayed decisions disagree with the trace")
        return json.loads(run.stdout)


def parse(data, cue, *, reports=False, final=True):
    """Decode a gap-free prefix. Only a terminal observation can verify a verdict."""
    check(20 <= len(data) <= LIMIT, "Unexpected transcript size")
    pos = 0

    def take(n):
        nonlocal pos
        pos += n
        check(pos <= len(data), "Truncated record")
        return data[pos - n : pos]

    def number(n=1):
        return int.from_bytes(take(n), "little")

    def text():
        length = data.find(b"\0", pos) - pos
        check(0 <= length <= 32, "Missing label")
        value = take(length + 1)[:-1]
        check(all(32 <= b < 127 for b in value), "Invalid label")
        return value.decode("ascii")

    def status():
        return {
            "efi": f"{number(8):016X}",
            "detail": number(4),
            "operation": text(),
            "owner": text(),
        }

    selection = number()
    source = selection & 63
    check(selection < 192 and (source or not selection), "Unexpected selector")
    check(source < len(SOURCES), "Unknown source")
    result = {
        "source": SOURCES[source],
        "selected_by": ("keyboard", "Bluetooth", "USB")[selection >> 6],
        "hid": number(2),
        "i2c": number(2),
        "found": {name: number(2) for name in SOURCES[1:]},
        "partial": bool(number()),
        "services": dict(zip(LINKS, take(len(LINKS)), strict=True)),
    }
    if not source:
        check(not final and cue == 10 and pos == len(data), "Invalid menu")
        result.update(access="inventory", replay="awaiting selection")
        return result
    denied = number()
    check(denied < len(ACCESS), "Unexpected access status")
    result.update(access=ACCESS[denied], reply=status())
    if denied == 5:
        check(
            source == 2
            and not result["found"][SOURCES[2]]
            and not final
            and cue == 10
            and pos == len(data)
            and result["reply"]["operation"] == "WAIT FOR PLUG",
            "Invalid plug request",
        )
        result["replay"] = "waiting for one USB mouse"
        return result
    if denied:
        check(
            final and pos == len(data) and cue == 10, "Unexpected events after refusal"
        )
        result["replay"] = "no assignment attempted"
        return result
    packet, count, identity = header = take(3)
    check(
        (header == bytes(3)) if source == 2 else (0 < count <= 80 and 0 < packet <= 64),
        "Unexpected layout",
    )
    fields = take(3 * count)
    adaptive = data[pos : pos + 1] == b"\xf1"
    if adaptive:
        take(1)
    commands = bytearray([int(adaptive)]) + header + fields
    result.update(
        report_id=identity,
        decisions=[],
        candidates=[
            [bit, flags & 31, bool(flags & 32), bool(flags & 64)]
            for bit, flags in struct.iter_unpack("<HB", fields)
        ],
    )
    last = None
    if reports:
        result["reports"] = []
    stage = 0
    seen = 0
    while pos < len(data):
        if stage in (8, 9) and data[pos] == 0xF0:
            check(final and seen and len(data) - pos == 37, "Invalid timing footer")
            rate, work, worst, fastest, choose = struct.unpack("<I4Q", take(37)[1:])
            check(
                100000 <= rate <= 10000000 and 0 < worst <= work <= worst * seen,
                "Inconsistent timing",
            )
            result["timing"] = {
                "ticks_per_ms": rate,
                "feed_ticks": work,
                "max_feed_ticks": worst,
                "min_delivery_ticks": fastest or None,
                "max_advance_ticks": choose,
                "mean_feed_us": round(1000 * work / (seen * rate), 3),
                "max_feed_us": round(1000 * worst / rate, 3),
                "min_delivery_us": round(1000 * fastest / rate, 3) if fastest else None,
                "max_advance_us": round(1000 * choose / rate, 3),
            }
            break
        check(stage not in (8, 9), "Events after verdict")
        op = number()
        commands.append(128 if op in (131, 132) else op)
        if 1 <= op <= 64:
            body = take(op)
            commands += body
            last = body.hex()
            seen += 1
            if reports:
                result["reports"].append({"cue": CUES[stage], "bytes": body.hex()})
            continue
        check(op in (128, 129, 130, 131, 132), "Unexpected trial event")
        check(stage < 11 or op < 131, "Probe requires local input")
        state = take(12)
        commands += state
        after, reason, x, xsign, y, ysign, button, extra, total = struct.unpack(
            "<8BI", state
        )
        check(
            (after <= 9 or (adaptive and after in (11, 12)))
            and reason < (len(WHY) if adaptive else 8),
            "Unknown decision",
        )
        extra_state = {}
        if adaptive:
            counts = take(2)
            commands += counts
            extra_state["candidates"] = list(counts)
        check(total <= seen <= total + 1, "Report count mismatch")
        result["decisions"].append(
            {
                "cue": CUES[stage],
                "cause": ("keyboard", "report", "source lost", "USB", "Bluetooth")[
                    op - 128
                ],
                "next": CUES[after],
                **extra_state,
                "reason": WHY[reason],
                "choice": {
                    "x": x - 1,
                    "x_sign": xsign - 1,
                    "y": y - 1,
                    "y_sign": ysign - 1,
                    "button": button - 1,
                    "extra_cue": bool(extra),
                },
                "total": total,
                "idle": number(4),
                "waiting": number(4),
                "still": number(4),
                "errors": number(4),
                "reply": status(),
            }
        )
        stage = after
    result["last_report"] = last
    if not final:
        check(stage == cue and stage not in (8, 9), "Unexpected state before verdict")
        result.update(samples=seen, awaiting=CUES[stage], replay="in progress")
        return result
    check(stage == cue and stage in (8, 9), "Missing final verdict")
    result.update(
        verdict=CUES[stage],
        reason=WHY[reason],
        samples=total,
        fields=verify(commands),
        replay="matched",
    )
    return result


def replay(trial, *, reports=False):
    check(
        trial.latest is not None and trial.latest.done == 1,
        "Trial has no final verdict",
    )
    return parse(trial.contents(), trial.latest.cue, reports=reports)
