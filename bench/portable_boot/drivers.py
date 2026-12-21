"""Observe portable startup, optional files and explicit dashboard handoff."""

import argparse
import asyncio
import json
import select
import tempfile
import time
from pathlib import Path

from bench import touch_startup as startup
from bench.boot_cycle import media, recovery, rehearse
from bench.portable_boot import managed
from bench.portable_boot.guest import Guest, guest
from bench.portable_boot.observe import CYAN, DIM, GREEN, Screen, wait
from bench.portable_boot.upgrade import upgrade
from bench.x86_ble import check
from tools import (
    live_x86,
    portable,
    touch_media,
    touch_observer,
    x86_ble_kit,
    x86_media,
)
from tools.boot_cycle import build, drivers, release


def volume(files, arena, fw):
    items = (
        (portable.MOUSE_FILE, portable.MOUSE),
        (portable.NATIVE_FILE, portable.NATIVE),
    )
    return media.image(
        files[touch_media.BOOT],
        files[build.RESCUE],
        files[touch_media.PUBLIC],
        arena,
        files=fw,
        drivers=[(name, files[path]) for name, path in items if path in files],
    )


def disk(files, arena, fw):
    return volume(files, arena, fw)[0]


def installed(root, *, readback):
    """Use matching public bytes only. The guest receives a synthetic pairing file."""
    readonly = touch_media.mounted(root)
    old, files, arena = drivers.prepare(root)
    if readback:
        check(readonly, "Use a read-only remount for the readback test")
        drivers.verify(root, files, arena)
        files = {k: touch_media.readback(root / k) for k in files}
    else:
        drivers.preflight(root, old, files)
    fw = {
        Path(k).name: v
        for k, v in files.items()
        if k.endswith((".SFI", ".DDC", ".PIX"))
    }
    return files, arena, fw


def synthetic(key, *, cycle=False):
    live_x86.generate(key)
    public = live_x86.public(key)
    seal = build.marker(public, bytes(range(32)))
    receivers = [release.BASE, touch_observer.PREVIEW_SOURCE, release.TARGET]
    if cycle:
        receivers.append(release.PORTABLE)
    images = [build.desktop(key, receiver)[0] for receiver in receivers]
    arena = recovery.published(seal, key, images[1], images[2], trial=False)
    files = drivers.contents(
        {build.RESCUE: images[0], touch_media.PUBLIC: public}, seal
    )
    return images, (files, arena, x86_ble_kit.inputs(Path("/lib/firmware/intel")))


def status(s, pack, mouse=None):
    y = 82 + (s.h - 360) // 5
    return (
        s.says(16, 52, "Drivers", size=2)
        and s.says(268, y + 80, pack, GREEN if pack == "Available" else DIM, 2)
        and (mouse is None or s.says(268, y + 15, mouse, CYAN, 2))
    )


def ordinary(raw, accel, name, pack, mouse=None):
    with guest(raw, accel, 1280, 800, keyboard="usb", rdrand=False) as vm:
        wait(vm.capture, Screen.home, "portable startup", 40)
        vm.press("esc", "d", "4", "2", "esc", "d")
        wait(vm.capture, lambda s: status(s, pack, mouse), f"file status in {name}")
        vm.press("ret", "y", "r")
        wait(vm.capture, lambda s: status(s, pack, mouse), "remain portable")
        vm.press("esc", "esc")
        wait(vm.capture, lambda s: s.note("d42"), "local note survived")
        vm.no_writes(raw)
        return {
            "case": name,
            "pack": pack,
            "mouse": mouse,
            "note_retained": True,
            "disks_unchanged": True,
        }


def local(
    radio, capture, press, expected, pointer=None, screen=None, *, unchanged=None
):
    baseline = len(radio.commands) if unchanged else 0

    def sample():
        until = time.monotonic() + 8
        while select.select([radio.sock], [], [], 0.08)[0]:
            radio.handle()
            check(time.monotonic() < until, "Busy radio")
        check(
            not radio.advertising and len(radio.commands) == baseline,
            "Premature radio activity",
        )
        return capture()

    wait(sample, Screen.home, "portable startup on a laptop", 50)
    # Stay idle past the retired 3 s automatic handoff.
    time.sleep(3.2)
    wait(sample, Screen.home, "portable after idle")
    for key in ("esc", "d", "4", "2", "esc", "d"):
        press(key)
    if not expected:
        wait(sample, lambda s: status(s, "No hardware match"), "unsupported laptop")
        press("ret")
        press("y")
        wait(sample, lambda s: status(s, "No hardware match"), "decline unsupported")
    else:

        def available(s):
            y = 82 + (s.h - 360) // 5
            return (
                status(s, "Available")
                and s.says(118, y + 108, expected, CYAN)
                and (not pointer or s.says(268, y + 15, "Active", GREEN, 2))
            )

        wait(sample, available, "native dashboard offered")
        press("ret")
        press("ret")
        wait(
            sample,
            lambda s: s.says(42, s.h - 86, "Y   CONFIRM SWITCH", CYAN),
            "confirm",
        )
    press("esc")
    press("esc")
    wait(sample, lambda s: s.note("d42"), "cancel retained note")
    if expected:
        press("esc")
        press("d")
        current = wait(sample, available, "reopen drivers")
        if pointer:
            if screen:
                screen.parent.mkdir(parents=True, exist_ok=True)
                pointer.save(screen)
            pointer.click(current.w - 192, current.h - 92)
        else:
            press("ret")
        wait(
            sample,
            lambda s: s.says(42, s.h - 86, "Y   CONFIRM SWITCH", CYAN),
            "reconfirm",
        )
        if unchanged:
            usb, expected_disk = unchanged
            check(
                usb.read_bytes() == expected_disk, "Update consumed before confirmation"
            )
        if pointer:
            pointer.click(38, current.h - 92)
        else:
            press("y")


