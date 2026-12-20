"""Exercise the local hardware map on a detached guest, then compare aggregate status."""

import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path

from bench.cockpit_witness import HEADER, PITCH, WHITE, observe, reader
from bench.touch_observer import dashboard
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import render
from tools import touch_observer

AMBER = bytes.fromhex("ffca75")
BLUE = bytes.fromhex("69e2f4")
GREEN = bytes.fromhex("70f5bf")


def inspect(ppm, *, target="PREDATOR"):
    read = reader(ppm)
    panel = observe(ppm, "HANDOFF 000000", target=target)["view"]
    selected = []
    for i in range(8):
        x = 23 + 464 * (i // 4)
        y = 108 + 51 * (i % 4)
        start = len(HEADER) + (40 + 2 * y) * PITCH + 6 * x
        if ppm[start : start + 133 * 6] == BLUE * (133 * 2):
            selected.append(i + 1)
    return {
        "view": panel,
        "outlines": selected,
        "pin": read(454, 406, 1, GREEN),
        "title": read(467, 406, 22, WHITE),
        "stale": read(454, 464, 5, AMBER) == "STALE",
        "empty": read(454, 421, 10, AMBER) == "NO SAMPLE",
        "chart": read(454, 421, 10, WHITE),
        "cleared": read(454, 409, 6, WHITE, 2) == "SELECT",
    }


async def exercise(tmp, accel, duration, screenshot):
    async with dashboard(tmp, accel) as (radio, op, capture, press, prior, _, snapshot):
        # Validate a real switch out of 10. First lose the link during trial.
        old = capture()[len(HEADER) + 40 * PITCH :]
        signed, meta = touch_observer.package(tmp / "test.pem", 11)
        await touch.stage(op, signed)
        await op.request(13, 65535)
        check((await touch.revision(op))["trial"] == 1, "Missed rollback rehearsal")
        await op.transport.reconnect()
        recovery = await touch.revision(op)
        await asyncio.sleep(0.08)
        check(
            recovery["generation"] == 10
            and recovery["digest"] == prior["sha256"]
            and not recovery["trial"],
            "Rollback failed",
        )
        check(
            old == capture()[len(HEADER) + 40 * PITCH :],
            "Rollback lost the previous view",
        )
        await touch.connect(op, signed)
        snapshot["generation"] = 11
        snapshot["beliefs"][0]["title"] = "Runtime 11 replied"
        snapshot["next"] = "Click a card or use 1-8"
        full = await render.render(op, snapshot)
        # Failed staging must leave the last good map intact, even after Tab.
        head, commands = render.template(snapshot)
        await op.request(12, 10, head)
        await op.request(12, 256, commands[:128])
        try:
            await op.request(12, 11)
        except ValueError as exc:
            check("rejected" in str(exc), "Unrelated transport error")
        else:
            raise AssertionError("Truncated frame accepted")
        before = await render.status(op)
        baseline = await render.focus(op)
        check(
            baseline["commits"] == 0 and before["received"] == 128,
            "Staging affected local selection",
        )
        radio.disconnect()
        writes = op.transport.writes
        start = time.monotonic()
        shots = {}

        def watch(step, view, pin):
            shot = capture()
            found = shots[step] = inspect(shot)
            expected = [pin] if pin and view == "map" else []
            check(
                found["view"] == view and found["outlines"] == expected,
                f"Wrong view or focus at {step}: {found}",
            )
            if pin:
                check(found["pin"] == str(pin), f"Wrong trace id at {step}")
            else:
                check(found["cleared"], "Clear did not restore selection help")
            return shot

        watch("start", "map", 0)
        press("2")
        await asyncio.sleep(1.6)
        watch("cpu", "map", 2)
        check(
            shots["cpu"]["title"] == "CPU / DISPATCHES/S"
            and int(shots["cpu"]["chart"]) > 0,
            "No fresh CPU sample",
        )
        press("p")
        await asyncio.sleep(3.5)
        watch("hold", "map", 2)
        check(shots["hold"]["stale"], "A frozen observer looked fresh")
        press("tab")
        watch("stats", "performance", 2)
        press("tab")
        watch("return", "map", 2)
        check(shots["return"] == shots["hold"], "Selection changed during view switch")
        press("p")
        press("8")
        watch("absent", "map", 8)
        check(shots["absent"]["empty"], "Absent pad reported data")
        press("0")
        watch("clear", "map", 0)
        press("2")
        await asyncio.sleep(max(2.0, duration - (time.monotonic() - start)))
        shot = watch("fresh", "map", 2)
        check(
            int(shots["fresh"]["chart"]) > 0 and not shots["fresh"]["stale"],
            "No fresh sample after resuming",
        )
        if screenshot:
            screenshot.write_bytes(shot)
        elapsed = time.monotonic() - start
        check(
            radio.advertising and writes == op.transport.writes,
            "Operator traffic during local exercise",
        )
        op.transport.connect()
        after = await render.focus(op)
        details = await render.details(op)
        status = await render.status(op)
        check(
            after["pin"] == 2
            and after["commits"] == 4
            and not after["held"]
            and not after["cancellations"],
            "Bad selection tally",
        )
        check(
            status["frames"] == 1
            and status["received"] == 128
            and status["edits"] == 0
            and details["flips"] == 2,
            "Unexpected host edit or lost view",
        )
        check(
            after["sample"] and after["windows"] > baseline["windows"],
            "Missing samples",
        )
        await render.render(op, snapshot)
        check(inspect(capture())["outlines"] == [2], "Full refresh lost the pin")
        press("ctrl", "alt", "delete")
        radio.wait(lambda: radio.advertising, 5)
        check(inspect(capture())["view"] == "unknown", "Local takeover left the map")
        return {
            "platform": accel,
            "build": meta,
            "transfer": full,
            "rollback": True,
            "truncated_scene_rejected": True,
            "detached_s": round(elapsed, 3),
            "detached_requests": 0,
            "observations": shots,
            "before": baseline,
            "after": after,
            "switches": details,
            "windows": status["windows"],
            "new_scene_retained_pin": True,
            "takeover": True,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        print(
            json.dumps(
                asyncio.run(
                    exercise(Path(d), args.accel, args.seconds, args.screenshot)
                ),
                indent=2,
            )
        )
