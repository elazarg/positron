"""Retry an uncertain USB sync from the editor, then cold boot surviving bytes."""

from dataclasses import asdict
from threading import Event
from time import monotonic
from unittest.mock import patch

from bench.keep_file import reader
from bench.keep_file.build import SIZE
from bench.keep_file.local import runner
from bench.keep_file.local.trial import machine, open_editor, order, stats
from bench.keep_file.power import trial as end
from bench.keep_file.trial import SELECTED, digest, first_save
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, put, record, visible
from tools.boot_cycle import build as slots

from . import build
from .probe import RETRY, RETRYABLE, STOP, SYNC, Probe
from .trial import initial, reopen

REFUSE = ("lost", "file", "bank", "raw")
CASES = (*RETRYABLE, "twice", "initial", "clean", "during", *REFUSE)


class Retry(Probe):
    """Separate the firmware reads on reconnect from the direct comparison."""

    def __init__(self, app, vm, backend, fault):
        super().__init__(app, vm, backend, "typing" if fault == "during" else fault)
        self.typed = Event()
        self.mounted = []
        self.bank_seen = False

    def read(self, at, length):
        if self.started.is_set():
            return super().read(at, length)
        data = self.read_disk(at, length)
        # OVMF may read the MBR during enumeration. The guest's independent
        # FAT walk begins with a new MBR read after checking the boot file.
        direct = bool(self.raw) or (self.bank_seen and at == 0)
        (self.raw if direct else self.mounted).append(self.disk.log[-1])
        target = self.app.at + slots.payload(0) + 4096
        if at <= target < at + length:
            self.bank_seen = True
        if self.case != "bank":
            target = self.app.start + SIZE - 1
        if (
            self.case in ("file", "bank", "raw")
            and direct == (self.case == "raw")
            and at <= target < at + length
        ):
            self.changed = True
            data = bytearray(data)
            data[target - at] ^= 1
            return bytes(data)
        return data

    def attempt(self, prior, snapshot, text, cursor):
        vm, disk, app = self.vm, self.disk, self.app
        stop = self.case in REFUSE
        ok = not stop and self.case != "error"
        prompt = SYNC if self.case == "clean" else screen.EDITED
        if not ok:
            prompt = STOP if stop else RETRY
        self.arm()
        before = stats(vm)
        index = len(disk.log)
        start = monotonic()
        with (
            patch.object(disk, "flush", self.flush),
            patch.object(disk, "read", self.read),
        ):
            vm.press("f5")
            if self.case == "typing":
                check(self.started.wait(35), "Missed the new sync")
                vm.press("spc")
                check(not self.replied, "Edit arrived after the reply")
                self.typed.set()
            if not stop:
                check(self.measured.wait(35), "No sync on retry")
            visible(
                vm,
                screen.EARLIER if ok else end.STOPPED,
                text,
                cursor=cursor,
                checkpoint=prompt,
                timeout=35,
            )
        elapsed = round((monotonic() - start) * 1000)
        trace = disk.log[index:]
        check(stats(vm) == before, "A retry wrote data or read the internal disk")
        check(not any(r["event"] == "write" for r in trace), "Write on retry")
        sync = [r["result"] for r in trace if r["event"] == "flush"]
        expected = ["ok"] if ok else ["error injected, not applied"]
        check(sync == ([] if stop else expected), "Unexpected sync outcome")
        check(self.changed == (self.case in ("bank", "file", "raw")), "Wrong fault")
        if not stop:
            check(self.before == prior and self.live == snapshot, "Retried other bytes")
            check(self.applied == (snapshot if ok else prior), "Wrong durable bytes")
        durable = vm.stick.read_bytes()
        check(durable == (snapshot if ok else prior), "Changed after retry")
        note = end.readback(self.mounted, app.start)
        bank = end.readback(self.mounted, app.at, slots.FILE_SIZE)
        direct = end.readback(self.raw, app.start)
        post = end.readback(self.post, app.start)
        fresh = end.readback(self.fresh, app.start)
        final_bank = end.readback(self.fresh, app.at, slots.FILE_SIZE)
        check(note == SIZE, "No complete notebook check on reattachment")
        check((bank == slots.FILE_SIZE) == self.bank_seen, "Partial boot check")
        check(self.bank_seen == (self.case not in ("lost", "file")), "Wrong boot check")
        check(
            direct == (SIZE if not stop or self.case == "raw" else 0), "Wrong raw check"
        )
        check(post == fresh == (SIZE if ok else 0), "Wrong post-sync check")
        check(final_bank == (slots.FILE_SIZE if ok else 0), "Wrong final boot check")
        return {
            "elapsed_ms": elapsed,
            "before": digest(prior),
            "mounted_note": note,
            "mounted_bank": bank,
            "raw_before": direct,
            "fault_in_read": self.changed,
            "sync": sync,
            "before_reply": digest(self.applied) if self.applied else None,
            "raw_readback": post,
            "firmware_bank": final_bank,
            "firmware_readback": fresh,
            "usb_write_bytes": stats(vm)[0] - before[0],
            "durable": digest(durable),
            "confirmed": ok,
            "retry_offered": not ok and not stop,
            "draft": text,
            "cursor": cursor,
        }, durable


