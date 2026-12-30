"""Read what a USB keyboard typed while its controller also served a slow disk."""

import argparse
import json
import string
import time
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.finish import STOPPED
from bench.keep_media.fixture import fixture
from bench.keep_media.trial import Trial, select
from bench.keep_media.unplug import WAITING
from bench.keep_media.witness import (
    FIRST,
    REVISION,
    SECOND,
    audit,
    check,
    put,
    record,
    visible,
)
from bench.portable_boot.observe import CYAN, Screen, wait

KEYS = string.ascii_lowercase + "012345"
PERIOD = 0.125
READS = [("read", i) for i in range(8)]
WRITE = [("flush", 0), ("write", 0), ("flush", 1), ("write", 1), ("flush", 2)]
CASES = {
    "fast": ([], 0),
    "first": (READS, 0.55),
    "later": (READS, 0.55),
    "write": (WRITE, 0.55),
    "within": ([("read", 1)], 0.8),
    "overdue": ([("read", 1)], 1.1),
    "late-sync": ([("flush", 2)], 1.1),
    "unplug": ([("read", 1)], 0.8),
}


def decode(s):
    """Decode all visible rows until a blank. The trial never types spaces."""
    result = ""
    for row in range(12):
        for col in range(48):
            glyphs = [
                c
                for c in KEYS + "- "
                if s.says(
                    (s.w - 576) // 2 + 12 * col,
                    100 + ((s.h - 165) // 12) * row,
                    c,
                    size=2,
                )
            ]
            check(len(glyphs) == 1, f"Unreadable text after {result!r}")
            if glyphs[0] == " ":
                return result
            result += glyphs[0]
    raise ValueError("Trial text filled the display")


def waiting(s):
    return s.says(16, s.h - 32, WAITING)


def counted(s):
    x = 16 + 6 * (len(screen.COUNT) + 4)
    return any(
        s.says(
            x + 6 * digits, s.h - 17, " characters / 1 line    Checked locally (full)"
        )
        for digits in (1, 2, 3)
    )


def type_while_saving(vm, name, start, folder):
    times = []
    for index, char in enumerate(KEYS):
        now = time.monotonic()
        times.append(round((now - start) * 1000))
        vm.press(char)
        if name == "unplug" and index == 3:
            check(time.monotonic() - start < CASES[name][1], "Removal missed delay")
            vm.qmp.execute("device_del", id="workspace")
        if index == 15:
            halfway = Screen(vm.capture())
            if name == "later":
                vm.save(folder / "halfway.png")
        time.sleep(max(0, PERIOD - (time.monotonic() - now)))
    if name == "unplug":
        check(
            any(
                e["event"] == "DEVICE_DELETED"
                and e["data"].get("device") == "workspace"
                for e in vm.qmp.events()
            ),
            "Missing data stick removal",
        )
    wait(vm.capture, lambda s: not waiting(s), "storage completion", timeout=8)
    # Let any buffered reports through before sending a separate end marker.
    time.sleep(0.5)
    vm.press("minus")
    time.sleep(0.2)
    vm.press("f6")
    return times, halfway


def exercise(app, name, control):
    first = name == "first"
    stopped = name == "unplug" or (name in ("overdue", "late-sync") and not control)
    status = STOPPED if stopped else screen.EARLIER
    draft = "sun" if first else "sunrise"
    requests, delay = CASES[name]
    with fixture(app.empty) as backend:
        disk = backend.disk
        with app.boot(name, backend, wired=True) as vm:
            writer = visible(vm, screen.AVAIL, timeout=25)
            select(vm)
            if not first:
                vm.press("f3", *"rise")
                visible(vm, screen.EARLIER, draft, cursor=7, checkpoint=screen.EDITED)
            begin = len(disk.log)
            disk.arm(
                [
                    {"op": kind, "index": i, "action": "delay", "seconds": delay}
                    for kind, i in requests
                ]
            )
            start = time.monotonic()
            vm.press("f3" if first else "f4")
            if delay:
                wait(vm.capture, waiting, "USB wait")
            else:
                visible(vm, screen.EARLIER, draft, checkpoint=screen.SAVED)
            times, halfway = type_while_saving(vm, name, start, app.folder)
            try:
                result = wait(
                    vm.capture,
                    lambda s: (
                        s.says(16, s.h - 47, status, CYAN)
                        and s.says(232, 57, "sun".ljust(16))
                        and counted(s)
                    ),
                    "revision and draft after typing",
                )
            finally:
                vm.save(app.folder / f"{name}.png")
            actual = decode(result)
            progress = decode(halfway)
            print("halfway", progress, "final", actual, flush=True)
            report = (
                screen.COUNT
                + f"    {len(actual)} characters / 1 line    Checked locally (full)"
            )
            check(result.says(16, result.h - 17, report), "Count disagrees with screen")
            check(
                actual.startswith(draft) and actual.endswith("-"),
                "Missing end marker or draft",
            )
            if not control or not delay:
                check(actual == draft + KEYS + "-", "Missing, reordered or extra keys")
            if name in ("first", "later", "write"):
                check(waiting(halfway), "Missed the pending write")
                if not control:
                    check(
                        progress.startswith(draft + "a")
                        and (draft + KEYS[:16]).startswith(progress),
                        "No edit during save",
                    )
                    check(
                        halfway.says(
                            halfway.w - 130, halfway.h - 32, "Edit and count only", CYAN
                        ),
                        "No busy key hint",
                    )
            if not control:
                message = "Checkpoint unverified" if stopped else screen.EDITED
                check(
                    result.says(16, result.h - 32, message),
                    "Late edit shown as saved",
                )
            delayed = [
                r for r in disk.log[begin:] if r.get("result", "").endswith("late")
            ]
            check(
                [(r["event"], r["index"]) for r in delayed] == requests,
                "Delay missed its requests",
            )
        # A late final flush took effect even when its answer timed out.
        saved = "sun" if first or (stopped and name != "late-sync") else draft
        expected = put(app.empty, FIRST, record(app.empty, FIRST, writer, "sun", 3))
        expected = put(expected, REVISION, record(expected, REVISION, writer))
        if saved != "sun":
            expected = put(
                expected,
                SECOND,
                record(expected, SECOND, writer, draft, 7, generation=2),
            )
        row = app.boots[-1]
        check(
            row["writes"] == (4 if saved == "sun" else 6) and not row["cache_lost"],
            "Unexpected write or loss",
        )
        row.update(
            writer=writer,
            key_ms=times,
            halfway=progress,
            waiting=waiting(halfway),
            draft=actual,
            status=status,
            removed=name == "unplug",
            disk_sha256=audit(backend, expected),
        )
        with app.boot(name + "-restart", backend, wired=True) as vm:
            state = screen.SURVIVED if saved == "sun" else screen.RECOVERED
            reader = visible(
                vm,
                state,
                saved,
                cursor=len(saved),
                origin=writer,
                confirmed="sun",
                checkpoint=screen.FOUND,
                timeout=25,
            )
            check(writer != reader, "Boot identity reused")
        app.no_writes(backend, expected)
        app.boots[-1].update(
            reader=reader, recovered=saved, cursor=len(saved), confirmed="sun"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument(
        "--control", action="store_true", help="observe the editor at 88aa6ec3"
    )
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    app = Trial(args.accel, args.folder, True)
    for name in CASES:
        exercise(app, name, args.control)
    result = app.recording()
    result.update(
        control=args.control, keys=KEYS, period_ms=round(PERIOD * 1000), i8042=False
    )
    (args.folder / "trial.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
