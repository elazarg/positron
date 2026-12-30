"""Return the fixture to its original QEMU port while the editor stays open."""

import argparse
import json
import time
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.finish import DIRTY, STOPPED
from bench.keep_media.fixture import fixture
from bench.keep_media.trial import Trial, select
from bench.keep_media.unplug import WAITING, click_count, remove_during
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

CHECKED = "USB checked    /    F4  Checkpoint draft and cursor"
FAILED = "USB check failed    /    F5  Check original USB again"
EXPECTED = [0, FIRST, 0, SECOND, 0, REVISION]
CASES = (
    "read",
    "flush",
    "prefix",
    "marker",
    "revision",
    "different",
    "unreadable",
    "twice",
)
ADVANCED = ("flush", "different", "twice")


def detach(vm, name):
    vm.qmp.execute("device_del", id=name)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if any(
            e["event"] == "DEVICE_DELETED" and e["data"].get("device") == name
            for e in vm.qmp.events(0.1)
        ):
            break
    else:
        raise TimeoutError(f"Missing removal of {name}")
    if name != "workspace":
        vm.qmp.execute("blockdev-del", **{"node-name": name})


def disconnected(backend):
    check(backend.wait_disconnected(5), "Old connection still active")
    check(not backend.disk.lose_cache()["bytes"], "Unexpected volatile data")
    # Give the firmware time to stop the driver on the old handle.
    time.sleep(1.2)


def insert(vm, backend, name):
    check(backend.wait_disconnected(0), "Already serving an image")
    backend.disk.restore_power()
    server = {"type": "inet", "host": "127.0.0.1", "port": str(backend.port)}
    node = {"driver": "nbd", "server": server}
    vm.qmp.execute("blockdev-add", driver="raw", file=node, **{"node-name": name})
    vm.qmp.execute(
        "device_add",
        driver="usb-storage",
        drive=name,
        id=name,
        bus="xhci.0",
        port="2",
        removable=True,
    )
    time.sleep(1.2)


def retained(empty, writer, case):
    base = put(empty, FIRST, record(empty, FIRST, writer, "sun", 3))
    base = put(base, REVISION, record(base, REVISION, writer))
    base = put(base, SECOND, record(base, SECOND, writer, "sunrise", 3, generation=2))
    third = record(base, FIRST, writer, "sun rise", 4, generation=3)
    if case in ADVANCED:
        return put(base, FIRST, third)
    if case == "prefix":
        return put(base, FIRST, third[: screen.PREFIX])
    return base


def alternative(volume, writer, case):
    if case == "marker":
        return volume[:8] + bytes([volume[8] ^ 1]) + volume[9:]
    if case == "revision":
        return put(volume, REVISION, record(volume, REVISION, writer, text="sky"))
    if case == "different":
        # Same owner, writer, text and sequence. Only the cursor differs.
        changed = record(volume, FIRST, writer, "sun rise", 3, generation=3)
        return put(volume, FIRST, changed)
    return volume


