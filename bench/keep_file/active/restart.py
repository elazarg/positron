"""Request two firmware restarts on one USB, one VM and one set of variables."""

from dataclasses import asdict
from unittest.mock import patch

from bench.keep_file import reader
from bench.keep_file.build import SIZE
from bench.keep_file.local import runner
from bench.keep_file.local.trial import machine, open_editor, order, stats
from bench.keep_file.power import trial as end
from bench.keep_file.trial import AGAIN, CHOOSE, SELECTED, digest, first_save
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, put, record, visible
from tools.boot_cycle import build as slots

from . import build
from .probe import FAILURES, STOP, SYNC, Probe
from .recheck import Retry
from .trial import PROMPT, initial


class Power(Probe):
    def flush(self):
        # QEMU can flush the drive again when it stops. Record the first
        # sync before replying to the guest and count any additional ones.
        if self.started.is_set():
            return self.flush_disk()
        super().flush()

    def request(self, expected, state, checkpoint, text, cursor, *, prompt=PROMPT):
        vm, disk, case = self.vm, self.disk, self.case
        end.confirm(vm, disk, state, text, cursor, checkpoint, prompt=prompt)
        if case == "restart":
            vm.save(self.app.out / "restart.png")
        index = len(disk.log)
        before = stats(vm)
        self.arm()
        key = "p" if case == "off" else "r"
        event = None
        with (
            patch.object(disk, "read", self.read),
            patch.object(disk, "flush", self.flush),
        ):
            vm.press(key)
            if case in FAILURES:
                end.stopped(vm, disk, None, text, cursor, stop=STOP)
                vm.save(self.app.out / f"{case}-stopped.png")
            else:
                event = end.event(vm, "SHUTDOWN" if key == "p" else "RESET")
        trace = disk.log[index:]
        flushes = [r["result"] for r in trace if r["event"] == "flush"]
        check(not any(r["event"] == "write" for r in trace), "Power key issued a write")
        expected_result = {
            "error": "error injected, not applied",
            "late": "applied, answered 3 s late",
        }.get(case, "ok")
        check(flushes and flushes[0] == expected_result, "Wrong final sync")
        if key == "p":
            check(
                vm.qmp.status()["status"] == "shutdown" and set(flushes) == {"ok"},
                "No clean shutdown",
            )
        else:
            check(len(flushes) == 1, "Repeated terminal sync")
        check(
            self.before == self.live == self.applied == expected,
            "Unexpected data at terminal sync",
        )
        check(self.changed == (case in ("bank", "file")), "Missing mount fault")
        start = self.app.start
        raw = end.readback(self.raw, start)
        post = end.readback(self.post, start)
        bank = end.readback(self.fresh, self.app.at, slots.FILE_SIZE)
        note = end.readback(self.fresh, start)
        verified = case not in ("late", "error", "postread")
        check(raw == SIZE and post == (SIZE if verified else 0), "Wrong raw coverage")
        check(bank == (slots.FILE_SIZE if verified else 0), "Wrong boot file coverage")
        check(note < SIZE if case == "bank" else note == post, "Wrong final read")
        check(
            vm.stick.read_bytes() == expected and stats(vm)[0] == before[0],
            "Changed medium",
        )
        loss = disk.lose_cache()
        check(not loss["bytes"], "Power action left cached bytes")
        return {
            "key": key,
            "fault": case,
            "event": event,
            "syncs": flushes,
            "before_reply": digest(self.applied),
            "lost_bytes": loss["bytes"],
            "raw_before": raw,
            "raw_readback": post,
            "firmware_bank": bank,
            "firmware_readback": note,
            "firmware_fault": self.changed,
            "usb_write_bytes": before[0],
            "internal_read_bytes": before[1],
        }


def begin(app, vm, backend, raw, writer, case, row):
    disk = backend.disk
    index = len(disk.log)
    vm.press("f10")
    visible(vm, screen.AVAIL, checkpoint=end.NO_SAVE)
    vm.press("r", *"sun", "f2")
    visible(vm, SELECTED, "sun")
    end.unchanged(vm, disk, index)
    blank = app.notebook(raw)
    row["first"], original = Probe(app, vm, backend, "initial").save(
        raw, initial(blank, writer), "f3", screen.CHECKED, "sun", 3
    )
    index = len(disk.log)
    vm.press(*"rise", *(["left"] * 4), "f10")
    visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=end.DIRTY)
    vm.press("r")
    visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.EDITED)
    screen.counted(vm, backend, screen.EARLIER, "sunrise", "full")
    end.unchanged(vm, disk, index)
    second = Probe(app, vm, backend, "error" if case == "restart" else "next")
    row["second"], durable = second.save(
        original,
        first_save(blank, writer),
        "f4",
        screen.EARLIER,
        "sunrise",
        3,
        edit=False,
    )
    if case == "restart":
        row["retry"], durable = Retry(app, vm, backend, "clean").attempt(
            durable, second.live, "sunrise", 3
        )
    return durable


