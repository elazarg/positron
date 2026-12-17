"""Exercise Esc, Tab and takeover on the signed dashboard in a 1080p guest."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from bench.cockpit_focus import BLUE, inspect
from bench.cockpit_witness import WHITE, reader
from bench.touch_observer import dashboard
from bench.x86_ble import check, panel
from harness import x86_touch as touch
from harness.cockpit import render
from harness.x86_boot import GLYPHS
from tools import touch_observer


async def exercise(tmp, accel, preview=None):
    async with dashboard(tmp, accel, 11) as (radio, op, capture, press, _, _, state):
        signed, build = touch_observer.package(tmp / "test.pem", 12)
        check(build["sha256"] == touch_observer.GEN12_SHA, "Unexpected build")
        await touch.connect(op, signed)
        state.update(generation=12, next="Click or press 1-8")
        state["beliefs"][0]["title"] = "Runtime 12 replied"
        full = await render.render(op, state)
        await render.text(op, render.field("NOW", "READY"))
        press("2")
        press("p")
        press("tab")
        saved = inspect(capture())
        check(
            saved["view"] == "performance" and saved["pin"] == "2", "Missing selection"
        )
        # The partial upload deliberately damages the staging copy of the map.
        head, _ = render.template(state)
        await op.request(12, 10, head)
        await op.request(12, 256, bytes(128))
        check((await render.status(op))["received"] == 128, "Missing partial upload")
        press("esc")
        shot = capture()
        read = reader(shot)
        check(read(228, 185, 9, WHITE, 3) == "LOCAL PAD", "Missing pad title")
        check(
            read(228, 266, 23, BLUE) == "ESC   BACK TO DASHBOARD", "Missing return key"
        )
        check(await render.keyboard(op) == "local pad", "Wrong destination")
        for action, data in ((9, b"NOW LOST"), (10, head), (14, b"")):
            try:
                await op.request(12, action, data)
            except ValueError as exc:
                check("rejected" in str(exc), "Unrelated transport failure")
            else:
                raise AssertionError("Operator action accepted while typing")

        radio.disconnect()
        writes = op.transport.writes
        for key in ("0", "p", "tab", "8"):
            press(key)

        def pad_visible(shot):
            text = panel(shot)[0]
            check(
                text(268, 186, 1) == "0" and text(316, 186, 1) == "8",
                "Keys missed the pad",
            )

        pad_visible(capture())
        press("esc")
        await asyncio.sleep(0.15)
        shot = capture()
        actual = inspect(shot)
        check(actual["view"] == "performance" and actual["pin"] == "2", "Lost view")
        check(reader(shot)(660, 85, 5, WHITE, 2) == "READY", "Lost text edit")
        press("tab")
        shot = capture()
        check(inspect(shot)["outlines"] == [2], "Lost map selection")
        if preview:
            (preview / "dashboard.ppm").write_bytes(shot)
        press("esc")
        shot = capture()
        pad_visible(shot)
        if preview:
            (preview / "pad.ppm").write_bytes(shot)
        press("esc")
        await asyncio.sleep(0.15)
        check(inspect(capture())["outlines"] == [2], "Wrong second return")
        check(radio.advertising and op.transport.writes == writes, "Operator traffic")
        op.transport.connect()
        check(await render.keyboard(op) == "dashboard", "Pad still active")
        focus = await render.focus(op)
        stats = await render.status(op)
        details = await render.details(op)
        check(
            focus["pin"] == 2 and focus["held"] and focus["commits"] == 1,
            "Shortcut leaked",
        )
        check(details["flips"] == 2 and not stats["performance"], "Tab leaked")
        check(
            stats["frames"] == stats["edits"] == 1 and not stats["received"],
            "Lost frame",
        )
        await render.text(op, render.field("NOW", "RESUMED"))
        check(
            reader(capture())(660, 85, 7, WHITE, 2) == "RESUMED", "Edits still blocked"
        )
        press("esc")
        press("ctrl", "alt", "delete")
        radio.wait(lambda: radio.advertising, 5)
        _, pixel = panel(capture())

        def cyan(x):
            shape = tuple(
                sum(
                    (pixel(x + 2 * b, 156 + 2 * a) == bytes.fromhex("61ddeb"))
                    << (4 - b)
                    for b in range(5)
                )
                for a in range(7)
            )
            return GLYPHS.get(shape, "?")

        check(
            "".join(cyan(134 + 12 * i) for i in range(5)) == "LOCAL", "Takeover failed"
        )
        return {
            "platform": accel,
            "build": build,
            "transfer": full,
            "pad_round_trips": 2,
            "detached_requests": 0,
            "rejected_actions": 3,
            "partial_bytes_discarded": 128,
            "pin": focus["pin"],
            "held": focus["held"],
            "commits": focus["commits"],
            "flips": details["flips"],
            "frames": stats["frames"],
            "return_draw_us": stats["graphics_us"],
            "edits_resumed": True,
            "takeover": True,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument(
        "--preview", type=Path, help="Existing directory for guest PPMs"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = asyncio.run(exercise(Path(tmp), args.accel, args.preview))
    print(json.dumps(result, indent=2))
