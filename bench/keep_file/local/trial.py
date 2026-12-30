"""Carry only the surviving USB bytes between radio-free cold boots."""

from contextlib import contextmanager
from dataclasses import asdict

from bench.boot_cycle import ovmf
from bench.keep_file import reader
from bench.keep_file.power import trial as end
from bench.keep_file.trial import (
    AGAIN,
    CHOOSE,
    audit,
    digest,
    edit,
    first_save,
    traffic,
)
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, put, record, visible
from bench.portable_boot.guest import WRITES, guest
from bench.portable_boot.observe import CYAN, GREEN, Screen, wait
from tools import x86_media

BOARD = ("q35", "qemu-xhci,addr=14.0,p2=8,p3=8", "VGA")
EXIT = "Continue usual startup?    D  Leave    Esc  Cancel"
STEPS = ("first", "error", "postread", "next", "leave")


def menu(s):
    y = s.h // 2 - 48
    return (
        s.says(16, y - 46, "Choose a session", size=2)
        and s.says(39, y + 24, "N", CYAN)
        and s.says(31, y + 51, "Notebook", size=2)
        and s.says(s.w - 16 - (s.w - 48) // 2 + 23, y + 24, "Enter", GREEN)
        and s.says(16, s.h - 32, "Usual startup in")
    )


def order(vm):
    return ovmf.selection((vm.work / "vars.fd").read_bytes())


def stats(vm):
    rows = vm.drive_stats()
    check(
        not any(rows["internal"][k] for k in WRITES), "Internal write/discard attempt"
    )
    check(
        not any(
            rows["stick"][k] for k in WRITES if k not in ("wr_operations", "wr_bytes")
        ),
        "USB write error or discard attempt",
    )
    return rows["stick"]["wr_bytes"], rows["internal"]["rd_bytes"]


@contextmanager
def machine(app, raw, backend, *, allow_reset=False):
    internal = x86_media.build(app.image)
    with guest(
        raw,
        app.accel,
        1920,
        1080,
        keyboard="usb",
        board=BOARD,
        internal=internal,
        backend=backend,
        no_shutdown=True,
        allow_reset=allow_reset,
    ) as vm:
        app.qemu = vm.qmp.greeting["QMP"]["version"]["qemu"]
        try:
            check(
                vm.qmp.execute("query-kvm")["enabled"] == (app.accel == "kvm"),
                "Wrong accelerator",
            )
            row = {"original": digest(raw), "accelerator": app.accel}
            yield vm, row
            writes, reads = stats(vm)
            check(
                (vm.work / "internal.img").read_bytes() == internal,
                "Internal disk changed",
            )
            selection = order(vm)
            check(
                selection["next"] is None and selection["order"][0] == selection["usb"],
                "Unexpected boot",
            )
            row.update(
                usb_write_bytes=writes,
                internal_read_bytes=reads,
                internal_identical=True,
                internal_write_or_discard_attempts=0,
                selection=selection,
            )
        except Exception:
            vm.save(app.out / "failure.png")
            raise


def open_editor(app, vm, before, step, *, written=0):
    wait(vm.capture, menu, "local boot prompt", 45)
    if step == "first":
        vm.save(app.out / "menu.png")
    prior = order(vm)
    vm.press("n")
    if before:
        label = visible(
            vm,
            screen.SURVIVED if before.draft == before.confirmed else screen.RECOVERED,
            before.draft,
            cursor=before.cursor,
            confirmed="sun",
            origin=before.writer,
            checkpoint=CHOOSE,
            timeout=35,
        )
        check(label != before.writer, "Old boot label")
        vm.save(app.out / f"{step}.png")
    else:
        label = visible(vm, screen.AVAIL, cursor=0, timeout=35)
    check(
        order(vm) == prior and stats(vm)[0] == written,
        "Automatic write or changed boot",
    )
    return label, prior


def revise(vm, backend, before, note, writer):
    disk = backend.disk
    state = screen.RECOVERED
    if before.draft == "sunrise":
        keys, text, cursor = ("spc",), "sun rise", 4
    else:
        check(before.draft == "sun rise" and before.cursor == 4, "Wrong earlier edit")
        keys, text, cursor = ("end", "s"), "sun rises", 9
    index = len(disk.log)
    vm.press(*keys, "f4", "f3")
    visible(vm, state, text, checkpoint=CHOOSE, cursor=cursor)
    vm.press("f2")
    visible(vm, state, text, checkpoint=AGAIN)
    vm.press("f2", "f4")
    visible(vm, state, text, checkpoint=CHOOSE, cursor=cursor)
    end.unchanged(vm, disk, index)
    vm.press("f2", "f4")
    visible(vm, state, text, cursor=cursor, checkpoint=screen.SAVED, confirmed="sun")
    screen.counted(vm, backend, state, text, "full")
    gen = before.generation + 1
    slot = screen.FIRST if gen % 2 else screen.SECOND
    return put(note, slot, record(note, slot, writer, text, cursor, generation=gen))


def leave(vm, backend, before):
    screen.counted(vm, backend, screen.RECOVERED, before.draft, "full")
    vm.press("esc")
    visible(vm, screen.RECOVERED, before.draft, checkpoint=EXIT)
    vm.press("d")
    wait(vm.capture, Screen.home, "ordinary portable map", 35)


def turn(app, raw, step):
    note = app.notebook(raw)
    cold = reader.recover(note, app.identity, app.binding)
    before = cold.checkpoint
    check(
        (cold.complete and step != "first")
        or (cold.revision == "empty" and step == "first"),
        "Bad input",
    )
    with fixture(raw) as backend:
        disk = backend.disk
        with machine(app, raw, backend) as (vm, row):
            label, prior = open_editor(app, vm, before, step)
            check(disk.read(0, len(raw)) == raw, "Open changed USB")
            internal = stats(vm)[1]
            row.update(
                step=step,
                boot=label,
                opened=asdict(cold),
                file_opened=digest(note),
                before_selection_writes=0,
            )
            if step == "leave":
                leave(vm, backend, before)
                vm.no_writes(raw)
                check(disk.read(0, len(raw)) == raw, "Exit changed media")
                at = len(disk.log)
                lost = disk.lose_cache()
                check(not lost["bytes"], "Unexpected cached writes")
                durable = raw
                row.update(portable_map=True, durable=digest(raw), lost_bytes=0)
            else:
                if step == "first":
                    edit(vm, None)
                    note = first_save(note, label)
                    state = screen.EARLIER
                else:
                    note = revise(vm, backend, before, note, label)
                    state = screen.RECOVERED
                live = disk.read(0, len(raw))
                audit(raw, live, app.start, note)
                new = reader.recover(note, app.identity, app.binding)
                check(new.complete, "Unexpected journal after editing")
                cp = new.checkpoint
                check(cp.writer == label, "Draft from another boot")
                end.confirm(vm, disk, state, cp.draft, cp.cursor, screen.SAVED)
                final = stats(vm)
                check(final[1] == internal, "Internal read while editing")
                case = step if step in ("error", "postread") else "power"
                ops = traffic(disk.log)
                shutdown = end.power(
                    vm,
                    disk,
                    vm.stick,
                    app.start,
                    raw,
                    live,
                    case,
                    draft=cp.draft,
                    cursor=cp.cursor,
                )
                check(stats(vm) == final, "Terminal write or internal read")
                at, durable, cut = end.cut(disk, vm.stick, live, raw, case)
                row.update(
                    prior_io=ops,
                    checked=asdict(new),
                    file_checked=digest(note),
                    editor_internal_reads=0,
                    live=digest(live),
                    **cut,
                    **shutdown,
                )
            check(order(vm) == prior, "Boot order changed")
            stick = vm.stick
        end.detached(backend, at, stick, durable)
    check(raw[app.at : app.start] == durable[app.at : app.start], "Update file changed")
    row.update(
        bank=digest(durable[app.at : app.start]),
        file_durable=digest(app.notebook(durable)),
        survived=asdict(
            reader.recover(app.notebook(durable), app.identity, app.binding)
        ),
    )
    return row, durable


def chain(app, raw):
    rows = []
    for step in STEPS:
        print(app.accel, step, flush=True)
        row, raw = turn(app, raw, step)
        if rows:
            check(
                row["opened"] == rows[-1]["survived"]
                and row["original"] == rows[-1]["durable"],
                "Changed the disk between boots",
            )
        print(" ", row["lost_bytes"], row["survived"]["checkpoint"], flush=True)
        rows.append(row)
    check(len({r["boot"] for r in rows}) == len(rows), "Repeated boot label")
    return rows, raw
