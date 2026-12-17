"""Replay an authenticated public snapshot on the actual signed dashboard runtime in QEMU."""

import argparse
import asyncio
import json
import subprocess
import tempfile
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_boot
from harness import x86_touch as touch
from harness.cockpit import render
from tools import build_x86 as build
from tools import live_x86, touch_observer, x86_media

RECEIVER = "db35776351f267945e61929603cb639f5584fa1b"


def rebuild(tmp):
    """Rebuild the pinned first receiver without changing the current checkout."""
    record = json.loads(touch_observer.MANIFEST.read_text())
    source = tmp / "source"
    for name, digest in record["sources"].items():
        data = subprocess.check_output(
            ["git", "show", f"{RECEIVER}:gate/x86/{name}"], cwd=build.ROOT
        )
        check(sha256(data).hexdigest() == digest, "Source archive mismatch")
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    flags = (
        *build.FLAGS,
        "-DTOUCH_BOOT",
        "-DPOS_VERSION=1",
        "-DBLE_BOOT",
        f'-DBLE_SOURCE_ID="{build.source_id(record["sources"])}"',
    )
    objects = []
    for unit in build.TOUCH_UNITS:
        objects.append(Path(unit).name + ".obj")
        extra = ["-Oz"] if unit == "touch/control.c" else []
        subprocess.run(
            [
                build.compiler(),
                *flags,
                *extra,
                "-c",
                str(source / unit),
                "-o",
                objects[-1],
            ],
            cwd=tmp,
            check=True,
        )
    subprocess.run(
        [
            *build.linker(),
            "/map:layout.map",
            "/subsystem:efi_application",
            "/entry:efi_main",
            "/nodefaultlib",
            "/machine:x64",
            "/timestamp:0",
            "/out:loader.efi",
            *objects,
        ],
        cwd=tmp,
        check=True,
    )
    loader = (tmp / "loader.efi").read_bytes()
    check(
        sha256(loader).hexdigest() == record["media"]["efi_sha256"],
        "Use the original compiler and linker",
    )
    symbols = {}
    for line in (tmp / "layout.map").read_text().splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] in {
            "plot",
            "boot",
            "info",
            "font",
            "health",
            "scratch",
            "sha256",
            "usb_caps",
        }:
            symbols[fields[1]] = int(fields[2], 16) - 0x140000000
    check(
        symbols
        == {
            "scratch": 0x2F9000,
            "sha256": 0x81A0,
            "usb_caps": 0x2E7058,
            "plot": 0x6220,
            "boot": 0x120F0,
            "info": 0x2DC9B8,
            "font": 0x110F0,
            "health": 0x12068,
        },
        "Layout mismatch",
    )
    return loader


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
