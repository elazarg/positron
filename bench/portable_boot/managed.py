"""Check the optional laptop package on signed, disposable guest media."""

import argparse
import asyncio
import json
import select
import tempfile
import time
from pathlib import Path

from bench import touch_startup as startup
from bench import wifi_board
from bench.boot_cycle import media, recovery, rehearse
from bench.cockpit_witness import WHITE, reader
from bench.portable_boot.guest import guest
from bench.portable_boot.observe import Screen, wait
from bench.portable_boot.upgrade import upgrade
from bench.x86_ble import check, panel
from tools import live_x86, portable, touch_observer, x86_ble_kit
from tools.boot_cycle import build, release


def ordinary(raw, accel):
    """A signed managed stick on a machine with no radio and only a USB keyboard."""
    with guest(raw, accel, 1280, 800, keyboard="usb", rdrand=False) as vm:
        wait(
            vm.capture,
            lambda s: s.home(portable.LEGACY),
            "portable from managed USB",
            40,
        )
        vm.press("esc", "4", "2")
        wait(vm.capture, lambda s: s.note("42"), "local input")
        vm.no_writes(raw)
        return {
            "case": "ordinary",
            "workspace": "portable",
            "typed": True,
            "usb_unchanged": True,
            "nvme_unchanged": True,
        }


def local(radio, capture, press, case):
    """Service the USB device model while waiting for a visible response."""
    deadline = time.monotonic() + 50
    failure = case == "missing-firmware"
    while time.monotonic() < deadline:
        if select.select([radio.sock], [], [], 0.10)[0]:
            radio.handle()
            continue
        check(not radio.advertising, "Unexpected native radio startup")
        if case == "space":
            press("spc")
        raw = capture()
        if failure:
            if panel(raw)[0](402, 58, 8) == "00000421":
                break
        else:
            try:
                screen = Screen(raw)
            except ValueError:  # firmware hasn't set the graphics mode yet
                continue
            if screen.home(portable.LEGACY) and screen.card(0, "USB RADIO"):
                break
    else:
        raise ValueError(f"Missing local screen for {case}")
    if failure:
        check(radio.commands, "Expected a failed native start")
        time.sleep(0.2)
        press("4")
        press("2")
        time.sleep(0.25)
        check(
            panel(capture())[0](134, 182, 2) == "42",
            "Local pad failed after native handoff",
        )
        workspace = "recovery pad"
    else:
        press("esc")
        press("4")
        press("2")
        wait(capture, lambda s: s.note("42"), "local input")
        check(
            not radio.commands and not radio.advertising,
            "Radio commands in portable mode",
        )
        workspace = "portable"
    return {
        "workspace": workspace,
        "typed": True,
        "radio_commands": len(radio.commands),
    }


async def dashboard(radio, capture, profile, receiver):
    radio.wait(lambda: radio.advertising, 60)
    await asyncio.sleep(0.75)
    screen = profile.viewport(capture())
    rehearse.check_label(screen, release.version(receiver))
    check(
        reader(screen)(29, 68, len(profile.name), WHITE, 2) == profile.name.upper(),
        "Wrong laptop profile",
    )
    op = await startup.connect(radio, receiver)
    prior = await wifi_board.ready(op)
    check(prior["receiver"] == receiver and prior["generation"] == 13, "Lost dashboard")
    return op


async def cases(accel, key, images, files):
    base, _older, previous, current = images
    public = live_x86.public(key)
    seal = build.marker(public, bytes(range(32)))
    selector = build.selector(base, public, seal)
    arena = recovery.published(seal, key, previous, current, trial=False)
    raw, _ = media.image(selector, base, public, arena, files=files)
    results = [ordinary(raw, accel)]
    for case in (
        "Predator",
        "ThinkPad",
        "wrong-port",
        "wrong-display",
        "space",
        "missing-firmware",
    ):
        profile = startup.THINKPAD if case == "ThinkPad" else startup.PREDATOR
        revision = "ax211-alt" if case == "wrong-port" else profile.revision
        height = 1200 if case == "wrong-display" else profile.height
        disk = raw
        if case == "missing-firmware":
            incomplete = files.copy()
            del incomplete["BT16.SFI"]
            disk, _ = media.image(selector, base, public, arena, files=incomplete)
        with media.guest(
            accel, disk, files=files, revision=revision, height=height
        ) as (radio, capture, press, usb, internal):
            before = internal.read_bytes()
            if case in ("Predator", "ThinkPad"):
                op = await dashboard(radio, capture, profile, release.PORTABLE)
                result = {
                    "workspace": "dashboard",
                    "receiver": release.PORTABLE,
                    "generation": 13,
                    "version_in_pixels": portable.LEGACY,
                    "retries": op.retries,
                }
            else:
                result = local(radio, capture, press, case)
            writes, _ = rehearse.stats(radio)
            check(
                not writes and usb.read_bytes() == disk,
                "USB changed on a confirmed boot",
            )
            check(internal.read_bytes() == before, "NVMe changed")
            results.append(
                {"case": case, **result, "usb_unchanged": True, "nvme_unchanged": True}
            )
    return {
        "accelerator": accel,
        "boots": results,
        "upgrade": await upgrade(accel, key, images, files, dashboard),
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    accels = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / "guest.pem"
        live_x86.generate(key)
        images = [
            build.desktop(key, r)[0]
            for r in (
                release.BASE,
                touch_observer.PREVIEW_SOURCE,
                release.TARGET,
                release.PORTABLE,
            )
        ]
        files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
        runs = [await cases(accel, key, images, files) for accel in accels]
    print(json.dumps({"version": portable.LEGACY, "runs": runs}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
