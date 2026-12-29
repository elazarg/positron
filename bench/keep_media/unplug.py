"""Remove only the data stick while the USB keyboard and mouse share its controller."""

import argparse
import json
import time
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.finish import STOPPED, ask, event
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
from bench.portable_boot.observe import WHITE, wait

WAITING = "Waiting for USB storage"
DELAY = 0.8


def click_count(vm, disk, state, draft):
    index = len(disk.log)
    vm.click(55, 385)
    vm.mouse(0, -110)
    report = (
        screen.COUNT + f"    {len(draft)} characters / 1 line    Checked locally (full)"
    )
    visible(vm, state, draft, report=report)
    check(len(disk.log) == index, "Mouse count touched storage")
    return len(draft)


def moved(s):
    # The arrow was at (55, 275) after the first click. Distinguish actual
    # movement from a pointer that simply stayed visible through the fault.
    def white(x, y):
        i = 3 * ((s.top + s.scale * y) * s.width + s.left + s.scale * x)
        return s.pixels[i : i + 3] == bytes.fromhex(WHITE)

    return white(63, 309) and not white(56, 279)


def remove_during(vm, disk, op, index, sector):
    disk.arm([{"op": op, "index": index, "action": "delay", "seconds": DELAY}])
    start = time.monotonic()
    vm.press("f4")
    visible(vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=WAITING)
    # The editor can now repaint between commands. Its busy message can
    # precede the particular read or write we want to interrupt.
    while time.monotonic() - start < DELAY:
        if disk.log[-1].get("result", "").endswith("late"):
            break
        time.sleep(0.005)
    entry = disk.log[-1]
    check(
        entry["event"] == op
        and entry["index"] == index
        and entry["offset"] == sector * screen.BLOCK
        and entry["result"].endswith("late"),
        "Wrong delayed I/O",
    )
    key = time.monotonic()
    vm.press("x")
    vm.mouse(7, 30)
    # The input was issued. It cannot be painted during the synchronous call.
    visible(vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=WAITING)
    request = time.monotonic()
    check(request - start < DELAY, "Removal missed the delayed reply")
    vm.qmp.execute("device_del", id="workspace")
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        events = vm.qmp.events(0.1)
        if any(
            e["event"] == "DEVICE_DELETED" and e["data"].get("device") == "workspace"
            for e in events
        ):
            break
    else:
        raise TimeoutError("No removal event for the data stick")
    deleted = time.monotonic()
    visible(vm, STOPPED, "sun xrise", cursor=5, confirmed="sun")
    painted = time.monotonic()
    wait(vm.capture, moved, "mouse motion after storage removal")
    return {
        "event": "DEVICE_DELETED",
        "device": "workspace",
        "delay_ms": int(DELAY * 1000),
        "key_ms": round(1000 * (key - start)),
        "request_ms": round(1000 * (request - start)),
        "deleted_ms": round(1000 * (deleted - start)),
        "edit_seen_ms": round(1000 * (painted - start)),
    }


def exercise(app, name, op, index, sector):
    with fixture(app.empty) as backend:
        disk = backend.disk
        with app.boot(name, backend, wired=True) as vm:
            writer = visible(vm, screen.AVAIL, timeout=25)
            mice = vm.qmp.execute("query-mice")
            check(
                len(mice) == 1
                and mice[0]["current"]
                and mice[0]["name"] == "QEMU HID Mouse",
                "Unexpected pointing device",
            )
            select(vm)
            vm.press("f3", *"rise", *["left"] * 4, "f4")
            visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.SAVED)
            first = click_count(vm, disk, screen.EARLIER, "sunrise")
            vm.press("spc")
            visible(vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=screen.EDITED)
            unplug = remove_during(vm, disk, op, index, sector)
            vm.press("y", "f4", "z")
            visible(vm, STOPPED, "sun xyzrise", cursor=7)
            last = click_count(vm, disk, STOPPED, "sun xyzrise")
            vm.save(app.folder / f"{name}.png")
        expected = put(app.empty, FIRST, record(app.empty, FIRST, writer, "sun", 3))
        expected = put(expected, REVISION, record(expected, REVISION, writer))
        expected = put(
            expected,
            SECOND,
            record(expected, SECOND, writer, "sunrise", 3, generation=2),
        )
        if op == "write":
            third = record(expected, FIRST, writer, "sun rise", 4, generation=3)
            expected = put(
                expected, FIRST, third if name == "tail" else third[: screen.PREFIX]
            )
        row = app.boots[-1]
        check(
            row["writes"] == {"read": 6, "prefix": 7, "tail": 8}[name],
            "Unexpected writes",
        )
        row.update(
            writer=writer,
            unplug=unplug,
            mouse_counts=[first, last],
            draft="sun xyzrise",
            disk_sha256=audit(backend, expected),
        )
        with app.boot(name + "-restart", backend, wired=True, allow_reset=True) as vm:
            text = "sun rise" if name == "tail" else "sunrise"
            reader = restored(
                vm, writer, screen.RECOVERED, text, fallback=name == "prefix"
            )
            vm.save(app.folder / f"{name}-restart.png")
            again = click_count(vm, disk, screen.RECOVERED, text)
            ask(vm, screen.RECOVERED, text)
            vm.press("p")
            shutdown = event(vm, "SHUTDOWN")
            vm.wait_for_exit(8)
        app.no_writes(backend, expected)
        app.boots[-1].update(
            reader=reader,
            recovered=text,
            confirmed="sun",
            mouse_counts=[again],
            shutdown=shutdown,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    app = Trial(args.accel, args.folder, True)
    exercise(app, "read", "read", 1, FIRST)
    exercise(app, "prefix", "write", 0, FIRST)
    exercise(app, "tail", "write", 1, FIRST + 16)
    result = app.recording()
    result["devices"] = {
        "controller": "qemu-xhci",
        "i8042": False,
        "ports": ["boot", "workspace", "usb-kbd", "usb-mouse"],
    }
    (args.folder / "trial.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
