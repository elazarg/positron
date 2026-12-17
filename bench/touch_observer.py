"""Replay an authenticated public snapshot on the actual signed dashboard runtime in QEMU."""

import argparse
import asyncio
import json
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_boot
from harness import x86_touch as touch
from harness.cockpit import render
from tools import live_x86, touch_observer, x86_media
from tools.touch_receiver import RECEIVER, rebuild

__all__ = ["RECEIVER", "dashboard", "exercise", "rebuild"]


@asynccontextmanager
async def dashboard(tmp, accel, generation=10):
    loader = rebuild(tmp)
    key = tmp / "test.pem"
    live_x86.generate(key)
    signed, meta = touch_observer.package(key, generation)
    image = x86_media.build(loader)
    base = x86_boot._argv

    def full(*a, **kw):
        args = base(*a, **kw)
        args[args.index("VGA")] = "VGA,xres=1920,yres=1080"
        return args

    with (
        patch.object(x86_boot, "_argv", full),
        boot(accel, image=image, files={"UPDATE.PUB": live_x86.public(key)}) as (
            radio,
            capture,
            press,
        ),
    ):
        peer = Peer(radio)
        peer.connect()
        op = ble.Operator(peer, bytes.fromhex(panel(capture())[0](0, 134, 32)))
        check(await touch.identify(op) == meta["source"], "Receiver mismatch")
        await touch.connect(op, signed)
        snapshot = json.loads(
            (touch_observer.MANIFEST.parent / "panel.json").read_text()
        )["state"]
        snapshot["generation"] = meta["generation"]
        if generation >= 13:
            wifi = next(d for d in snapshot["hardware"] if d["id"] == "wifi")
            wifi["detail"] = "Awaiting report"
        snapshot["beliefs"][0]["title"] = f"Runtime {meta['generation']} replied"
        full = await render.render(op, snapshot)
        await asyncio.sleep(0.08)
        yield radio, op, capture, press, meta, full, snapshot


async def exercise(tmp, accel, screenshot):
    async with dashboard(tmp, accel) as (
        radio,
        op,
        capture,
        press,
        meta,
        full,
        snapshot,
    ):
        shot = capture()
        check(shot.startswith(b"P6\n1920 1080\n255\n"), "Unexpected resolution")
        pixels = shot.split(b"\n", 3)[3]
        check(bytes.fromhex("69e2f4") in pixels[40 * 1920 * 3 :], "No cyan imagery")
        check(bytes.fromhex("e1f5ff") in pixels[40 * 1920 * 3 :], "No white text")
        if screenshot:
            screenshot.write_bytes(shot)

        async def rejected(offset, data=b""):
            try:
                await op.request(12, offset, data)
            except ValueError as error:
                check("rejected" in str(error), "Unexpected error")
            else:
                raise AssertionError("Malformed action succeeded")

        # A broken replacement may not expose half a frame.
        old = shot.split(b"\n", 3)[3][40 * 1920 * 3 :]
        header, raw = render.template(snapshot)
        await op.request(12, 10, header)
        await op.request(12, 256, raw[:128])
        await rejected(11)
        await rejected(256, raw[:128])
        await rejected(9, b"NEXT MUST STAY HIDDEN\nNO SUCH COMMAND")
        check(
            old == capture().split(b"\n", 3)[3][40 * 1920 * 3 :],
            "Partial display leaked",
        )
        await render.render(op, snapshot)
        packet = render.update(
            next_step="Verify click feedback",
            note="Motion and stop on lift confirmed locally",
        )
        await render.text(op, packet)
        after = await render.status(op)
        check(
            after["frames"] == 2 and after["edits"] == 1 and not after["received"],
            "Missing edit",
        )
        changed = capture().split(b"\n", 3)[3][40 * 1920 * 3 :]
        check(changed != old, "Text did not change")
        press("tab")
        await asyncio.sleep(1.15)
        perf = await render.status(op)
        check(perf["windows"] and perf["performance"], "No performance view")
        if screenshot:
            screenshot.with_suffix(".perf.ppm").write_bytes(capture())
        press("tab")
        await asyncio.sleep(0.2)
        check(not (await render.status(op))["performance"], "Stuck on metrics")
        check(
            changed == capture().split(b"\n", 3)[3][40 * 1920 * 3 :],
            "Retained map lost text",
        )
        details = await render.details(op)
        check(
            details["flips"] == 2 and 0 < details["changed"] < 616 * 314 // 2,
            "Tab failed to use the cache",
        )
        partial = {"bytes": len(packet), "blocks": 1}
        press("ctrl", "alt", "delete")
        radio.wait(lambda: radio.advertising, 5)
        check(
            bytes.fromhex("69e2f4")
            not in capture().split(b"\n", 3)[3][40 * 1920 * 3 :],
            "Overlay remained on takeover",
        )
        return {
            "full": full,
            "partial": partial,
            "interrupted_frame_preserved": True,
            "performance_and_map": True,
            "switches": details,
            "takeover": True,
            "accel": accel,
            "runtime": meta["sha256"],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        print(
            json.dumps(
                asyncio.run(exercise(Path(directory), args.accel, args.screenshot)),
                indent=2,
            )
        )
