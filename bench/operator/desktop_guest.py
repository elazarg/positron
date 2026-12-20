"""Disposable PAD2 desktop shared by the observation experiments."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from bench import touch_startup as boot
from bench.boot_cycle import rehearse
from bench.cockpit_witness import WHITE, reader
from bench.operator.body_check import exact, require
from harness import x86_touch as touch
from tools import live_x86, touch_desktop, touch_observer, x86_ble_kit, x86_media
from tools.boot_cycle import build

VERSION = touch_desktop.REPORT_PREVIEW
PROFILES = (boot.PREDATOR, boot.THINKPAD)
ACCELS = ("kvm", "tcg")


def assemble(tmp):
    key = tmp / "guest.pem"
    live_x86.generate(key)
    loader, manifest = touch_desktop.assemble(tmp, key, managed_version=VERSION)
    layout = build.check_layout(tmp / "dashboard.map")
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
    files.update({"AUDIO.KEY": bytes(range(16)), "UPDATE.PUB": live_x86.public(key)})
    image = x86_media.build(loader)
    description = {
        "version": VERSION,
        "receiver": manifest["receiver"],
        "session": manifest["inputs"]["touch/session.c"],
        "lines": manifest["line_counts"],
        "services": layout,
    }
    check_build(description)
    return image, files, description


def check_build(report):
    require(
        report["version"] == VERSION
        and report["receiver"] == "8b04ccb73df73e57"
        and report["session"]
        == "a5826b3b0913840f85a92656c949714f6f93a99ec3e57acbfdd93fd0f92bd979"
        and exact(report["services"], build.ABI),
        "Unexpected build or service layout",
    )
    lines = report["lines"]
    expected = lines["receiver"] + lines["runtime"] - lines["shared"] + lines["mouse"]
    require(lines["total"] == expected <= 4000, "Incorrect line count")


@asynccontextmanager
async def guest(image, files, receiver, accel, profile):
    target = profile.name.upper()
    with boot.guest(accel, image, files, profile=profile) as (radio, raw, press):

        def frame():
            return profile.viewport(raw())

        radio.wait(lambda: radio.advertising, 60)
        await asyncio.sleep(1)
        shot = frame()
        rehearse.check_label(shot, VERSION)
        title = reader(shot)(29, 68, len(target), WHITE, 2)
        require(title == target, "Wrong laptop profile")
        op = await boot.connect(radio, receiver)
        protocol = (await op.request()).data.decode("ascii")
        version = await touch.revision(op)
        require(
            protocol == "PAD2"
            and version["generation"] == 13
            and version["digest"] == touch_observer.DESKTOP_SHA
            and not version["trial"]
            and not version["staged"],
            "Unexpected receiver or runtime",
        )
        yield (
            op,
            frame,
            press,
            {
                "accel": accel,
                "title": title,
                "height": profile.height,
                "protocol": protocol,
                "generation": version["generation"],
                "runtime": version["digest"],
            },
        )
        require(await touch.revision(op) == version, "Runtime changed")