def reads(disk, start):
    operations = disk.log[start:]
    check(all(op["event"] == "read" for op in operations), "Unexpected I/O during F5")
    return [op["offset"] // screen.BLOCK for op in operations]


def interrupt(vm, backend, case, control):
    disk = backend.disk
    if case == "prefix":
        remove_during(vm, disk, "write", 0, FIRST)
    else:
        op, index = ("flush", 2) if case in ADVANCED else ("read", 1)
        start = len(disk.log)
        disk.arm([{"op": op, "index": index, "action": "delay", "seconds": 1.1}])
        vm.press("f4")
        visible(vm, STOPPED, "sun rise", cursor=4)
        delays = [
            (r["event"], r["index"])
            for r in disk.log[start:]
            if r.get("result", "").endswith("late")
        ]
        check(delays == [(op, index)], "Wrong timeout")
        # The timed-out interface is still owned. F5 cannot revive it.
        start = len(disk.log)
        vm.press("x", "f5", "f4")
        visible(
            vm, STOPPED, "sun xrise", cursor=5, checkpoint=None if control else FAILED
        )
        check(not reads(disk, start), "Retried on a stopped binding")
        detach(vm, "workspace")
    disconnected(backend)


def reject(app, vm, backend, case, volume):
    disk = backend.disk
    insert(vm, backend, "other")
    if case == "unreadable":
        disk.arm([{"op": "read", "index": 3, "action": "error"}])
    start = len(disk.log)
    vm.press("f5", "v")
    visible(vm, STOPPED, "sun xvrise", cursor=6, checkpoint=FAILED, confirmed="sun")
    vm.save(app.folder / f"{case}-refused.png")
    vm.press("f4", "f2", "f3", "backspace")
    visible(vm, STOPPED, "sun xrise", cursor=5, checkpoint=FAILED)
    observed = reads(disk, start)
    count = {"marker": 1, "revision": 6, "different": 4, "unreadable": 4}[case]
    check(observed == EXPECTED[:count], f"Wrong rejected probe {observed}")
    if case == "unreadable":
        check(disk.log[-1]["result"].startswith("error"), "Read error missed")
    result = disk.log[-1]["result"]
    detach(vm, "other")
    disconnected(backend)
    writes = sum(r["event"] == "write" for r in disk.log)
    check(not writes, "Wrote to a replacement")
    return {
        "sectors": observed,
        "last_read": result,
        "writes": writes,
        "disk_sha256": audit(backend, volume),
    }


def unsaved(vm):
    visible(vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=CHECKED)
    vm.press("f10")
    visible(vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=DIRTY)
    vm.press("esc")


def first_return(vm, backend, volume):
    # Both the text and cursor match the interrupted write exactly.
    vm.press("backspace")
    visible(vm, STOPPED, "sun rise", cursor=4)
    insert(vm, backend, "earlier")
    start = len(backend.disk.log)
    vm.press("f5")
    unsaved(vm)
    probe = reads(backend.disk, start)
    check(probe == EXPECTED, "Unexpected first check")
    detach(vm, "earlier")
    disconnected(backend)
    audit(backend, volume)
    return probe


def exercise(app, case, control):
    advanced = case in ADVANCED
    with fixture(app.empty) as backend:
        disk = backend.disk
        with app.boot(case, backend, wired=True) as vm:
            writer = visible(vm, screen.AVAIL, timeout=25)
            select(vm)
            vm.press("f3", *"rise", *["left"] * 4, "f4")
            visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.SAVED)
            if case == "prefix":
                click_count(vm, disk, screen.EARLIER, "sunrise")
            vm.press("spc")
            visible(vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=screen.EDITED)
            interrupt(vm, backend, case, control)
            expected = retained(app.empty, writer, case)
            before = audit(backend, expected)
            rejected = None
            if case in ("marker", "revision", "different", "unreadable"):
                volume = alternative(expected, writer, case)
                with fixture(volume) as other:
                    rejected = reject(app, vm, other, case, volume)
            twice = case == "twice"
            prior = first_return(vm, backend, expected) if twice else []
            live_text, caret = ("sun rise", 4) if twice else ("sun xrise", 5)
            # Only the guest has written the original. Reuse the same file
            # and server after discarding the old connection's cache.
            insert(vm, backend, "returned")
            # Reappearance alone cannot resume saving.
            start = len(disk.log)
            vm.press("f4", "f3")
            visible(vm, STOPPED, live_text, cursor=caret)
            check(not reads(disk, start), "Reappearance granted a write")
            if not control:
                disk.arm(
                    [{"op": "read", "index": 5, "action": "delay", "seconds": 0.55}]
                )
            start = len(disk.log)
            vm.press("f5")
            if not control:
                visible(vm, STOPPED, live_text, cursor=caret, checkpoint=WAITING)
            if twice:
                unsaved(vm)
                vm.press("x")
            vm.press("y")
            draft = "sun xyrise"
            status = STOPPED if control else screen.EARLIER
            check_message = None if control else CHECKED
            label = visible(
                vm, status, draft, cursor=6, checkpoint=check_message, confirmed="sun"
            )
            check(label == writer, "Editor rebooted during the probe")
            probe = reads(disk, start)
            check(
                probe == ([] if control else EXPECTED), f"Unexpected F5 reads {probe}"
            )
            if not control:
                check(disk.log[-1]["result"].endswith("late"), "Missed the last read")
            vm.save(app.folder / f"{case}.png")
            start = len(disk.log)
            vm.press("f4")
            visible(
                vm,
                status,
                draft,
                cursor=6,
                checkpoint=None if control else screen.SAVED,
            )
            writes = [
                r["offset"] // screen.BLOCK
                for r in disk.log[start:]
                if r["event"] == "write"
            ]
            sector = SECOND if advanced else FIRST
            check(
                writes == ([] if control else [sector, sector + 16]),
                "Wrong resumed writes",
            )
            if not control:
                data = record(
                    expected, sector, writer, draft, 6, generation=4 if advanced else 3
                )
                expected = put(expected, sector, data)
        row = app.boots[-1]
        check(
            row["writes"]
            == 6 + (2 if advanced else int(case == "prefix")) + (0 if control else 2),
            "Unexpected extra writes",
        )
        row.update(
            writer=writer,
            retained=before,
            rejected=rejected,
            probe=probe,
            draft=draft,
            cursor=6,
            resumed_writes=writes,
            disk_sha256=audit(backend, expected),
        )
        saved = ("sun rise" if advanced else "sunrise") if control else draft
        cursor = (4 if advanced else 3) if control else 6
        if twice:
            row.update(first_probe=prior, unsaved_checks=2)
        with app.boot(case + "-restart", backend, wired=True) as vm:
            reader = visible(
                vm,
                screen.RECOVERED,
                saved,
                cursor=cursor,
                origin=writer,
                confirmed="sun",
                checkpoint=screen.FALLBACK
                if case == "prefix" and control
                else screen.FOUND,
                timeout=25,
            )
            check(writer != reader, "Boot identity repeated")
            vm.save(app.folder / f"{case}-restart.png")
        app.no_writes(backend, expected)
        app.boots[-1].update(
            reader=reader, recovered=saved, cursor=cursor, confirmed="sun"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument(
        "--control", action="store_true", help="observe the stopped binding at 63885ba7"
    )
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    app = Trial(args.accel, args.folder, True)
    for case in CASES[:3] if args.control else CASES:
        exercise(app, case, args.control)
    data = app.recording()
    data.update(control=args.control, i8042=False)
    (args.folder / "trial.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
