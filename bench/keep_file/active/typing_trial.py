"""Check what the one-stick editor saved and which keys it accepted meanwhile."""

import argparse
import json
import secrets
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bench.keep_file import reader
from bench.keep_file.active import build, probe
from bench.keep_file.active.probe import SYNC
from bench.keep_file.active.trial import initial, reopen
from bench.keep_file.build import SIZE
from bench.keep_file.local.runner import prepare
from bench.keep_file.local.trial import machine, open_editor, order, stats
from bench.keep_file.power import trial as end
from bench.keep_file.trial import SELECTED, Trial, audit, digest, traffic
from bench.keep_media import typing_trial as keyboard
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, put, record, visible
from bench.portable_boot import drivers
from bench.portable_boot.observe import CYAN, wait
from harness.x86_boot import OVMF

# The same text and cadence as the two-stick test. Each pause applies to
# a distinct backend request, while the USB keyboard shares the controller.
CASES = {
    "fast": (0, 0),
    "first": (8, 0.55),
    "raw": (8, 0.55),
    "post": (8, 0.55),
    "file": (5, 0.55),
    "bank": (8, 0.55),
    "short": (1, 0.65),
    "long": (1, 1.1),
}


class SlowDisk:
    def __init__(self, disk, app, name):
        self.disk, self.app, self.name = disk, app, name
        self.remaining, self.delay = CASES[name]
        self.raw = False
        self.flushed = False
        self.read_disk, self.flush_disk = disk.read, disk.flush

    def pause(self, op):
        if self.remaining:
            self.remaining -= 1
            self.disk.arm(
                [{"op": op, "index": 0, "action": "delay", "seconds": self.delay}]
            )

    def read(self, at, size):
        if not at:
            self.raw = True
        if self.raw:
            phase = "post" if self.flushed else "raw"
        elif self.app.start <= at < self.app.start + SIZE:
            phase = "file"
        elif self.app.at <= at < self.app.start:
            phase = "bank"
        else:
            phase = None
        if self.name == phase or (self.name == "first" and phase == "raw"):
            self.pause("read")
        return self.read_disk(at, size)

    def flush(self):
        if self.name in ("short", "long"):
            self.pause("flush")
        self.flushed = True
        return self.flush_disk()

    def finish(self):
        check(
            self.raw and self.flushed and not self.remaining, "Missed a planned delay"
        )


def legible(s):
    # A QMP capture can land partway through a GOP repaint.
    try:
        return bool(keyboard.decode(s))
    except ValueError:
        return False


def type_keys(vm, start):
    times = []
    for i, key in enumerate(keyboard.KEYS):
        tick = time.monotonic()
        times.append(round((tick - start) * 1000))
        vm.press(key)
        if i == 15:
            half = wait(vm.capture, legible, "readable mid-save text", timeout=1)
        time.sleep(max(0, keyboard.PERIOD - (time.monotonic() - tick)))
    wait(vm.capture, lambda s: not keyboard.waiting(s), "storage completion", timeout=8)
    time.sleep(0.5)
    vm.press("minus")
    time.sleep(0.2)
    vm.press("f6")
    return times, half


def enter(vm, name, folder, control):
    first = name == "first"
    draft = "sun" if first else "sunrise"
    start = time.monotonic()
    vm.press("f3" if first else "f4")
    if name != "fast":
        wait(vm.capture, keyboard.waiting, "save in progress")
    times, half = type_keys(vm, start)
    # A control guest can lose even the end marker or F6. Take the
    # same timed observation in both builds, including those failures.
    time.sleep(0.6)
    final = wait(vm.capture, legible, "readable draft after typing", timeout=1)
    elapsed = round((time.monotonic() - start) * 1000)
    vm.save(folder / f"{name}.png")
    active = keyboard.waiting(half)
    progress, text = keyboard.decode(half), keyboard.decode(final)
    exact = text == draft + keyboard.KEYS + "-"
    stopped = final.says(16, final.h - 47, end.STOPPED, CYAN)
    print(" ", progress, text, "stopped" if stopped else "ready", flush=True)
    check(text.startswith(draft), "Missing draft")
    check(final.says(232, 57, "sun".ljust(16)), "Changed initial revision")
    check(
        stopped or final.says(16, final.h - 47, screen.EARLIER, CYAN),
        "Unexpected revision status",
    )
    counted = final.says(
        16,
        final.h - 17,
        screen.COUNT + f"    {len(text)} characters / 1 line    Checked locally (full)",
    )
    warning = end.STOP if control else probe.RETRY
    check(
        final.says(16, final.h - 32, warning if stopped else screen.EDITED),
        "Edits shown as saved",
    )
    if not control:
        check(exact, "Dropped or repeated input")
        check(counted, "Missing or incorrect count")
        check(stopped == (name == "long"), "Unexpected device status")
        if CASES[name][0] > 1:
            check(
                active
                and progress.startswith(draft + "a")
                and (draft + keyboard.KEYS[:16]).startswith(progress),
                "No edit during save",
            )
            check(
                half.says(half.w - 130, half.h - 32, "Edit and count only", CYAN),
                "Missing busy hint",
            )
    return {
        "key_ms": times,
        "halfway": progress,
        "waiting": active,
        "live": text,
        "exact": exact,
        "counted": counted,
        "observed_ms": elapsed,
        "stopped": stopped,
    }


