"""Cold boot public copies only, with a synthetic controller and pairing file."""

import argparse
import asyncio
import json
from pathlib import Path

from bench import touch_startup as startup
from bench import wifi_board
from bench.boot_cycle import media
from bench.cockpit_witness import WHITE, reader
from bench.x86_ble import check
from tools import touch_media
from tools.boot_cycle import build, release


def inputs(root):
    if root is None:
        seal = release.prepare()
        files = release.contents(seal)
        arena = build.blank(seal)
    else:
        root = root.resolve(strict=True)
        check(touch_media.mounted(root), "Use a read-only remount for the rehearsal")
        seal = release.current_seal(root)
        expected = release.contents(seal)
        release.verify(root, expected)
        files = {name: (root / name).read_bytes() for name in expected}
        arena = (root / build.UPDATE).read_bytes()
        check(arena == build.blank(seal), "Expected a newly prepared SanDisk")
    firmware = {
        Path(name).name: data
        for name, data in files.items()
        if name.endswith((".DDC", ".SFI", ".PIX"))
    }
    image, _ = media.image(
        files[touch_media.BOOT],
        files[build.RESCUE],
        files[touch_media.PUBLIC],
        arena,
        files=firmware,
    )
    return image, firmware, build.digest(files[touch_media.BOOT]).hex()


async def exercise(accel, profile, root):
    image, firmware, sha = inputs(root)
    with media.guest(
        accel,
        image,
        files=firmware,
        revision=profile.revision,
        height=profile.height,
        readonly=True,
    ) as (radio, capture, press, usb, _):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        view = profile.viewport(capture())
        initial = startup.map_pixels(view)
        check(
            reader(view)(29, 68, len(profile.name), WHITE, 2) == profile.name.upper(),
            "Wrong hardware map",
        )
        check(
            radio.fragments > 0 and radio.ddc == firmware[radio.firmware + ".DDC"],
            "Missing radio firmware or settings",
        )
        press("tab")
        await asyncio.sleep(0.4)
        check(
            initial != startup.map_pixels(profile.viewport(capture())),
            "Offline Tab failed",
        )
        press("tab")
        await asyncio.sleep(0.4)
        check(
            initial == startup.map_pixels(profile.viewport(capture())),
            "Map did not return",
        )
        op = await startup.connect(radio, release.BASE)
        prior = await wifi_board.ready(op)
        check(usb.read_bytes() == image and not op.retries, "Read-only startup changed")
        return {
            "accelerator": accel,
            "profile": profile.name,
            "manager_sha256": sha,
            "receiver": prior["receiver"],
            "digest": prior["digest"],
            "bt_firmware_fragments": radio.fragments,
            "offline_tab_round_trip": True,
            "read_only": True,
            "retries": op.retries,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readback", type=Path)
    parser.add_argument("--profile", choices=("Predator", "ThinkPad"), required=True)
    parser.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    args = parser.parse_args()
    profile = startup.PREDATOR if args.profile == "Predator" else startup.THINKPAD
    print(
        json.dumps(asyncio.run(exercise(args.accel, profile, args.readback)), indent=2)
    )
