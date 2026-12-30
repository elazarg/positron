"""Rehearse startup with public bytes and disposable pairing on virtual media."""

import argparse
import asyncio
import json
import select
import tempfile
from hashlib import sha256
from pathlib import Path

from bench import touch_startup
from bench.boot_cycle import media, rehearse
from bench.input_lab.wire import check
from bench.portable_boot import drivers, managed, pointers
from bench.portable_boot.observe import Screen, wait
from tools import portable, touch_media, x86_media
from tools.boot_cycle import build, release

from . import medium, startup


def disk(files, arena, fw, trace, *, notebook=None):
    check(
        touch_media.PRIVATE not in files and len(trace) == 16,
        "Only public bytes and a temporary key",
    )
    return media.image(
        files[touch_media.BOOT],
        files[build.RESCUE],
        files[touch_media.PUBLIC],
        arena,
        files=fw,
        notebook=notebook,
        drivers=[
            (portable.MOUSE_FILE, files[portable.MOUSE]),
            (portable.NATIVE_FILE, files[portable.NATIVE]),
            (b"TRACE   KEY", trace),
        ],
    )


def keep_local(radio, capture, press, override):
    sent = 0

    def sample():
        nonlocal sent
        while select.select([radio.sock], [], [], 0.03)[0]:
            radio.handle()
        check(
            not radio.commands and not radio.advertising, "Unexpected Bluetooth start"
        )
        if override and sent < 50:
            press("p")
            sent += 1
        return capture()

    wait(sample, Screen.home, "portable map", 40)
    press("esc")
    press("4")
    press("2")
    wait(capture, lambda s: s.note("42"), "local edit")
    return {"local_edit": True, "radio_commands": len(radio.commands)}


async def check_boot(raw, fw, accel, case):
    board = touch_startup.THINKPAD if case == "thinkpad" else touch_startup.PREDATOR
    with media.guest(
        accel, raw, revision=board.revision, files=fw, height=board.height
    ) as vm:
        radio, capture, press, stick, internal = vm
        before = internal.read_bytes()
        if case == "dashboard":
            op = await managed.dashboard(radio, capture, board, release.TARGET)
            check(not op.retries, "Dashboard retry")
            result = {
                "generation": 13,
                "release": release.version(release.TARGET),
                "retries": op.retries,
            }
        else:
            result = keep_local(radio, capture, press, case == "portable")
        writes, reads = rehearse.stats(radio)
        check(
            not writes
            and before == internal.read_bytes()
            and stick.read_bytes() == raw,
            "Media changed during startup",
        )
        return {
            "case": case,
            **result,
            "unchanged": True,
            "internal_read_bytes": reads,
            "qemu": radio.monitor.greeting["QMP"]["version"]["qemu"],
        }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    path = parser.add_mutually_exclusive_group()
    path.add_argument("--preview", type=Path)
    path.add_argument("--readback", type=Path)
    path.add_argument("--candidate", action="store_true")
    parser.add_argument(
        "--tablet", action="store_true", help="Also check USB tablet selection"
    )
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    if args.preview or args.readback or args.candidate:
        if not args.backup:
            parser.error("Expected --backup")
        if args.candidate:
            mode = "candidate"
            _, wanted, files, manifest = medium.prepared(
                args.backup.resolve(strict=True)
            )
            arena = wanted[build.UPDATE]
        else:
            mode = "preview" if args.preview else "check"
            files, arena, manifest = medium.run(
                args.preview or args.readback, args.backup, mode
            )
        fw = {
            Path(n).name: data
            for n, data in files.items()
            if n.endswith((".SFI", ".DDC", ".PIX"))
        }
    else:
        mode = "synthetic"
        with tempfile.TemporaryDirectory() as tmp:
            _, (files, arena, fw) = drivers.synthetic(Path(tmp) / "sign.pem")
            files, manifest = startup.profile(files)
    raw, _ = disk(files, arena, fw, bytes(reversed(range(16))))
    results = {
        "source": "readback" if args.readback else mode,
        "entry": manifest,
        "runs": {},
    }
    for accel in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
        rows = results["runs"][accel] = []
        for case in ("dashboard", "thinkpad", "portable"):
            print(accel, case, flush=True)
            rows.append(await check_boot(raw, fw, accel, case))
        for case, image in (
            ("ordinary", raw),
            ("no-files", x86_media.build(files[touch_media.BOOT])),
        ):
            print(accel, case, flush=True)
            rows.append(
                drivers.ordinary(
                    image,
                    accel,
                    case,
                    "No hardware match" if case == "ordinary" else "Not installed",
                    "Available" if case == "ordinary" else "Not installed",
                )
            )
    if args.tablet:
        tablet = {
            "version": portable.VERSION,
            "entry": manifest["sha256"],
            "driver": sha256(files[portable.MOUSE]).hexdigest(),
            "runs": [
                pointers.exercise(raw, accel, "usb-tablet", None)
                for accel in results["runs"]
            ],
        }
        (args.output / "tablet.json").write_text(json.dumps(tablet, indent=2) + "\n")
    (args.output / "checks.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
