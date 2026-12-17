"""Test the boot captions or repair the first Predator receiver's RAM artwork once."""

import argparse
import asyncio
import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench.ble_usb import boot
from bench.touch_observer import rebuild
from bench.x86_ble import Peer, check, panel
from harness import ble_art, x86_boot
from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import build_x86 as build
from tools import kloc, live_x86, touch_observer, x86_media

OLD = "0944cd130724d50cb0983678c3521cc0b3aa84b13d5afd56ce3ea40514a18750"
NEW = "b439737152e9d87114e4702185fe711aedf9cb475a9305b2787c5595a2d8474c"


def words(x, y, text, color, scale=1):
    for letter in text:
        if letter != " ":
            for row, bits in enumerate(ble_art.FONT[letter]):
                for column in range(5):
                    if bits & (16 >> column):
                        for j in range(scale):
                            for i in range(scale):
                                yield (
                                    (x + scale * column + i, y + scale * row + j),
                                    color,
                                )
        x += 6 * scale


def artwork():
    new = ble_art.encode(ble_art.theme())
    previous = ble_art.encode(dict(words(0, 164, "CANVAS", ble_art.DIM, 2)))
    old = new[: 4344 * 8] + previous + new[4464 * 8 :]
    check(
        sha256(old).hexdigest() == OLD and sha256(new).hexdigest() == NEW,
        "Unexpected artwork revision",
    )
    return old, new


def package(tmp, key):
    _, new = artwork()
    code = Path(__file__).with_suffix(".c")

    def array(name, data):
        return f"static const u8 {name}[]={{" + ",".join(map(str, data)) + "};\n"

    header = array("source_hash", bytes.fromhex(OLD)) + array(
        "caption", new[4344 * 8 : 4464 * 8]
    )
    (tmp / "caption_data.h").write_text(header)
    flags = [
        build.compiler(),
        *build.FLAGS,
        "-Oz",
        "-DBLE_BOOT",
        "-DTOUCH_BOOT",
        "-I",
        str(build.SOURCE),
        "-I",
        str(tmp),
    ]
    subprocess.run(
        [*flags, "-c", str(code.resolve()), "-o", "control.c.obj"], cwd=tmp, check=True
    )
    (tmp / "empty.S").write_text(".text\n")
    subprocess.run(
        [build.compiler(), build.FLAGS[0], "-c", "empty.S", "-o", "ports.S.obj"],
        cwd=tmp,
        check=True,
    )
    raw = live_x86.runtime([*build.linker(), "/merge:.rdata=.text"], tmp, 2)
    h = raw[: live_x86.HEADER.size]
    check(
        sha256(h).hexdigest()
        == "f3252c34f1423fd173c4223dcc106a8b93f2acb4df30afa7fe5bf0ac8b745551",
        "Use the exact compiler and linker of the tested caption repair",
    )
    cost = (
        json.loads(touch_observer.MANIFEST.read_bytes())["lines"]
        + len(kloc.strip_c(code.read_text()))
        + len(kloc.strip_c(header))
    )
    check(cost <= kloc.BUDGETS["stage2"], "caption trial exceeds budget")
    release = h + live_x86.sign(key, h) + raw[len(h) :]
    return release, {
        "receiver": touch_observer.SOURCE,
        "generation": 2,
        "header_sha256": sha256(h).hexdigest(),
        "body_sha256": h[-32:].hex(),
        "signed_bytes": len(release),
        "lines": cost,
        "source_art": OLD,
        "target_art": NEW,
    }


async def repair(op, release):
    check(await touch.identify(op) == touch_observer.SOURCE, "Wrong receiver")
    before = await touch.revision(op)
    check(
        before["generation"] == 1
        and before["enabled"]
        and not before["trial"]
        and not before["staged"],
        "Need idle generation 1",
    )
    check((await touch.sample(op))["mode"] == 0, "Expected inactive pointer")
    try:
        await touch.stage(op, release)
        await op.request(13, 65535)
        v = await touch.revision(op)
        check(
            v["generation"] == 2 and v["trial"] and v["digest"] == release[24:56].hex(),
            "Unexpected trial",
        )
        check(
            (await op.request(offset=26)).data.hex() == NEW, "Unexpected retained art"
        )
    finally:
        await op.request(13, 65533)
        check(await touch.revision(op) == before, "Failed to restore original runtime")


