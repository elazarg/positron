"""Take the same two disposable USB images through four firmware display modes."""

import argparse
import json
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.finish import ask, event
from bench.keep_media.fixture import fixture
from bench.keep_media.trial import Trial, select
from bench.keep_media.witness import audit, check, put, record, visible
from bench.portable_boot.observe import Screen

MODES = [(1280, 800), (1920, 1080), (1920, 1200), (1024, 768)]


def exercise(app, backend):
    expected = app.empty
    writer = None
    draft, cursor = "", 0
    for i, resolution in enumerate(MODES):
        name = f"{resolution[0]}x{resolution[1]}"
        with app.boot(
            name, backend, wired=True, allow_reset=True, resolution=resolution
        ) as vm:
            status = screen.RECOVERED if i else screen.AVAIL
            label = visible(
                vm,
                status,
                draft,
                cursor=cursor,
                origin=writer,
                confirmed="sun" if i else "",
                checkpoint=screen.FOUND if i else None,
                timeout=25,
            )
            frame = Screen(vm.capture())
            check(
                (frame.width, frame.height) == resolution, "Firmware substituted a mode"
            )
            check(label != writer, "Repeated boot identity")
            opened = {
                "boot": label,
                "origin": writer,
                "draft": draft,
                "cursor": cursor,
                "pixels": resolution,
                "canvas": [frame.w, frame.h],
                "scale": frame.scale,
            }
            if not i:
                select(vm)
                vm.press("f3")
                visible(vm, screen.CHECKED, "sun", checkpoint=screen.SAVED)
                for slot in (screen.FIRST, screen.REVISION):
                    text = "sun" if slot == screen.FIRST else ""
                    data = record(expected, slot, label, text, len(text))
                    expected = put(expected, slot, data)
                vm.press(*"rise", *["left"] * 4)
                draft, cursor, status = "sunrise", 3, screen.EARLIER
            elif i == 1:
                vm.press("spc")
                draft, cursor = "sun rise", 4
            elif i == 2:
                vm.press("end", "s")
                draft, cursor = "sun rises", 9
            if i < 3:
                visible(vm, status, draft, cursor=cursor, checkpoint=screen.EDITED)
                vm.press("f4")
                visible(vm, status, draft, cursor=cursor, checkpoint=screen.SAVED)
                writer = label
                slot = screen.FIRST if i == 1 else screen.SECOND
                data = record(expected, slot, label, draft, cursor, generation=i + 2)
                expected = put(expected, slot, data)
            index = len(backend.disk.log)
            vm.click(55, frame.h - 15)
            vm.mouse(0, -110)
            report = (
                screen.COUNT
                + f"    {len(draft)} characters / 1 line    Checked locally (full)"
            )
            visible(vm, status, draft, confirmed="sun", cursor=cursor, report=report)
            check(len(backend.disk.log) == index, "Count touched storage")
            vm.save(app.folder / f"{name}.png")
            ask(vm, status, draft)
            vm.press("p")
            power = event(vm, "SHUTDOWN")
            vm.wait_for_exit(8)
        row = app.boots[-1]
        check(row["writes"] == (6, 2, 2, 0)[i], "Unexpected number of writes")
        check(not row["cache_lost"], "Lost data at power-off")
        row.update(
            opened=opened,
            draft=draft,
            cursor=cursor,
            count=len(draft),
            shutdown=power,
            disk_sha256=audit(backend, expected),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    app = Trial(args.accel, args.folder, True)
    with fixture(app.empty) as backend:
        exercise(app, backend)
    (args.folder / "trial.json").write_text(
        json.dumps(app.recording(), indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
