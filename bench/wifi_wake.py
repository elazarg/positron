"""Wake the Predator's radio behind translation. One allowed read, one refused.

With --off, turn translation off again instead.
"""

import asyncio
import json
import struct
from pathlib import Path
from unittest.mock import patch

from bench import wifi_board as board
from bench import wifi_guard as guard
from bench.x86_ble import check
from harness import x86_boot

HEADER_SHA = "c8550bda6569008da46eab03b3f2bd76676afd5274a460b4535ba6640a40ff71"
OFF_SHA = "d9d17eb9abe147b78984a974d4501d573c4be5077d834fa3c3ddca494de96614"
HEAD = ["stage", "step", "off", "hw", "gp", "status", "reset", "flags"]
TRY = ["ended", "cause", "dma", "channel", "micros", "ram", "fault_status", "fault"]


def attempt(words):
    seen = dict(zip(TRY, words, strict=True))
    fault = seen.pop("fault")
    seen["ended"] = bool(seen["ended"])
    for name in ("cause", "dma", "channel", "ram"):
        seen[name] = f"{seen[name]:08x}"
    if seen["fault_status"] & 2:
        seen["fault"] = {
            "requester": f"{fault & 0xFFFF:04x}",
            "reason": fault >> 16 & 255,
            "access": {2: "write", 3: "read"}.get(fault >> 24 & 3, "unknown"),
            "at_requested_page": bool(fault >> 28 & 1),
        }
    return seen


def decode(raw):
    words = struct.unpack("<32I", raw)
    seen = dict(zip(HEAD, words[:8], strict=True))
    flags = seen.pop("flags")
    for name in ("hw", "gp", "status", "reset"):
        seen[name] = f"{seen[name]:08x}"
    seen["off"] = ("no", "failed", "yes")[seen["off"]]
    seen |= {
        "stop_confirmed": [bool(flags >> i & 1) for i in range(3)],
        "translation": bool(flags & 8),
    }
    if seen["stage"] == 5:
        seen |= {
            "first": attempt(words[8:16]),
            "refused": attempt(words[16:24]),
            "again": attempt(words[24:32]),
        }
    return seen


REFUSAL = {
    "requester": "00a3",
    "reason": 6,
    "access": "read",
    "at_requested_page": True,
}


def confined(seen):
    """The radio read its own page twice and was refused the next one.

    Device RAM does not survive the reset between reads, so the refused
    read is checked against the other page's contents.
    """
    if seen["stage"] != 5:
        return False
    first, refused, again = seen["first"], seen["refused"], seen["again"]
    return (
        first["ended"]
        and first["ram"] == "11111111"
        and "fault" not in first
        and not refused["ended"]
        and refused["ram"] != "22222222"
        and refused.get("fault") == REFUSAL
        and again["ended"]
        and again["ram"] == "33333333"
        and "fault" not in again
    )


async def probe(op, physical, off):
    idle = decode((await op.request(offset=24)).data)
    if off:
        check(
            idle["stage"] in ((3, 4) if physical else (2,))
            and idle["translation"]
            and idle["off"] == "no",
            "Unverified shutdown. Keep translation on and pages reserved.",
        )
        seen = decode((await op.request(offset=26)).data)
        check(
            seen["stage"] == idle["stage"]
            and not seen["step"]
            and seen["off"] == "yes"
            and not seen["translation"],
            f"Shutdown unverified {seen}",
        )
        return seen
    if not physical:
        check(idle["stage"] == 2 and idle["translation"], f"Not adopted {idle}")
        same = decode((await op.request(offset=25)).data)
        check(same == idle, "The guest has no radio to wake")
        return idle
    check(idle["stage"] == 3 and idle["translation"], f"Radio not ready {idle}")
    return decode((await op.request(offset=25)).data)


def program(tmp, off=False, *, prior=None):
    source = Path(__file__)
    return board.template(
        tmp,
        source.with_name("wifi_off.c") if off else source.with_suffix(".c"),
        28 if off else 25,
        OFF_SHA if off else HEADER_SHA,
        prior=prior,
        includes=(source.with_name("wifi_live.h"), source.with_name("wifi_radio.h")),
    )


async def prepare(tmp, op, key, prior):
    """A guest starts with translation off. Run the first program too."""
    source = Path(__file__)
    raw, _ = board.template(
        tmp,
        source.with_name("wifi_guard.c"),
        20,
        guard.HEADER_SHA,
        prior=prior,
        includes=(source.with_name("wifi_live.h"),),
    )
    await board.trial(
        op, board.signed(key, raw), prior, collect=lambda op: guard.watch(op, True)
    )


def status(op):
    line = op.transport.radio.monitor.execute(
        "human-monitor-command", **{"command-line": "xp /1wx 0xfed9001c"}
    )
    return int(line.split()[-1], 16)


async def observe(tmp, op, key, platform, off=False):
    physical = platform == "physical"
    prior = await board.ready(op)
    before = await board.state(op)
    if not physical:
        await prepare(tmp, op, key, prior)
    raw, meta = program(tmp, off, prior=prior)
    seen, times = await board.trial(
        op, board.signed(key, raw), prior, collect=lambda op: probe(op, physical, off)
    )
    check(await board.touch.revision(op) == prior, "Unexpected live state")
    result = {"platform": platform, "build": meta, "radio": seen}
    if off:
        result["turned_off"] = True
        if not physical:
            check(status(op) >> 31 == 0, "Unit still translating")
    else:
        result["confined"] = confined(seen)
    return result | {
        **times,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await board.state(op),
        "retries": op.retries,
    }


async def run(args, experiment=None):
    def chosen(*a):
        return observe(*a, off=args.off)

    experiment = experiment or chosen
    if args.session:
        return await board.run(args, experiment)
    base = x86_boot._argv

    def devices(*a, **kw):
        return base(*a, **kw) + ["-device", "intel-iommu,aw-bits=48,pt=on"]

    with patch.object(x86_boot, "_argv", devices):
        return await board.run(args, experiment)


if __name__ == "__main__":
    p = board.parser(__doc__)
    p.add_argument("--off", action="store_true", help="turn translation off")
    print(json.dumps(asyncio.run(run(p.parse_args())), indent=2))
