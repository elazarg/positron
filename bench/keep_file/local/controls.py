"""Check the other routes on copies of the same simulated USB."""

from unittest.mock import patch

from bench.boot_cycle import operator
from bench.boot_cycle import rehearse as boot
from bench.dev_cycle import rehearse
from bench.keep_file import build as base
from bench.keep_file.power import trial as end
from bench.keep_file.trial import (
    DISCARD,
    OFFLINE,
    audit,
    digest,
    edit,
    first_save,
    traffic,
)
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, visible
from bench.keep_radio.trial import consumed
from bench.portable_boot.observe import Screen, wait
from tools.boot_cycle import build as slots

from .trial import machine, menu, stats


def cut(app, raw):
    """Cut power immediately after the same F4 readback, before opening the power menu."""
    with fixture(raw) as backend:
        disk = backend.disk
        with machine(app, raw, backend) as (vm, row):
            wait(vm.capture, menu, "notebook choice", 45)
            vm.press("n")
            writer = visible(vm, screen.AVAIL, timeout=35)
            before = stats(vm)
            edit(vm, None)
            live = disk.read(0, len(raw))
            audit(raw, live, app.start, first_save(app.notebook(raw), writer))
            check(
                stats(vm)[1] == before[1] and not before[0],
                "Unexpected activity before cut",
            )
            ops = traffic(disk.log)
            check(
                all(op[0] == "write" for op in ops), "Unexpected flush before power off"
            )
            index = len(disk.log)
            loss = disk.lose_cache()
            stick = vm.stick
            check(
                stick.read_bytes() == raw and loss["bytes"] == stats(vm)[0],
                "Unexpected cache policy",
            )
            row.update(
                case="cut",
                boot=writer,
                live=digest(live),
                prior_io=ops,
                lost_bytes=loss["bytes"],
                durable=digest(stick.read_bytes()),
            )
        end.detached(backend, index, stick, raw)
    return row


def flip(data, at):
    return data[:at] + bytes([data[at] ^ 1]) + data[at + 1 :]


def no_menu(s):
    check(not menu(s), "Offered local startup on an unrecognized profile")
    return s.home()


def ordinary(app, raw, case):
    offset = app.at + slots.payload(0) + 4096
    if case == "changed":
        # The inactive payload changes. Even the boots and markers are intact.
        raw = flip(raw, offset)
    elif case == "notebook":
        raw = flip(raw, app.start + 8)
    with fixture(raw) as backend, machine(app, raw, backend) as (vm, row):
        disk = backend.disk
        if case == "changed":
            wait(vm.capture, no_menu, "direct portable startup", 45)
        else:
            wait(vm.capture, menu, "notebook choice", 45)
            if case == "enter":
                vm.press("ret")
            elif case == "late":
                original = disk.read
                changed = False

                def read(at, n):
                    nonlocal changed
                    data = original(at, n)
                    if at <= offset < at + n:
                        changed = True
                        return flip(data, offset - at)
                    return data

                with patch.object(disk, "read", read):
                    vm.press("n")
                    wait(vm.capture, Screen.home, "changed selection", 45)
                check(changed, "Missing second bank check")
                row.update(second_read_changed=True)
            elif case == "notebook":
                vm.press("n")
                visible(vm, OFFLINE, timeout=35)
                vm.press("x", "f2", "f3", "f4", "f6")
                visible(
                    vm,
                    OFFLINE,
                    "x",
                    report=screen.COUNT
                    + "    1 character / 1 line    Checked locally (full)",
                )
                vm.press("esc")
                visible(vm, OFFLINE, "x", checkpoint=DISCARD)
                vm.press("d")
                row.update(ram_only=True)
            else:
                raise ValueError(case)
            wait(vm.capture, Screen.home, "portable startup", 45)
        vm.no_writes(raw)
        check(disk.read(0, len(raw)) == raw, "Control changed boot disk")
        row.update(case=case, portable_map=True)
    return row


async def dashboard(app, raw):
    """No key pressed on an otherwise eligible disk with the simulated radio."""
    with app.machine(raw) as env:
        radio, capture, _, stick, row = env
        op = await rehearse.dashboard(radio, capture)
        async with operator.maintenance(op, app.key, development=True) as job:
            status = await job.status()
            check(
                (status["slot"], status["kind"], status["sequence"])
                == (1, slots.KEEP, 2)
                and not status["seq_a"]
                and not status["selected"],
                "Unexpected default dashboard",
            )
        check(
            stick.read_bytes() == raw and not boot.stats(radio)[0],
            "Timeout wrote a block",
        )
        row.update(
            case="timeout",
            accelerator=app.accel,
            returned_slot=status["slot"],
            returned_sequence=status["sequence"],
        )
    return row


async def pending(app, raw):
    """A separately signed trial still belongs to the original selector."""
    image, meta = base.bundle(app.identity)
    record = slots.record(app.key, image, 3, 0, slots.TRIAL).ljust(512, b"\0")
    at = app.at + slots.payload(0)
    disk = bytearray(raw)
    disk[app.at + 512 : app.at + 1024] = record
    disk[at : at + len(image)] = image
    disk = bytes(disk)
    with app.machine(disk) as env, rehearse.live_radio(env[0]):
        _, _, vm, stick, row = env

        def editor(s):
            check(not menu(s), "Local option intercepted a signed trial")
            return s.note(" " * 12)

        wait(vm.capture, editor, "ordinary signed editor", 45)
        label = visible(vm, screen.AVAIL, cursor=0)
        opened = stick.read_bytes()
        consumed(disk, opened, app.at)
        row.update(
            case="pending",
            accelerator=app.accel,
            boot=label,
            consumed=digest(opened),
            trial_image=meta["sha256"],
        )
        await app.leave(env, screen.AVAIL, "")
    return row
