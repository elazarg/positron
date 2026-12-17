"""Read the Wi-Fi card and pin from pixels across a signed 12 to 13 upgrade."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from bench.cockpit_focus import BLUE, inspect
from bench.cockpit_witness import DIM, WHITE, reader
from bench.operator.progress import Progress, encode
from bench.touch_observer import dashboard
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import render
from tools import touch_observer


async def exercise(tmp, accel):
    async with dashboard(tmp, accel, 12) as (radio, op, capture, press, _, _, scene):
        press("6")
        check(
            reader(capture())(454, 434, 14, DIM) == "INVENTORY ONLY", "Wrong baseline"
        )
        signed, build = touch_observer.package(tmp / "test.pem", 13)
        check(build["sha256"] == touch_observer.GEN13_SHA, "Unrecognized build")
        await touch.stage(op, signed)
        await op.request(13, 65535)
        check((await touch.revision(op))["trial"], "No pending trial")
        radio.disconnect()
        op.transport.connect()
        check(
            (await touch.revision(op))["digest"] == touch_observer.GEN12_SHA,
            "Rollback failed",
        )
        await touch.connect(op, signed)
        scene.update(generation=13)
        scene["beliefs"][0]["title"] = "Runtime 13 replied"
        next(d for d in scene["hardware"] if d["id"] == "wifi")["detail"] = (
            "8086:A370 / Awaiting report"
        )
        await render.render(op, scene)
        press("6")
        check(await render.wifi_report(op) is None, "Report invented")
        check(
            reader(capture())(454, 434, 21, DIM) == "AWAITING WI-FI REPORT",
            "Missing empty state",
        )
        writer = Progress(op)
        running = await writer.report(
            "Wi-Fi", "running", "INIT trial", "Simulated in guest", "Check stop"
        )
        check(reader(capture())(493, 179, 20, WHITE) == "INIT TRIAL", "Card stale")
        press("tab")
        report = await writer.report(
            "Wi-Fi",
            "paused",
            "Offline / INIT OK",
            "ALIVE 0xCAFE twice. Radio reset.",
            "Check DMA stop",
        )
        utc = report["utc"][11:19]

        def witness(view):
            shot = capture()
            selected = inspect(shot)
            check(
                selected["pin"] == "6" and selected["view"] == view, "Selection changed"
            )
            read = reader(shot)
            if view == "map":
                check(selected["outlines"] == [6], "Wrong outline")
                check(read(493, 179, 20, WHITE) == "OFFLINE / INIT OK", "Card stale")
                check(
                    read(493, 189, 8, DIM) == utc
                    and read(571, 189, 7, DIM) == "PAUSED",
                    "Card time/state",
                )
            check(read(454, 420, 20, WHITE) == "OFFLINE / INIT OK", "Wrong pin title")
            check(
                read(454, 433, 24, DIM) == "ALIVE 0XCAFE TWICE."
                and read(454, 444, 24, DIM) == "RADIO RESET.",
                "Wrong evidence",
            )
            check(
                read(454, 460, 8, BLUE) == utc and read(536, 460, 7, WHITE) == "PAUSED",
                "Wrong pin time/state",
            )

        witness("performance")
        press("tab")
        witness("map")
        await writer.report("Input", "passed", "Mouse", "Guest fixture", "Review")
        witness("map")
        packet = encode(running["event"], 0)

        async def reject(bad):
            try:
                await op.request(12, 17, bad)
            except ValueError as error:
                check("rejected" in str(error), "Unexpected transport failure")
            else:
                raise AssertionError("Bad Wi-Fi edit accepted")

        bad_edits = [
            packet.replace(b"WI-FI", b"INPUT"),
            packet.replace(b"00:", b"25:", 1),
            packet.replace(b"RUNNING", b"BAD"),
            packet[:-1],
            packet + b"\nNOW LOST",
            packet.replace(b"INIT TRIAL", b"X" * 21),
        ]
        for bad in bad_edits:
            await reject(bad)
        check((await render.status(op))["edits"] == 3, "Bad edit changed dashboard")
        witness("map")
        await render.render(op, scene)
        witness("map")
        press("esc")
        await reject(packet)
        radio.disconnect()
        press("esc")
        await asyncio.sleep(1.2)
        witness("map")
        op.transport.connect()
        check(await render.wifi_report(op) == report["wifi_card"], "Lost report")
        return {
            "platform": accel,
            "build": build,
            "prior_pin": "INVENTORY ONLY",
            "rollback": True,
            "fixture": report,
            "malformed_rejected": len(bad_edits),
            "local_pad_refused": True,
            "pixels_checked": [
                "running",
                "performance",
                "map",
                "unrelated edit",
                "malformed edits",
                "new layout",
                "after disconnected typing",
            ],
            "reconnected": True,
            "retries": op.retries,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    with tempfile.TemporaryDirectory() as d:
        print(
            json.dumps(
                asyncio.run(exercise(Path(d), parser.parse_args().accel)), indent=2
            )
        )