def verify(frame, *, touch_boot=True, right=True):
    expected = dict(
        words(0, 168, "TOUCHPAD / ESC PAUSES" if touch_boot else "CANVAS", ble_art.CYAN)
    )
    if right:
        expected.update(words(268, 168, "LOCAL PAD", ble_art.CYAN))
    _, pixel = panel(frame)
    for y in range(160, 186):
        for x in range(496):
            check(
                pixel(x, y) == expected.get((x, y), ble_art.BG).to_bytes(3, "big"),
                f"Bad caption at {x}, {y}",
            )


def full_display():
    original = x86_boot._argv

    def full(*a, **kw):
        args = original(*a, **kw)
        args[args.index("VGA")] = "VGA,xres=1920,yres=1080"
        return args

    return patch.object(x86_boot, "_argv", full)


async def run(tmp, accel):
    old, new = artwork()
    loader = rebuild(tmp)
    key = tmp / "test.pem"
    live_x86.generate(key)
    release, meta = package(tmp, key)
    files = {"UPDATE.PUB": live_x86.public(key), ble_art.NAME: old}
    with (
        full_display(),
        boot(accel, image=x86_media.build(loader), files=files) as (
            radio,
            capture,
            press,
        ),
    ):
        peer = Peer(radio)
        peer.connect()
        op = ble.Operator(peer, bytes.fromhex(panel(capture())[0](0, 134, 32)))
        await op.request()
        before = capture()
        check(
            panel(before)[1](2, 164) == ble_art.DIM.to_bytes(3, "big"),
            "No legacy CANVAS",
        )
        await repair(op, release)
        after = capture()
        verify(after)
        # Only the receiver's NEXT word and the two headings may change.
        rows = 1920 * 3
        a, b = (frame.split(b"\n", 3)[3] for frame in (before, after))
        check(
            a[40 * rows : 516 * rows] == b[40 * rows : 516 * rows]
            and a[544 * rows :] == b[544 * rows :],
            "Unexpected change outside caption",
        )
        press("f2")
        radio.wait(lambda: radio.advertising, 5)
        verify(capture())
        peer.connect()
        op = ble.Operator(peer, bytes.fromhex(panel(capture())[0](0, 134, 32)))
        try:
            await repair(op, release)
        except ValueError as error:
            check("rejected" in str(error), "Unrelated failure on repeated repair")
        else:
            raise AssertionError("A second repair was accepted")
        verify(capture())
    for touch_boot in (True, False):
        image = build.verified_image(touch=touch_boot, ble=not touch_boot)
        for source in (old, new):
            with boot(accel, image=image, files={ble_art.NAME: source}) as (
                radio,
                capture,
                _,
            ):
                radio.wait(lambda: radio.advertising, 50)
                verify(capture(), touch_boot=touch_boot, right=source == new)
    return {
        "platform": accel,
        "build": meta,
        "legacy_repaired": True,
        "retained_after_f2": True,
        "repeat_rejected": True,
        "old_and_new_art": True,
        "loaders": ["touch", "ble"],
    }


async def physical(tmp, session):
    with ble.key_session(session) as key:
        release, meta = package(tmp, touch.key_path())
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            op = ble.Operator(link, key)
            await repair(op, release)
            return {
                "platform": "physical",
                "build": meta,
                "retries": op.retries,
                "restored": await touch.revision(op),
                "retained_art_verified": True,
            }
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    mode.add_argument(
        "--session",
        type=Path,
        help="Apply the signed caption repair on the paired Predator",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        trial = (
            physical(Path(d), args.session)
            if args.session
            else run(Path(d), args.accel)
        )
        print(json.dumps(asyncio.run(trial), indent=2))
