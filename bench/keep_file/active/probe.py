"""Observe one checkpoint while QEMU is still running on volatile storage."""

from dataclasses import asdict
from threading import Event
from time import monotonic
from unittest.mock import patch

from bench.keep_file import build as base
from bench.keep_file import reader
from bench.keep_file.power import trial as end
from bench.keep_file.trial import audit, digest, traffic
from bench.keep_media import witness as screen
from bench.keep_media.witness import check, visible
from tools.boot_cycle import build as slots

SYNC = "USB sync checked    /    F10  End session"
STOP = "USB not confirmed    /    Session in RAM    /    No restart or power off"
RETRY = "USB not confirmed    /    F5  Retry last sync    /    Then F4 for new edits"
RETRYABLE = ("error", "late", "postread")
HELD = ("before", "after")
FAILURES = (*RETRYABLE, "bank", "file")
CASES = ("cut", "typing", *HELD, *FAILURES)


class Probe:
    """Keep observations on the backend side of the sync reply boundary."""

    def __init__(self, app, vm, backend, case):
        self.app, self.vm, self.disk, self.case = app, vm, backend.disk, case
        self.read_disk, self.flush_disk = self.disk.read, self.disk.flush
        self.started = Event()
        self.before = self.applied = self.live = None
        self.checked = False
        self.changed = False
        self.replied = False
        self.raw = []
        self.post = []
        self.fresh = []
        self.measured = Event()

    def arm(self):
        case = self.case
        rules = []
        if case in HELD:
            rules = [{"op": "flush", "index": 0, "action": "hold", "when": case}]
        elif case == "late":
            rules = [{"op": "flush", "index": 0, "action": "delay", "seconds": 3}]
        elif case == "error":
            rules = [{"op": "flush", "index": 0, "action": "error"}]
        self.disk.arm(rules)

    def flush(self):
        check(not self.started.is_set(), "Second sync during a checkpoint")
        self.before = self.vm.stick.read_bytes()
        self.live = self.read_disk(0, len(self.before))
        self.started.set()
        try:
            self.flush_disk()
        finally:
            self.applied = self.vm.stick.read_bytes()
            self.measured.set()
        if self.case == "postread":
            self.disk.arm([{"op": "read", "index": 0, "action": "error"}])
        elif self.case == "typing":
            check(self.typed.wait(1), "No key during sync")
        self.replied = True

    def read(self, at, length):
        data = self.read_disk(at, length)
        if not self.replied:
            if not at or self.raw:
                self.raw.append(self.disk.log[-1])
            return data
        if self.checked:
            self.fresh.append(self.disk.log[-1])
            if self.case in ("file", "bank"):
                # Change a byte only in the reconnected firmware view.
                target = (
                    self.app.start + base.SIZE - 1
                    if self.case == "file"
                    else self.app.at + slots.payload(0) + 4096
                )
                if at <= target < at + length:
                    self.changed = True
                    data = bytearray(data)
                    data[target - at] ^= 1
                    return bytes(data)
        else:
            self.post.append(self.disk.log[-1])
            if at + length == self.app.start + base.SIZE:
                self.checked = True
        return data

    def save(
        self, original, note, key, state, draft, cursor, *, snapshot=None, edit=True
    ):
        vm, disk, case = self.vm, self.disk, self.case
        retry = RETRY if case in RETRYABLE else None
        self.arm()
        self.typed = Event()
        index = len(disk.log)
        start = monotonic()
        with (
            patch.object(disk, "flush", self.flush),
            patch.object(disk, "read", self.read),
        ):
            vm.press(key)
            if case in HELD:
                check(
                    disk.held_event.wait(35) and self.measured.wait(5), "Missed the cut"
                )
            elif case == "typing":
                check(
                    self.started.wait(25) and not self.replied,
                    "Missed the pending sync",
                )
                vm.press("spc")
                check(not self.replied, "Key sent too late")
                self.typed.set()
                visible(
                    vm,
                    state,
                    "sun rise",
                    cursor=4,
                    checkpoint=screen.EDITED,
                    timeout=30,
                )
            elif case in FAILURES:
                visible(
                    vm,
                    end.STOPPED,
                    draft,
                    cursor=cursor,
                    checkpoint=retry or STOP,
                    timeout=40,
                )
            else:
                visible(
                    vm,
                    state,
                    draft,
                    cursor=cursor,
                    confirmed="sun",
                    checkpoint=SYNC,
                    timeout=40,
                )
        elapsed = round((monotonic() - start) * 1000)
        if snapshot and case not in HELD:
            vm.save(snapshot)
        check(self.before == original, "Wrong backing file before sync")
        audit(original, self.live, self.app.start, note, entry=self.app.entry)
        applied = case not in ("before", "error")
        expected = self.live if applied else original
        check(
            self.applied == expected and vm.stick.read_bytes() == expected,
            "Incorrect sync effect",
        )
        check(self.changed == (case in ("file", "bank")), "Missing firmware fault")
        check(bool(disk.held) == (case in HELD), "Wrong withheld response")
        check(self.replied == (case not in ("before", "after", "error")), "Wrong reply")
        trace = disk.log[index:]
        positions = [i for i, r in enumerate(trace) if r["event"] == "flush"]
        check(len(positions) == 1, "Wrong number of syncs")
        cut = positions[0]
        check(not any(r["event"] == "write" for r in trace[cut:]), "Write after sync")
        check(
            self.checked == (self.replied and case not in ("postread", "late")),
            "Unexpected raw verification",
        )
        before = end.readback(self.raw, self.app.start)
        check(before == base.SIZE, "Missing raw comparison before sync")
        post = end.readback(self.post, self.app.start)
        fresh = end.readback(self.fresh, self.app.start)
        check(post == (base.SIZE if self.checked else 0), "Missing raw readback")
        bank = end.readback(self.fresh, self.app.at, slots.FILE_SIZE)
        check(bank == (slots.FILE_SIZE if self.checked else 0), "Wrong bank coverage")
        if case == "bank":
            # A read of the last bank cluster may prefetch adjacent sectors.
            check(fresh < base.SIZE, "Read the full notebook after a bank mismatch")
        else:
            check(fresh == post, "Missing firmware comparison")
        check(
            sum(r["event"] == "read" and r["result"] != "ok" for r in trace)
            == int(case == "postread"),
            "Unexpected read errors",
        )
        writes = traffic(trace[:cut])
        check(writes, "No editor writes")
        if case in FAILURES:
            if edit:
                end.stopped(vm, disk, None, draft, cursor, retry=retry, stop=STOP)
        else:
            check(vm.qmp.status()["running"], "Guest stopped after saving")
        row = {
            "case": case,
            "key": key,
            "elapsed_ms": elapsed,
            "before": digest(original),
            "live": digest(self.live),
            "before_reply": digest(self.applied),
            "file": digest(note),
            "writes": writes,
            "sync": trace[cut]["result"],
            "reply_ok": self.replied,
            "raw_before": before,
            "raw_readback": post,
            "firmware_bank": bank,
            "firmware_readback": fresh,
            "firmware_fault": self.changed,
            "saved": asdict(reader.recover(note, self.app.identity, self.app.binding)),
            "stopped": case in FAILURES,
            "retry_offered": bool(retry),
        }
        return row, expected
