"""Replay an authenticated public snapshot on the actual signed dashboard runtime in QEMU."""

import argparse
import asyncio
import json
import subprocess
import tempfile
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
        if len(fields) >= 3 and fields[1] in {"plot", "boot", "info", "font", "health"}:
            symbols[fields[1]] = int(fields[2], 16) - 0x140000000
    check(
        symbols
        == {
            "plot": 0x6220,
            "boot": 0x120F0,
            "info": 0x2DC9B8,
            "font": 0x110F0,
            "health": 0x12068,
        },
        "Layout mismatch",
    )
    return loader


async def exercise(tmp, accel, screenshot):
    loader = rebuild(tmp)
    key = tmp / "test.pem"
    live_x86.generate(key)
    signed, meta = touch_observer.package(key)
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
        full = await render.render(op, snapshot)
        await asyncio.sleep(0.08)
        shot = capture()
        check(shot.startswith(b"P6\n1920 1080\n255\n"), "Unexpected resolution")
        pixels = shot.split(b"\n", 3)[3]
        check(bytes.fromhex("69e2f4") in pixels[40 * 1920 * 3 :], "No cyan imagery")
        check(bytes.fromhex("e1f5ff") in pixels[40 * 1920 * 3 :], "No white text")
        if screenshot:
            screenshot.write_bytes(shot)
        partial = await render.render(op, snapshot, partial=True)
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
