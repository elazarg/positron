"""Exercise signed background turns and cancellation in a guest without a radio."""

import argparse
import asyncio
import json
import struct
import tempfile
from pathlib import Path

from bench import touch_startup as boot
from bench import wifi_board as board
from bench import wifi_input
from bench.cockpit_witness import WHITE, reader
from bench.dashboard_preload import refused
from bench.operator.progress import Progress
from bench.predator_inventory import compile_trial
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import render
from tools import touch_observer


async def counts(op):
    return struct.unpack("<3I", (await op.request(offset=24)).data)


async def input_cues(op, writer, capture, press):
    """Check the visible Wi-Fi tile, including after a round trip through stats."""

    def title():
        return reader(capture())(493, 179, 20, WHITE)

    before = await render.details(op)
    start = await wifi_input.start(writer)
    first = title()
    check(first == start["wifi_card"]["now"], f"Missing start cue {first!r}")
    press("tab")
    check((await render.status(op))["performance"], "Cannot leave the map")
    press("tab")
    check(title() == first, "Missing input cue on return")
    after = await render.details(op)
    check(after["flips"] - before["flips"] == 2, "Unexpected tab count")
    end = await wifi_input.finish(writer, {"intervals": 0})
    last = title()
    check(last == end["wifi_card"]["now"], f"Missing stop cue {last!r}")
    return [first, last]


async def run(tmp, accel):
    code, lines = compile_trial(
        tmp,
        Path(__file__).with_suffix(".c"),
        99,
        dashboard_generation=13,
        wifi_receiver=touch_observer.PRELOAD_SOURCE,
    )
    async with boot.dashboard(tmp, accel, preload=True) as (radio, op, capture, press):
        key = tmp / "test.pem"
        release = board.signed(key, code)
        prior = await board.ready(op)
        identity = (99, release[24:56].hex())
        await touch.stage(op, release)
        await refused(op, 65535)
        await op.request(13, 65533)
        check(await board.ready(op) == prior, "Unexpected ordinary activation")

        async def start(op, stops):
            await touch.stage(op, release)
            await op.request(13, board.COMPANION_START)
            r = await touch.revision(op)
            check(
                (r["generation"], r["digest"]) == identity and r["trial"] == 2,
                "Wrong service",
            )
            check((await counts(op))[2] == stops, "Lost or repeated stop")

        await start(op, 0)
        await refused(op, 65534, release[24:56])
        await refused(op, 0, release[:128])
        await op.request(12, 32768)
        first, actions, _ = await counts(op)
        before = await render.status(op)
        check(actions == 1, "Action not delivered")
        writer = Progress(op, companion=identity)
        cues = await input_cues(op, writer, capture, press)
        press("6")
        press("tab")
        check(
            (await render.focus(op))["pin"] == 6
            and (await render.status(op))["performance"],
            "Dashboard frozen",
        )
        press("esc")
        check(await render.keyboard(op) == "local pad", "Cannot type")
        press("a")
        await op.request(12, 32768)
        press("esc")
        check(await render.keyboard(op) == "dashboard", "Cannot leave local typing")
        posted = await writer.report(
            "Wi-Fi", "running", "Guest companion", "Checking turns", "Wait for stop"
        )
        check(posted["effect"] == "applied", "No simultaneous dashboard progress")
        # Keep this longer than the 20-second exclusive trial lifetime.
        await asyncio.sleep(21)
        last, actions, stops = await counts(op)
        after = await render.status(op)
        check(
            last > first
            and actions == 2
            and not stops
            and after["windows"] > before["windows"],
            "No concurrent turns",
        )
        await op.request(13, 65533)
        check(await board.ready(op) == prior, "Did not restore foreground")
        await start(op, 1)
        radio.disconnect()
        op = await boot.connect(radio, prior["receiver"])
        check(await board.ready(op) == prior, "Did not stop on disconnect")
        await start(op, 2)
        press("ctrl", "alt", "delete")
        radio.wait(lambda: radio.advertising, 5)
        press("f2")
        await asyncio.sleep(2.7)
        op = await boot.recover(radio, capture, prior["receiver"])
        check(await board.ready(op) == prior, "Did not stop on takeover")
        await start(op, 3)
        await op.request(13, 65533)
        check(await board.ready(op) == prior, "Lost dashboard")
        return {
            "accelerator": accel,
            "receiver": prior["receiver"],
            "fixture_sha256": identity[1],
            "handoff_lines": lines,
            "wait_s": 21,
            "service_turns": last - first,
            "dashboard_windows": after["windows"] - before["windows"],
            "actions": actions,
            "pin_tab_and_local_typing": True,
            "wifi_edit_confirmed": True,
            "input_cues_on_map": cues,
            "confirmation_refused": True,
            "replacement_refused": True,
            "ordinary_activation_refused": True,
            "stops_verified": ["explicit", "disconnect", "local_takeover"],
            "restored": True,
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as d:
        print(json.dumps(asyncio.run(run(Path(d), args.accel)), indent=2))