async def laptop(
    raw,
    accel,
    fw,
    profile,
    *,
    mismatch=False,
    mouse=False,
    unavailable=False,
    screen=None,
):
    revision = "ax211-alt" if mismatch else profile.revision
    with media.guest(
        accel, raw, files=fw, revision=revision, height=profile.height, mouse=mouse
    ) as (radio, capture, press, usb, internal):
        before = internal.read_bytes()
        pointer = Guest(radio.monitor, radio.work) if mouse else None
        local(
            radio, capture, press, None if mismatch else profile.name, pointer, screen
        )
        row = {
            "case": "wrong-port" if mismatch else profile.name,
            "idle_portable": True,
            "cancel_retained_note": True,
            "radio_commands_before_switch": 0,
        }
        if unavailable:
            wait(
                capture,
                lambda s: status(s, "Could not start"),
                "broken dashboard reported",
                8,
            )
            press("esc")
            press("esc")
            wait(capture, lambda s: s.note("d42"), "failed switch kept note")
            check(
                not radio.commands and not radio.advertising,
                "Radio activity after failure",
            )
            row.update(case="missing-dashboard", failed_switch_retained_note=True)
        elif not mismatch:
            if mouse:
                row.update(case="active-mouse", click_confirmed=True)
            op = await managed.dashboard(radio, capture, profile, release.TARGET)
            initial = startup.map_pixels(profile.viewport(capture()))
            press("tab")
            await asyncio.sleep(0.45)
            check(
                startup.map_pixels(profile.viewport(capture())) != initial,
                "No view switch",
            )
            press("tab")
            await asyncio.sleep(0.45)
            check(
                startup.map_pixels(profile.viewport(capture())) == initial, "Lost map"
            )
            check(not op.retries, "Dashboard retry")
            row.update(
                version=release.version(release.TARGET),
                tab=True,
                generation=13,
                retries=op.retries,
            )
        writes, _ = rehearse.stats(radio)
        check(
            not writes and usb.read_bytes() == raw and internal.read_bytes() == before,
            "Test media changed",
        )
        return row | {"disks_unchanged": True}


async def cases(accel, files, arena, fw, *, extra=False, screens=None):
    raw = disk(files, arena, fw)
    rows = []
    for profile in (startup.PREDATOR, startup.THINKPAD):
        rows.append(await laptop(raw, accel, fw, profile))
    rows.append(await laptop(raw, accel, fw, startup.PREDATOR, mismatch=True))
    rows.append(ordinary(raw, accel, "ordinary", "No hardware match", "Available"))
    app = files[touch_media.BOOT]
    rows.append(
        ordinary(
            x86_media.build(app), accel, "no-files", "Not installed", "Not installed"
        )
    )
    damaged = files.copy()
    damaged[portable.MOUSE] = files[portable.MOUSE] + b"x"
    damaged[portable.NATIVE] = b"x" + files[portable.NATIVE][1:]
    rows.append(
        ordinary(
            disk(damaged, arena, fw),
            accel,
            "damaged",
            "File check failed",
            "File check failed",
        )
    )
    if extra:
        screen = screens / accel / "native-drivers.png" if screens else None
        rows.append(
            await laptop(raw, accel, fw, startup.PREDATOR, mouse=True, screen=screen)
        )
        # No signed slots and a corrupt recovery payload. Return control to
        # the existing workspace instead of falling through to a second disk.
        broken = disk(
            files | {build.RESCUE: b"unavailable"}, build.blank(arena[:512]), fw
        )
        rows.append(await laptop(broken, accel, fw, startup.PREDATOR, unavailable=True))
    return {"accelerator": accel, "boots": rows}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--screens", type=Path, help="Synthetic dashboard offer only")
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--cycle",
        action="store_true",
        help="Rehearse a signed trial across five portable boots",
    )
    source.add_argument("--preview", type=Path)
    source.add_argument("--readback", type=Path)
    args = parser.parse_args()
    root = args.preview or args.readback
    if (root or args.cycle) and args.screens:
        parser.error("--screens applies to the synthetic startup test only")
    accels = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    mode = "readback" if args.readback else "preview" if args.preview else "synthetic"
    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / "guest.pem"
        if root:
            inputs = installed(root.resolve(strict=True), readback=bool(args.readback))
        else:
            images, inputs = synthetic(key, cycle=args.cycle)
        if args.cycle:
            mode = "synthetic cycle"
            raw, start = volume(*inputs)
            runs = []
            for accel in accels:
                cycle = await upgrade(
                    accel,
                    key,
                    images,
                    inputs[-1],
                    managed.dashboard,
                    entry=(raw, start, local),
                )
                runs.append({"accelerator": accel, **cycle})
        else:
            runs = [
                await cases(a, *inputs, extra=not root, screens=args.screens)
                for a in accels
            ]
    print(
        json.dumps(
            {"version": portable.VERSION, "source": mode, "runs": runs}, indent=2
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