def exercise(app, raw, name, control):
    with fixture(raw) as backend:
        disk = backend.disk
        with machine(app, raw, backend) as (vm, row):
            writer, prior = open_editor(app, vm, None, "typing")
            reads = stats(vm)[1]
            vm.press(*"sun", "f2")
            visible(vm, SELECTED, "sun")
            note = initial(app.notebook(raw), writer)
            if name != "first":
                vm.press("f3")
                visible(vm, screen.CHECKED, "sun", checkpoint=SYNC, timeout=25)
                vm.press(*"rise")
                visible(
                    vm, screen.EARLIER, "sunrise", cursor=7, checkpoint=screen.EDITED
                )
                data = record(note, screen.SECOND, writer, "sunrise", 7, generation=2)
                note = put(note, screen.SECOND, data)
            slow = SlowDisk(disk, app, name)
            with (
                patch.object(disk, "read", slow.read),
                patch.object(disk, "flush", slow.flush),
            ):
                row.update(enter(vm, name, app.out, control))
            slow.finish()
            check(
                stats(vm)[1] == reads and order(vm) == prior,
                "Internal read or changed boot",
            )
            index = len(disk.log)
            events = disk.log[:index]
            delays = [
                [r["event"], r["offset"], r["length"]]
                for r in events
                if r.get("result", "").endswith("late")
            ]
            check(len(delays) == CASES[name][0], "Wrong delay count")
            ops = traffic([r for r in events if r["event"] == "write"])
            flushes = [r["result"] for r in events if r["event"] == "flush"]
            check(len(flushes) == (1 if name == "first" else 2), "Repeated sync")
            loss = disk.lose_cache()
            stick = vm.stick
            saved = stick.read_bytes()
            audit(raw, saved, app.start, note)
            check(not loss["bytes"], "Cached data at cut")
            row.update(
                case=name,
                writer=writer,
                writes=ops,
                sync=flushes,
                delays=delays,
                lost_bytes=loss["bytes"],
                durable=digest(saved),
                file_durable=digest(note),
                internal_reads_during_editing=0,
            )
        end.detached(backend, index, stick, saved)
    expected = reader.recover(note, app.identity, app.binding)
    cold, _ = reopen(app, saved, name)
    check(expected.complete and cold["original"] == row["durable"], "Changed medium")
    return dict(row, cold=cold)


def run(out, accelerators, control):
    identity = secrets.token_bytes(16)
    rows = []
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        raw, at, launcher, manifest = prepare(kit, identity, build.bundle)
        for accel in accelerators:
            folder = out / accel
            folder.mkdir()
            app = Trial(accel, key, kit, images[2], launcher, identity, at, folder)
            for name in CASES:
                print(accel, name, flush=True)
                rows.append(exercise(app, raw, name, control))
    return {
        "control": control,
        "build": manifest,
        "keys": keyboard.KEYS,
        "period_ms": round(1000 * keyboard.PERIOD),
        "delays": CASES,
        "update_offset": at,
        "binding": app.binding.hex(),
        "qemu": app.qemu,
        "ovmf": {
            n: digest((OVMF / f"OVMF_{n}_4M.fd").read_bytes()) for n in ("CODE", "VARS")
        },
        "runs": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument(
        "--control", action="store_true", help="observe input at e01270a7"
    )
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    accelerators = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    data = run(args.folder, accelerators, args.control)
    (args.folder / "trial.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
