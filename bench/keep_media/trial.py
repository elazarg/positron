"""Cut power below the USB model. Carry just the durable bytes across boots."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from bench.keep_media import witness as screen
from bench.keep_media.build import build
from bench.keep_media.fixture import fixture, guest
from bench.keep_media.witness import (
    BLOCK,
    FIRST,
    LENGTH,
    PREFIX,
    REVISION,
    SECOND,
    audit,
    check,
    counted,
    put,
    record,
    visible,
)
from bench.keep_media.worker.check import count_trial
from harness.x86_boot import OVMF


def select(vm):
    vm.press(*"sun", "f2")
    visible(vm, screen.SELECTED, "sun", cursor=3, confirmed="")


def hold(disk, kind, index, when, key, vm):
    disk.arm([{"op": kind, "index": index, "action": "hold", "when": when}])
    vm.press(key)
    check(disk.held_event.wait(8), f"No held {kind} {index}")
    return disk.held


def restored(vm, origin, status, draft, *, fallback=False):
    label = visible(
        vm,
        status,
        draft,
        checkpoint=screen.FALLBACK if fallback else screen.FOUND,
        report=screen.COUNT,
        cursor=4 if draft == "sun rise" else 3,
        origin=origin,
        confirmed="sun",
        timeout=25,
    )
    check(origin != label, "Boot identity reused")
    return label


class Trial:
    """Each phase uses a new QEMU, firmware variables and USB connection."""

    def __init__(self, accel, folder, direct):
        self.accel, self.folder = accel, folder
        self.image, self.empty, self.metadata = build(direct=direct)
        self.direct = direct
        self.boots = []

    def recording(self):
        return {
            "accelerator": self.accel,
            "qemu": self.qemu,
            "ovmf": {
                name: sha256((OVMF / f"OVMF_{name}_4M.fd").read_bytes()).hexdigest()
                for name in ("CODE", "VARS")
            },
            "build": self.metadata,
            "boots": self.boots,
        }

    @contextmanager
    def boot(self, name, backend, **options):
        print(self.accel, name, flush=True)
        disk = backend.disk
        start = len(disk.log)
        with guest(self.image, self.accel, backend, **options) as vm:
            self.qemu = vm.qmp.greeting["QMP"]["version"]["qemu"]
            drives = {
                r["device"]: r["inserted"]["ro"]
                for r in vm.qmp.execute("query-block")
                if r["device"] in ("stick", "trial")
            }
            check(drives == {"stick": True, "trial": False}, "Wrong USB drives")
            yield vm
        rows = disk.log[start:]
        trace = []
        for row in rows:
            op = row["event"]
            if op in ("read", "write", "flush"):
                step = [op, row["offset"] // BLOCK, row["length"] // BLOCK]
                if row["result"] != "ok":
                    step.append(row["result"])
                trace.append(step)
        self.boots.append(
            {
                "case": name,
                "cache": "writeback"
                if options.get("volatile", True)
                else "writethrough",
                "io": trace,
                "cache_lost": disk.lost[-1]["bytes"],
                "writes": sum(t[0] == "write" for t in trace),
                "flushes": sum(t[0] == "flush" for t in trace),
            }
        )

    def no_writes(self, backend, expected):
        row = self.boots[-1]
        check(row["writes"] == 0, f"{row['case']} wrote to the trial disk")
        row["disk_sha256"] = audit(backend, expected)

    def reset(self, backend, data=None):
        # The backend holds a descriptor for this private temporary file.
        check(backend.wait_disconnected(0), "Still serving the previous machine")
        Path(backend.disk.path).write_bytes(self.empty if data is None else data)

    def full(self, backend, *, volatile):
        self.reset(backend)
        label = "direct" if self.direct else "firmware"
        suffix = "writeback" if volatile else "writethrough"
        name = f"{label}-{suffix}"
        with self.boot(name, backend, volatile=volatile) as vm:
            writer = visible(vm, screen.AVAIL, report=screen.COUNT, timeout=25)
            select(vm)
            vm.press("f3")
            visible(vm, screen.CHECKED, "sun", checkpoint=screen.SAVED, confirmed="sun")
            counts = [counted(vm, backend, screen.CHECKED, "sun", "full")]
            vm.press(*"rise")
            visible(
                vm,
                screen.EARLIER,
                "sunrise",
                checkpoint=screen.EDITED,
                report=screen.CHANGED,
            )
            counts.append(counted(vm, backend, screen.EARLIER, "sunrise", "extended"))
            vm.press(*["left"] * 4, "f4")
            visible(vm, screen.EARLIER, "sunrise", checkpoint=screen.SAVED, cursor=3)
            vm.save(self.folder / f"{name}.png")
            vm.press("spc")
            visible(vm, screen.EARLIER, "sun rise", checkpoint=screen.EDITED)
        disk = self.empty
        row = self.boots[-1]
        check(row["writes"] == 6, "Expected exactly three two-part records")
        if self.direct:
            check(row["flushes"] == 9, "Missing command-level synchronization")
        if self.direct or not volatile or row["flushes"]:
            check(row["flushes"] and not row["cache_lost"], "Lost a checkpoint")
            disk = put(disk, FIRST, record(disk, FIRST, writer, "sun", 3))
            disk = put(disk, REVISION, record(disk, REVISION, writer))
            disk = put(
                disk, SECOND, record(disk, SECOND, writer, "sunrise", 3, generation=2)
            )
        else:
            # Keep this as an observation. Future firmware may issue a real
            # sync, in which case the full restart check above applies.
            check(
                row["flushes"] == 0 and row["cache_lost"] == 3 * LENGTH,
                "Firmware changed the volatile control",
            )
        row["disk_sha256"] = audit(backend, disk)
        row.update(writer=writer, counts=counts)
        with self.boot(f"{name}-restart", backend, volatile=volatile) as vm:
            if disk == self.empty:
                reader = visible(
                    vm, screen.AVAIL, confirmed="", report=screen.COUNT, timeout=25
                )
            else:
                reader = restored(vm, writer, screen.RECOVERED, "sunrise")
                count = counted(vm, backend, screen.RECOVERED, "sunrise", "full")
            check(reader != writer, "Repeated boot identity")
            vm.save(self.folder / f"{name}-restart.png")
            if disk != self.empty:
                vm.press("spc")
                visible(vm, screen.RECOVERED, "sun rise", checkpoint=screen.EDITED)
        self.no_writes(backend, disk)
        self.boots[-1]["reader"] = reader
        if disk != self.empty:
            self.boots[-1].update(counts=[count])
        self.boots[-1]["recovered"] = "sunrise" if disk != self.empty else ""
        self.boots[-1]["confirmed"] = "sun" if disk != self.empty else ""
        return writer, disk

    def interrupted(self, backend, name, kind, index, when, expected):
        self.reset(backend)
        with self.boot(name, backend) as vm:
            writer = visible(vm, screen.AVAIL, timeout=25)
            select(vm)
            stopped = hold(backend.disk, kind, index, when, "f3", vm)
            if kind == "read":
                check(
                    stopped["offset"] == REVISION * BLOCK
                    and stopped["length"] == LENGTH,
                    "Intercepted a different read",
                )
            if kind == "write":
                check(
                    stopped["offset"] == REVISION * BLOCK,
                    "Intercepted a different write",
                )
        first = record(self.empty, FIRST, writer, "sun", 3)
        revision = record(self.empty, REVISION, writer)
        disk = put(
            self.empty, FIRST, first[:PREFIX] if expected == screen.INVALID else first
        )
        if expected in (screen.SURVIVED, screen.PARTIAL):
            disk = put(
                disk,
                REVISION,
                revision if expected == screen.SURVIVED else revision[:PREFIX],
            )
        self.boots[-1].update(
            writer=writer, held=stopped, disk_sha256=audit(backend, disk)
        )
        with self.boot(name + "-restart", backend) as vm:
            if expected == screen.INVALID:
                reader = visible(vm, expected, confirmed="", timeout=25)
            else:
                reader = restored(vm, writer, expected, "sun")
            vm.save(self.folder / f"{name}.png")
            # No recovery or stale key sequence may re-issue the original write.
            vm.press("f2", "f3", "f5", "x")
            visible(
                vm,
                screen.RECOVERED if expected == screen.SURVIVED else expected,
                "x" if expected == screen.INVALID else "sunx",
            )
        self.no_writes(backend, disk)
        self.boots[-1].update(reader=reader, status=expected)

    def damage(self, backend, origin, prior):
        self.reset(backend, prior)
        with self.boot("third-checkpoint", backend) as vm:
            writer = restored(vm, origin, screen.RECOVERED, "sunrise")
            vm.press("spc")
            visible(vm, screen.RECOVERED, "sun rise", checkpoint=screen.EDITED)
            stopped = hold(backend.disk, "write", 1, "before", "f4", vm)
            check(stopped["offset"] == FIRST * BLOCK + PREFIX, "Wrong journal cut")
        torn = record(prior, FIRST, writer, "sun rise", 4, generation=3)
        disk = put(prior, FIRST, torn[:PREFIX])
        self.boots[-1].update(
            writer=writer, held=stopped, disk_sha256=audit(backend, disk)
        )
        before = len(backend.disk.log)
        with self.boot("fallback", backend) as vm:
            repairer = restored(vm, origin, screen.RECOVERED, "sunrise", fallback=True)
            vm.save(self.folder / "fallback.png")
            vm.press("spc")
            visible(vm, screen.RECOVERED, "sun rise", checkpoint=screen.EDITED)
            check(
                not any(r["event"] == "write" for r in backend.disk.log[before:]),
                "Recovery modified a damaged slot before F4",
            )
            vm.press("f4")
            visible(vm, screen.RECOVERED, "sun rise", checkpoint=screen.SAVED, cursor=4)
        updated = record(disk, FIRST, repairer, "sun rise", 4, generation=3)
        repaired = put(disk, FIRST, updated)
        self.boots[-1].update(
            writer=repairer,
            recovered="sunrise",
            status=screen.FALLBACK,
            disk_sha256=audit(backend, repaired),
        )
        with self.boot("repair-restart", backend) as vm:
            reader = restored(vm, repairer, screen.RECOVERED, "sun rise")
            count = counted(vm, backend, screen.RECOVERED, "sun rise", "full")
            vm.save(self.folder / "repair.png")
        self.no_writes(backend, repaired)
        self.boots[-1].update(
            reader=reader, recovered="sun rise", confirmed="sun", counts=[count]
        )

        conflict = put(prior, REVISION, record(prior, REVISION, origin, text="sky"))
        self.reset(backend, conflict)
        with self.boot("conflict", backend) as vm:
            restored(vm, origin, screen.CONFLICT, "sunrise")
            vm.press("f2", "f3", "f5")
            visible(vm, screen.CONFLICT, "sunrise")
        self.no_writes(backend, conflict)
        self.boots[-1]["status"] = screen.CONFLICT

        other = bytearray(prior)
        other[8] ^= 1
        self.reset(backend, other)
        with self.boot("replacement", backend) as vm:
            visible(vm, screen.OFFLINE, confirmed="", timeout=25)
            select_unavailable(vm)
        self.no_writes(backend, other)
        check(
            all(step[1] == 0 for step in self.boots[-1]["io"]),
            "Read beyond replaced header",
        )

    def changed_label(self, backend):
        # Test equipment changes only the volume ID between F2 and F3.
        self.reset(backend)
        changed = bytearray(self.empty)
        changed[8] ^= 1
        with self.boot("changed-after-selection", backend) as vm:
            visible(vm, screen.AVAIL, timeout=25)
            select(vm)
            with Path(backend.disk.path).open("r+b") as f:
                f.seek(8)
                f.write(changed[8:9])
            vm.press("f3")
            visible(vm, "Checkpoint failed    /    Revision withheld", "sun")
            vm.press(*"rise")
            visible(vm, "Checkpoint failed    /    Revision withheld", "sunrise")
        self.no_writes(backend, changed)

    def errors(self, backend, kind, index, status):
        self.reset(backend)
        with self.boot(kind + "-error", backend) as vm:
            writer = visible(vm, screen.AVAIL, timeout=25)
            select(vm)
            disk = backend.disk
            begin = len(disk.log)
            disk.arm([{"op": kind, "index": index, "action": "error"}])
            vm.press("f3")
            visible(vm, status, "sun", confirmed="sun")
            check(
                any(
                    r.get("result", "").startswith("error")
                    for r in disk.log[begin:]
                    if r.get("index") == index and r["event"] == kind
                ),
                "Fault missed",
            )
            if kind == "read":
                vm.press("r", "f5")
                visible(vm, screen.EARLIER, "sunr", checkpoint=screen.EDITED)
            vm.save(self.folder / f"{kind}-error.png")
        expected = put(self.empty, FIRST, record(self.empty, FIRST, writer, "sun", 3))
        revision = record(expected, REVISION, writer)
        disk = put(
            expected, REVISION, revision[:PREFIX] if kind == "flush" else revision
        )
        self.boots[-1].update(writer=writer, disk_sha256=audit(backend, disk))
        check(self.boots[-1]["writes"] == 4, "A retry wrote again")
        with self.boot(kind + "-error-restart", backend) as vm:
            outcome = screen.PARTIAL if kind == "flush" else screen.SURVIVED
            restored(vm, writer, outcome, "sun")
        self.no_writes(backend, disk)
        self.boots[-1]["status"] = outcome


def select_unavailable(vm):
    vm.press(*"sun", "f2", "f3", "f4", "f5")
    visible(vm, screen.OFFLINE, "sun", confirmed="")


def run(accel, folder):
    results = {
        "accelerator": accel,
        "ovmf": {
            name: sha256((OVMF / f"OVMF_{name}_4M.fd").read_bytes()).hexdigest()
            for name in ("CODE", "VARS")
        },
    }
    app = Trial(accel, folder, True)
    with guest(app.image, accel) as vm:
        visible(vm, screen.OFFLINE, confirmed="", timeout=25)
        results["offline"] = count_trial(vm)
        select_unavailable(vm)
    with fixture(app.empty) as backend:
        origin, prior = app.full(backend, volatile=True)
        app.damage(backend, origin, prior)
        app.changed_label(backend)
        for row in (
            ("journal", "flush", 2, "before", screen.INVALID),
            ("missing", "write", 2, "before", screen.MISSING),
            ("partial", "flush", 5, "before", screen.PARTIAL),
            ("lost-receipt", "flush", 5, "after", screen.SURVIVED),
            ("lost-read", "read", 15, "after", screen.SURVIVED),
        ):
            app.interrupted(backend, *row)
        app.errors(backend, "read", 15, screen.FAILED)
        app.errors(
            backend,
            "flush",
            5,
            "Revision read back after an I/O error    /    Restart to check",
        )
        for name, options in (
            ("wrong-port", {"port": 3}),
            ("fixed", {"removable": False}),
        ):
            app.reset(backend, prior)
            with app.boot(name, backend, **options) as vm:
                visible(vm, screen.OFFLINE, confirmed="", timeout=25)
                select_unavailable(vm)
            app.no_writes(backend, prior)
        results["qemu"] = app.qemu
        results["direct"] = {"build": app.metadata, "boots": app.boots}
        control = Trial(accel, folder, False)
        control.full(backend, volatile=False)
        control.full(backend, volatile=True)
        results["firmware"] = {"build": control.metadata, "boots": control.boots}
    return results
