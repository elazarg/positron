"""Snapshot USB root port state on the measured station without any port writes."""

import argparse
import asyncio
import json
import struct
import tempfile
from pathlib import Path

from bench import predator_inventory
from bench import wifi_board as board
from bench.predator_note import predator
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import mouse
from tools import touch_observer

HEADER = "315d5803737444ec437cd7b2700603542967933a01facd4a5a068e80082ec79a"
SPEEDS = {0: "unknown", 1: "full", 2: "low", 3: "high", 4: "super"}


def connected(data):
    check(4 <= len(data) <= 128 and not len(data) % 4, "Wrong port report size")
    result = []
    for number, (status,) in enumerate(struct.iter_unpack("<I", data), 1):
        check(not (status & ~0x3FF3), "Bad port status")
        if status & 1:
            result.append(
                {
                    "port": number,
                    "enabled": bool(status & 2),
                    "resetting": bool(status & 16),
                    "link": status >> 5 & 15,
                    "powered": bool(status & 512),
                    "speed": SPEEDS.get(status >> 10, "other"),
                }
            )
    return result


async def observe(tmp, op, key, platform):
    prior = await board.ready(op)
    check(
        prior["receiver"] == touch_observer.PRELOAD_SOURCE, "Need the original station"
    )
    before = await predator_inventory.state(op)
    raw, meta = board.template(
        tmp, Path(__file__).with_suffix(".c"), 78, HEADER, prior=prior
    )
    data, times = await board.trial(op, board.signed(key, raw), prior)
    check(await board.ready(op) == prior, "Lost dashboard")
    return {
        "platform": platform,
        "build": meta,
        "connected": connected(data),
        "mouse": await mouse.inspect(op),
        "restored": True,
        "view_selection_and_mouse_preserved": before
        == await predator_inventory.state(op),
        "retries": op.retries,
        **times,
    }


async def main(experiment=observe, description=__doc__):
    p = argparse.ArgumentParser(description=description)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    group.add_argument("--predator", action="store_true")
    args = p.parse_args()
    if not args.predator:
        args.session, args.dashboard = None, "preload"
        return await board.run(args, experiment)
    with tempfile.TemporaryDirectory() as tmp:
        async with predator() as op:
            return await experiment(Path(tmp), op, touch.key_path(), "physical")


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), indent=2))
