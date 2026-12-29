"""Exercise keyboard restart, shutdown and refusal in a disposable USB guest."""

import argparse
import json
import time
from hashlib import sha256
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.trial import Trial, restored, select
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
from bench.portable_boot.observe import CYAN, wait
from harness.x86_boot import OVMF

PROMPT = "End session?    P  Power off    R  Restart    Esc  Cancel"
DIRTY = "Unsaved changes    /    Esc  Back to editor"
STALE = "Last storage check failed    /    F10  Try again"
FAILED = "Storage check failed    /    Session still open"
SYNC = "USB did not finish    /    Session still open"
STOPPED = "USB stopped    /    Edits in RAM"


def ask(vm, state, text, message=PROMPT):
    wait(
        vm.capture,
        lambda s: s.says(s.w - 112, s.h - 17, "F10  End session", CYAN),
        "power key",
    )
    vm.press("f10")
    visible(vm, state, text, checkpoint=message)


def event(vm, expected):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        for e in vm.qmp.events(0.2):
            if e["event"] in ("RESET", "SHUTDOWN"):
                reason = "guest-" + expected.lower()
                check(
                    e["event"] == expected
                    and e["data"].get("guest") is True
                    and e["data"]["reason"] == reason,
                    f"Unexpected power event {e}",
                )
                return {"event": expected, "guest": True, "reason": reason}
    raise TimeoutError(f"No guest {expected} event")


def unchanged(vm, disk, index):
    check(len(disk.log) == index, "A cancelled request touched the disk")
    check(vm.qmp.status()["running"], "Guest stopped")
    check(
        not any(e["event"] in ("RESET", "SHUTDOWN") for e in vm.qmp.events()),
        "Unexpected reset",
    )


def lifecycle(app, backend):
    disk = backend.disk
    with app.boot("keyboard", backend, allow_reset=True) as vm:
        writer = visible(vm, screen.AVAIL, timeout=25)
        select(vm)
        vm.press("f3", *"rise", *["left"] * 4)
        visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.EDITED)
        index = len(disk.log)
        ask(vm, screen.EARLIER, "sunrise", DIRTY)
        vm.press("p")
        visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.EDITED)
        unchanged(vm, disk, index)
        vm.press("f4")
        visible(vm, screen.EARLIER, "sunrise", checkpoint=screen.SAVED)
        index = len(disk.log)
        ask(vm, screen.EARLIER, "sunrise")
        vm.save(app.folder / "menu.png")
        vm.press("esc")
        visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.SAVED)
        unchanged(vm, disk, index)

        # Fail the final revision read after the user has seen the menu.
        ask(vm, screen.EARLIER, "sunrise")
        disk.arm([{"op": "read", "index": 5, "action": "error"}])
        vm.press("r")
        visible(vm, STALE, "sunrise", cursor=3, checkpoint=FAILED)
        check(
            disk.log[-1]["offset"] == REVISION * screen.BLOCK
            and disk.log[-1]["result"].startswith("error"),
            "Missed final revision read",
        )
        vm.press("f6")
        visible(
            vm,
            STALE,
            "sunrise",
            report=screen.COUNT + "    7 characters / 1 line    Checked locally (full)",
        )
        ask(vm, STALE, "sunrise")
        vm.press("r")
        reset = event(vm, "RESET")
        second = restored(vm, writer, screen.RECOVERED, "sunrise")
        vm.press("spc", "f4")
        visible(vm, screen.RECOVERED, "sun rise", checkpoint=screen.SAVED, cursor=4)
        ask(vm, screen.RECOVERED, "sun rise")
        disk.arm([{"op": "flush", "index": 0, "action": "error"}])
        vm.press("p")
        visible(vm, screen.RECOVERED, "sun rise", cursor=4, checkpoint=SYNC)
        check(
            disk.log[-1]["event"] == "flush"
            and disk.log[-1]["result"].startswith("error"),
            "Missed final sync",
        )
        vm.save(app.folder / "failed-sync.png")
        ask(vm, screen.RECOVERED, "sun rise")
        vm.press("p")
        power = event(vm, "SHUTDOWN")
        vm.wait_for_exit(8)
    expected = put(app.empty, REVISION, record(app.empty, REVISION, writer))
    expected = put(
        expected, SECOND, record(expected, SECOND, writer, "sunrise", 3, generation=2)
    )
    expected = put(
        expected, FIRST, record(expected, FIRST, second, "sun rise", 4, generation=3)
    )
    row = app.boots[-1]
    check(row["writes"] == 8 and not row["cache_lost"], "Unexpected write or loss")
    row.update(
        writer=writer,
        second=second,
        events=[reset, power],
        dirty_operations=0,
        cancel_operations=0,
        disk_sha256=audit(backend, expected),
    )
    return second, expected


def replacement(app, backend, writer, expected):
    # A fresh QEMU sees only the retained bytes. Replace the marker while the
    # user is deciding. The remaining controller must not touch another slot.
    with app.boot("power-on", backend, allow_reset=True) as vm:
        reader = restored(vm, writer, screen.RECOVERED, "sun rise")
        vm.save(app.folder / "power-on.png")
        ask(vm, screen.RECOVERED, "sun rise")
        changed = bytearray(expected)
        changed[8] ^= 1
        with Path(backend.disk.path).open("r+b") as f:
            f.seek(8)
            f.write(changed[8:9])
        index = len(backend.disk.log)
        vm.press("p")
        visible(vm, STOPPED, "sun rise", checkpoint=FAILED)
        vm.press("x")
        visible(vm, STOPPED, "sun xrise", cursor=5)
        operations = backend.disk.log[index:]
        check(
            len(operations) == 1
            and operations[0]["event"] == "read"
            and operations[0]["offset"] == 0
            and operations[0]["length"] == screen.BLOCK,
            "Read beyond changed volume marker",
        )
    app.no_writes(backend, changed)
    app.boots[-1].update(
        reader=reader,
        recovered="sun rise",
        cursor=4,
        confirmed="sun",
        before_change=sha256(expected).hexdigest(),
        after_change="sun xrise",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    app = Trial(args.accel, args.folder, True)
    with fixture(app.empty) as backend:
        writer, expected = lifecycle(app, backend)
        replacement(app, backend, writer, expected)
    result = {
        "accelerator": app.accel,
        "qemu": app.qemu,
        "ovmf": {
            name: sha256((OVMF / f"OVMF_{name}_4M.fd").read_bytes()).hexdigest()
            for name in ("CODE", "VARS")
        },
        "build": app.metadata,
        "boots": app.boots,
    }
    (args.folder / "trial.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
