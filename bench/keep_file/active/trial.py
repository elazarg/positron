"""Exercise multiple file saves and drop the simulated cache with the editor open."""

from dataclasses import asdict

from bench.keep_file import reader
from bench.keep_file.local.trial import EXIT, machine, open_editor, order, stats
from bench.keep_file.power import trial as end
from bench.keep_file.trial import AGAIN, CHOOSE, SELECTED, digest, first_save
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, put, record, visible
from bench.portable_boot.observe import Screen, wait

from .probe import CASES, FAILURES, HELD, SYNC, Probe

PROMPT = "Sync USB?    R  Restart    P  Power off    Esc  Cancel"


def initial(note, label):
    note = put(note, screen.FIRST, record(note, screen.FIRST, label, "sun", 3))
    return put(note, screen.REVISION, record(note, screen.REVISION, label))


def cut(app, raw, case, *, storage=fixture):
    with storage(raw) as backend:
        disk = backend.disk
        with machine(app, raw, backend) as (vm, row):
            writer, prior = open_editor(app, vm, None, case)
            internal = stats(vm)[1]
            index = len(disk.log)
            vm.press(*"sun", "f3", "f4", "f2")
            visible(vm, SELECTED, "sun", cursor=3)
            end.unchanged(vm, disk, index)
            blank = app.notebook(raw)
            first, original = Probe(app, vm, backend, "initial").save(
                raw, initial(blank, writer), "f3", screen.CHECKED, "sun", 3
            )
            vm.press(*"rise", *(["left"] * 4))
            visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.EDITED)
            screen.counted(vm, backend, screen.EARLIER, "sunrise", "full")
            target = first_save(blank, writer)
            second, expected = Probe(app, vm, backend, case).save(
                original,
                target,
                "f4",
                screen.EARLIER,
                "sunrise",
                3,
                snapshot=app.out / f"{case}.png",
            )
            continuing = None
            if case in FAILURES:
                continuing = "sunrisexd"
            elif case not in HELD:
                continuing = "sun rise"
                if case != "typing":
                    vm.press("spc")
                visible(
                    vm, screen.EARLIER, "sun rise", cursor=4, checkpoint=screen.EDITED
                )
                screen.counted(vm, backend, screen.EARLIER, "sun rise", "full")
            check(
                vm.qmp.status()["running"] and order(vm) == prior, "Unexpected reboot"
            )
            check(stats(vm)[1] == internal, "Read internal disk during save")
            index = len(disk.log)
            loss = disk.lose_cache()
            stick = vm.stick
            durable = stick.read_bytes()
            check(
                durable == expected
                and loss["bytes"] == (9728 if case in ("error", "before") else 0),
                "Unexpected loss after checkpoint",
            )
        end.detached(backend, index, stick, durable)
    row.update(
        case=case,
        writer=writer,
        first=first,
        second=second,
        durable=digest(durable),
        internal_reads_during_editing=0,
        lost_bytes=loss["bytes"],
        file_durable=digest(app.notebook(durable)),
        survived=asdict(
            reader.recover(app.notebook(durable), app.identity, app.binding)
        ),
        still_typing=continuing,
        bank=digest(durable[app.at : app.start]),
    )
    return row, durable


def resume(app, vm, backend, case, raw, note, writer, row):
    disk = backend.disk
    index = len(disk.log)
    vm.press("spc", "f4", "f3")
    visible(vm, screen.RECOVERED, "sun rise", cursor=4, checkpoint=CHOOSE)
    vm.press("f2")
    visible(vm, screen.RECOVERED, "sun rise", cursor=4, checkpoint=AGAIN)
    end.unchanged(vm, disk, index)
    data = record(note, screen.FIRST, writer, "sun rise", 4, generation=3)
    third, durable = Probe(app, vm, backend, "resume").save(
        raw, put(note, screen.FIRST, data), "f4", screen.RECOVERED, "sun rise", 4
    )
    row.update(third=third)
    if case == "cut":
        vm.press("esc")
        visible(vm, screen.RECOVERED, "sun rise", checkpoint=EXIT)
        vm.press("d")
        wait(vm.capture, Screen.home, "ordinary portable map", 35)
        row.update(portable_map=True)
    else:
        end.confirm(vm, disk, screen.RECOVERED, "sun rise", 4, SYNC, prompt=PROMPT)
        vm.press("p")
        row.update(guest_event=end.event(vm, "SHUTDOWN"))
        check(vm.qmp.status()["status"] == "shutdown", "No shutdown")
    return durable


def reopen(app, raw, case, *, storage=fixture):
    """Only the bytes already persisted by the first VM reach this one."""
    note = app.notebook(raw)
    before = reader.recover(note, app.identity, app.binding)
    check(before.complete, "Unexpected journal on restart")
    cp = before.checkpoint
    with storage(raw) as backend:
        disk = backend.disk
        with machine(app, raw, backend) as (vm, row):
            writer, prior = open_editor(app, vm, cp, f"reopen-{case}")
            index = len(disk.log)
            internal = stats(vm)[1]
            state = screen.SURVIVED if cp.draft == cp.confirmed else screen.RECOVERED
            vm.press("f4", "f3")
            visible(vm, state, cp.draft, cursor=cp.cursor, checkpoint=CHOOSE)
            screen.counted(vm, backend, state, cp.draft, "full")
            end.unchanged(vm, disk, index)
            vm.no_writes(raw)
            row.update(
                opened=asdict(before),
                boot=writer,
                file_opened=digest(note),
                before_selection_writes=0,
            )
            durable = raw
            if case in ("cut", "typing"):
                durable = resume(app, vm, backend, case, raw, note, writer, row)
            check(order(vm) == prior, "Boot selection changed")
            check(stats(vm)[1] == internal, "Internal read after opening notebook")
            at = len(disk.log)
            loss = disk.lose_cache()
            stick = vm.stick
            check(
                stick.read_bytes() == durable and not loss["bytes"], "Unexpected loss"
            )
            row.update(
                internal_reads_during_editing=0,
                bank=digest(durable[app.at : app.start]),
                durable=digest(durable),
                lost_bytes=loss["bytes"],
                file_durable=digest(app.notebook(durable)),
            )
        end.detached(backend, at, stick, durable)
    return row, durable


def scenario(app, raw):
    runs = []
    for case in CASES:
        print(app.accel, case, flush=True)
        row, disk = cut(app, raw, case)
        cold, final = reopen(app, disk, case)
        check(
            row["durable"] == cold["original"] and row["survived"] == cold["opened"],
            "Different medium on restart",
        )
        print(
            " ",
            row["second"]["elapsed_ms"],
            "ms",
            row["lost_bytes"],
            "lost",
            cold["opened"]["checkpoint"],
            flush=True,
        )
        runs.append(dict(row, cold=cold))
    return runs, final, []
