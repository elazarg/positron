"""Exercise the progress protocol on the signed generation 12 dashboard in QEMU."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from bench.cockpit_focus import inspect
from bench.cockpit_witness import DIM, WHITE, reader
from bench.operator.progress import Progress
from bench.touch_observer import dashboard
from bench.x86_ble import check
from harness.cockpit import render


async def run(tmp, accel):
    async with dashboard(tmp, accel, 12) as (_, op, capture, press, _, _, _):
        progress = Progress(op)
        press("2")
        press("p")
        press("tab")
        before = await render.status(op)
        first = await progress.report(
            "Input",
            "running",
            "Checking mouse",
            "No USB reports yet",
            "Read port state",
        )
        last = await progress.report(
            "Input", "blocked", "Mouse absent", "No device on port", "Use touchpad"
        )

        def witness(view):
            shot = capture()
            read = reader(shot)
            check(inspect(shot)["view"] == view, "View changed")
            check(read(660, 85, 22, WHITE, 2) == "MOUSE ABSENT", "Missing action")
            check(read(660, 126, 44, DIM) == "NO DEVICE ON PORT", "No evidence")
            check(read(660, 178, 22, WHITE, 2) == "USE TOUCHPAD", "No next step")
            check(
                read(102, 431, 52, WHITE) == "INPUT BLOCKED / MOUSE ABSENT", "Wrong log"
            )
            check(
                read(102, 449, 52, DIM) == "INPUT RUNNING / CHECKING MOUSE",
                "Lost prior event",
            )
            check(read(29, 431, 8, DIM) == last["utc"][11:19], "Wrong timestamp")

        witness("performance")
        press("tab")
        witness("map")
        press("esc")
        try:
            await progress.report("Input", "paused", "Typing", "Local pad", "Wait")
        except ValueError as error:
            check("local typing" in str(error), "Unexpected failure")
        else:
            raise AssertionError("Edited the local pad")
        press("esc")
        await asyncio.sleep(0.15)
        witness("map")
        after = await render.status(op)
        focus = await render.focus(op)
        check(focus["pin"] == 2 and focus["held"], "Lost local pin or hold")
        check(after["edits"] - before["edits"] == 2, "Unexpected edit count")
        check(after["frames"] == before["frames"], "Replaced the layout")
        return {
            "platform": accel,
            "reports": [first, last],
            "pixels_checked": ["performance", "map", "after local typing"],
            "local_pad_edit_refused": True,
            "pin_and_hold_preserved": True,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    with tempfile.TemporaryDirectory() as d:
        print(
            json.dumps(asyncio.run(run(Path(d), parser.parse_args().accel)), indent=2)
        )