def interrupt(app, vm, backend, raw, writer, case, row):
    blank = app.notebook(raw)
    target = initial(blank, writer)
    vm.press(*"sun", "f2")
    visible(vm, SELECTED, "sun", cursor=3)
    key, draft, expected = "f3", "sun", raw
    if case != "initial":
        row["first"], expected = Probe(app, vm, backend, "initial").save(
            raw, target, key, screen.CHECKED, draft, 3
        )
        vm.press(*"rise", *(["left"] * 4))
        visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=screen.EDITED)
        key, draft, target = "f4", "sunrise", first_save(blank, writer)
    fault = case if case in RETRYABLE else "error"
    probe = Probe(app, vm, backend, fault)
    row["failed"], prior = probe.save(
        expected, target, key, end.STOPPED, draft, 3, edit=False
    )
    disk = backend.disk
    index = len(disk.log)
    cursor = 3
    if case == "initial":
        vm.press(*"rise")
        draft, cursor = "sunrise", 7
    elif case not in ("clean", "during"):
        vm.press("spc")
        draft, cursor = "sun rise", 4
    vm.press("esc", "f2", "f3", "f4", "f10")
    screen.counted(vm, backend, end.STOPPED, draft, "full")
    visible(vm, end.STOPPED, draft, checkpoint=RETRY, cursor=cursor)
    end.unchanged(vm, disk, index)
    vm.save(app.out / f"{case}-offer.png")
    return prior, probe.live, (draft, cursor)


def exercise(app, raw, case):
    with fixture(raw) as backend:
        disk = backend.disk
        with machine(app, raw, backend) as (vm, row):
            writer, order_before = open_editor(app, vm, None, case)
            internal = stats(vm)[1]
            prior, snapshot, editor = interrupt(
                app, vm, backend, raw, writer, case, row
            )
            dropped = disk.lose_cache()["bytes"] if case == "lost" else 0
            check(dropped == (9728 if case == "lost" else 0), "Wrong cache loss")
            text, cursor = ("sun rise", 4) if case == "during" else editor
            attempts = []
            retry = "again" if case in RETRYABLE else case
            for fault in ("error", "again") if case == "twice" else (retry,):
                probe = Retry(app, vm, backend, fault)
                attempt, prior = probe.attempt(prior, snapshot, text, cursor)
                attempts.append(attempt)
                if attempt["retry_offered"]:
                    index = len(disk.log)
                    vm.press("f4", "f10")
                    visible(vm, end.STOPPED, text, checkpoint=RETRY, cursor=cursor)
                    end.unchanged(vm, disk, index)
            vm.save(app.out / f"{case}-retry.png")
            if case in REFUSE:
                end.stopped(vm, disk, None, text, cursor, stop=STOP)
            elif case not in ("clean", "during"):
                slot, generation = (
                    (screen.SECOND, 2) if case == "initial" else (screen.FIRST, 3)
                )
                note = app.notebook(prior)
                data = record(note, slot, writer, text, cursor, generation=generation)
                row["later"], prior = Probe(app, vm, backend, "resume").save(
                    prior, put(note, slot, data), "f4", screen.EARLIER, text, cursor
                )
            check(order(vm) == order_before, "Changed boot selection")
            check(stats(vm)[1] == internal, "Internal read during editing")
            index = len(disk.log)
            loss = disk.lose_cache()
            stick = vm.stick
            durable = stick.read_bytes()
            check(durable == prior, "Unexpected bytes after cache loss")
            check(
                loss["bytes"] + dropped == (9728 if case in REFUSE else 0), "Wrong loss"
            )
        end.detached(backend, index, stick, durable)
    note = app.notebook(durable)
    survived = reader.recover(note, app.identity, app.binding)
    cold, final = reopen(app, durable, f"retry-{case}")
    check(final == durable and cold["opened"] == asdict(survived), "Cold boot mismatch")
    row.update(
        case=case,
        writer=writer,
        internal_reads_during_editing=0,
        attempts=attempts,
        durable=digest(durable),
        file_durable=digest(note),
        lost_before_retry=dropped,
        lost_bytes=loss["bytes"],
        bank=digest(durable[app.at : app.start]),
        cold=cold,
    )
    return row, durable


def scenario(app, raw):
    runs = []
    for case in CASES:
        print(app.accel, case, flush=True)
        row, durable = exercise(app, raw, case)
        print(
            " ",
            [a["sync"] for a in row["attempts"]],
            row["cold"]["opened"]["checkpoint"],
            flush=True,
        )
        runs.append(row)
    return runs, durable, []


if __name__ == "__main__":
    runner.main(__doc__, build.bundle, scenario)
