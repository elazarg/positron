"""Lose one checkpoint readback and try to keep editing in the same boot."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.trial import Trial, select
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
from harness.x86_boot import OVMF

FAILED = "Checkpoint failed    /    Revision withheld"
OLD = "Checkpoint unverified    /    Current edits in RAM"
PENDING = "Checkpoint unverified    /    F5  Check again"
RESUME = "Revision withheld    /    F3  Keep confirmed text"


def exercise(app, initial, control):
    name = "first" if initial else "later"
    draft, addition = ("sun", "rise") if initial else ("sunrise", "x")
    final = draft + addition
    with fixture(app.empty) as backend:
        disk = backend.disk
        with app.boot(name, backend) as vm:
            writer = visible(vm, screen.AVAIL, timeout=25)
            select(vm)
            if not initial:
                vm.press("f3", *"rise")
                visible(vm, screen.EARLIER, draft, checkpoint=screen.EDITED)
            disk.arm([{"op": "read", "index": 9 if initial else 7, "action": "error"}])
            vm.press("f3" if initial else "f4")
            before = (
                (FAILED if control else "Revision withheld")
                if initial
                else screen.EARLIER
            )
            message = (
                ("Local editing available" if initial else OLD) if control else PENDING
            )
            visible(vm, before, draft, checkpoint=message, confirmed="sun")
            sector = FIRST if initial else SECOND
            failed = disk.log[-1]
            check(
                failed["event"] == "read"
                and failed["result"].startswith("error")
                and failed["offset"] == sector * screen.BLOCK
                and failed["length"] == screen.LENGTH,
                "Fault missed the checkpoint readback",
            )
            start = len(disk.log)
            vm.press(*addition, "f5")
            after = before if control else RESUME if initial else screen.EARLIER
            visible(
                vm,
                after,
                final,
                checkpoint=message if control else screen.EDITED,
                confirmed="sun",
            )
            reads = disk.log[start:]
            check(all(r["event"] == "read" for r in reads), "F5 changed storage")
            sectors = [r["offset"] // screen.BLOCK for r in reads]
            check(
                sectors == ([] if control else [0, FIRST, 0, SECOND]),
                "Unexpected F5 reads",
            )
            # The live editor ignores storage keys while a save is busy.
            # Wait for the checkpoint and the first F3 before testing a repeat.
            vm.press("f4")
            saved = message if control else screen.SAVED
            visible(vm, after, final, checkpoint=saved, confirmed="sun")
            vm.press("f3")
            status = before if control else screen.EARLIER
            visible(vm, status, final, checkpoint=saved, confirmed="sun")
            repeated = len(disk.log)
            vm.press("f3")
            visible(vm, status, final, checkpoint=saved, confirmed="sun")
            check(len(disk.log) == repeated, "Repeat F3 touched storage")
            vm.save(app.folder / f"{name}.png")
        expected = put(app.empty, FIRST, record(app.empty, FIRST, writer, "sun", 3))
        if not initial or not control:
            expected = put(expected, REVISION, record(expected, REVISION, writer))
            expected = put(
                expected,
                SECOND,
                record(expected, SECOND, writer, "sunrise", 7, generation=2),
            )
        if not initial and not control:
            expected = put(
                expected, FIRST, record(expected, FIRST, writer, final, 8, generation=3)
            )
        row = app.boots[-1]
        writes = (2 if initial else 6) if control else (6 if initial else 8)
        check(
            row["writes"] == writes and not row["cache_lost"],
            "Unexpected write or loss",
        )
        row.update(
            writer=writer,
            before=before,
            after_f5=after,
            f5_sectors=sectors,
            draft=final,
            status=status,
            checkpoint=message if control else screen.SAVED,
            disk_sha256=audit(backend, expected),
        )
        with app.boot(name + "-restart", backend) as vm:
            saved = draft if control else final
            state = screen.MISSING if control and initial else screen.RECOVERED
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
            check(reader != writer, "Boot label repeated")
            vm.press("f3", "f5")
            visible(vm, state, saved, confirmed="sun")
        app.no_writes(backend, expected)
        app.boots[-1].update(reader=reader, recovered=saved, status=state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument(
        "--control", action="store_true", help="expect the older editor to stay blocked"
    )
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    app = Trial(args.accel, args.folder, True)
    for initial in (True, False):
        exercise(app, initial, args.control)
    result = {
        "accelerator": app.accel,
        "control": args.control,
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