def boot(app, vm, backend, raw, sequence, total, first_order):
    note = app.notebook(raw)
    previous = reader.recover(note, app.identity, app.binding)
    cp = previous.checkpoint
    check(previous.complete and cp.generation == sequence, "Wrong surviving generation")
    writer, current = open_editor(app, vm, cp, f"boot-{sequence}", written=total)
    check(current == first_order and writer != cp.writer, "Boot order or identity")
    index = len(backend.disk.log)
    internal = stats(vm)[1]
    vm.press("f4", "f3")
    visible(vm, screen.RECOVERED, cp.draft, cursor=cp.cursor, checkpoint=CHOOSE)
    screen.counted(vm, backend, screen.RECOVERED, cp.draft, "full")
    end.unchanged(vm, backend.disk, index)
    check(vm.stick.read_bytes() == raw, "Drive changed across reset")
    row = {
        "opened": asdict(previous),
        "raw": digest(raw),
        "selection": current,
        "boot": writer,
        "internal_read_bytes": internal,
        "usb_write_bytes": total,
    }
    durable = raw
    if sequence == 2:
        vm.press("spc", "f4")
        visible(vm, screen.RECOVERED, "sun rise", cursor=4, checkpoint=CHOOSE)
        vm.press("f2")
        visible(vm, screen.RECOVERED, "sun rise", cursor=4, checkpoint=AGAIN)
        end.unchanged(vm, backend.disk, index)
        data = record(note, screen.FIRST, writer, "sun rise", 4, generation=3)
        row["third"], durable = Probe(app, vm, backend, "resume").save(
            raw, put(note, screen.FIRST, data), "f4", screen.RECOVERED, "sun rise", 4
        )
    check(stats(vm)[1] == internal, "Internal read during editing")
    return row, durable


def exercise(app, raw, case):
    with fixture(raw) as backend:
        with machine(app, raw, backend, allow_reset=True) as (vm, row):
            writer, first_order = open_editor(app, vm, None, case)
            internal = stats(vm)[1]
            durable = begin(app, vm, backend, raw, writer, case, row)
            check(stats(vm)[1] == internal, "Internal read before restart")
            row.update(
                case=case,
                writer=writer,
                initial_order=first_order,
                initial_reads=internal,
                boots=[],
                power=[],
            )
            row["power"].append(
                Power(app, vm, backend, case).request(
                    durable, screen.EARLIER, SYNC, "sunrise", 3
                )
            )
            if case == "restart":
                for sequence in (2, 3):
                    written = stats(vm)[0]
                    fresh, durable = boot(
                        app, vm, backend, durable, sequence, written, first_order
                    )
                    row["boots"].append(fresh)
                    action, status = (
                        ("again", SYNC) if sequence == 2 else ("off", CHOOSE)
                    )
                    row["power"].append(
                        Power(app, vm, backend, action).request(
                            durable, screen.RECOVERED, status, "sun rise", 4
                        )
                    )
                check(
                    len({writer, *(b["boot"] for b in row["boots"])}) == 3,
                    "Reused boot label",
                )
            check(
                order(vm) == first_order and vm.stick.read_bytes() == durable,
                "Changed boot or disk",
            )
            row.update(
                durable=digest(durable), bank=digest(durable[app.at : app.start])
            )
            at = len(backend.disk.log)
            stick = vm.stick
        end.detached(backend, at, stick, durable)
    return row, durable


def scenario(app, raw):
    runs = []
    for case in ("restart", *FAILURES):
        print(app.accel, case, flush=True)
        row, durable = exercise(app, raw, case)
        runs.append(row)
        print(
            " ", row["usb_write_bytes"], [p["event"] for p in row["power"]], flush=True
        )
    return runs, durable, []


if __name__ == "__main__":
    runner.main(__doc__, build.bundle, scenario)
