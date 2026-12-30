"""Run the signed editor against a disposable paired USB and monitored internal disk."""

from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from unittest.mock import patch

from bench import ble_usb
from bench.boot_cycle import media, operator, ovmf, stall
from bench.boot_cycle import rehearse as boot
from bench.dev_cycle import guest, rehearse
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, put, record, visible
from bench.keep_radio.trial import consumed
from bench.portable_boot.guest import Guest
from tools import x86_media
from tools.boot_cycle import build as slots

from . import build, reader

ROOT = x86_media.ROOT_LBA * 512
ENTRY = ROOT + 3 * 32
OFFLINE = "POSNOTE.BIN unavailable    /    RAM only"
SELECTED = "POSNOTE.BIN selected"
CHOOSE = "Read only    /    F2  Select POSNOTE.BIN on boot USB"
AGAIN = "POSNOTE.BIN selected    /    F4  Checkpoint    F2  Cancel"
EXIT = "Return to dashboard?    D  Leave    Esc  Cancel"
DISCARD = "Unsaved work    /    D  Discard and leave    Esc  Cancel"


def digest(data):
    return sha256(data).hexdigest()


def first_save(note, writer):
    note = put(note, screen.FIRST, record(note, screen.FIRST, writer, "sun", 3))
    note = put(note, screen.REVISION, record(note, screen.REVISION, writer))
    return put(
        note,
        screen.SECOND,
        record(note, screen.SECOND, writer, "sunrise", 3, generation=2),
    )


def audit(opened, actual, start, note, *, entry=ENTRY):
    """Only notebook contents and its own FAT date fields may have changed."""
    check(opened[entry : entry + 11] == b"POSNOTE BIN", "Wrong notebook entry")
    expected = bytearray(opened)
    expected[start : start + len(note)] = note
    for a, b in ((18, 20), (22, 26)):
        expected[entry + a : entry + b] = actual[entry + a : entry + b]
    check(actual == expected, "Unexpected USB change during editing")
    return opened[entry : entry + 32] != actual[entry : entry + 32]


def traffic(rows):
    ops = []
    for row in rows:
        op = row["event"]
        if op in ("write", "flush"):
            check(row["result"] == "ok", f"Unexpected {op} failure")
            ops.append([op, row["offset"] // 512, row["length"] // 512])
    return ops


def order(radio, raw):
    return ovmf.selection(
        radio.variables.read_bytes(), expected_path=guest.device_path(raw)
    )


def edit(vm, folder):
    vm.press(*"sun", "f3", "f4")
    visible(vm, screen.AVAIL, "sun", cursor=3)
    vm.press("f2")
    visible(vm, SELECTED, "sun")
    vm.press("f3")
    visible(vm, screen.CHECKED, "sun", checkpoint=screen.SAVED, confirmed="sun")
    vm.press(*"rise", *(["left"] * 4))
    visible(vm, screen.EARLIER, "sunrise", checkpoint=screen.EDITED, cursor=3)
    vm.press("f4")
    visible(vm, screen.EARLIER, "sunrise", checkpoint=screen.SAVED, cursor=3)
    vm.press("f6")
    visible(
        vm,
        screen.EARLIER,
        "sunrise",
        confirmed="sun",
        cursor=3,
        report=screen.COUNT + "    7 characters / 1 line    Checked locally (full)",
    )
    if folder:
        vm.save(folder / "saved.png")


class Trial:
    def __init__(
        self, accel, key, kit, confirmed, image, identity, at, out, *, entry=ENTRY
    ):
        self.accel, self.key, self.kit = accel, key, kit
        self.confirmed, self.image, self.identity = confirmed, image, identity
        self.binding = sha256(kit[1][:512]).digest()
        self.at, self.start = at, at + slots.FILE_SIZE
        self.entry = entry
        self.out = out

    def notebook(self, disk):
        return disk[self.start : self.start + build.SIZE]

    @contextmanager
    def machine(self, raw, **options):
        with (
            patch.object(ble_usb, "Controller", rehearse.Radio),
            media.guest(
                self.accel,
                raw,
                revision=16,
                files=self.kit[2],
                witness=True,
                variable_store=guest.variables(raw),
                **options,
            ) as env,
        ):
            radio, capture, _, stick, internal = env
            vm = Guest(radio.monitor, radio.work)
            before = digest(internal.read_bytes())
            stats = {"original": digest(raw), "internal": before}
            self.qemu = radio.monitor.greeting["QMP"]["version"]["qemu"]
            check(
                radio.monitor.execute("query-kvm")["enabled"] == (self.accel == "kvm"),
                "Unexpected accelerator",
            )
            try:
                yield radio, capture, vm, stick, stats
                writes, reads = boot.stats(radio)
                check(digest(internal.read_bytes()) == before, "Internal disk changed")
                stats.update(
                    usb_write_bytes=writes,
                    internal_read_bytes=reads,
                    internal_write_or_discard_attempts=0,
                    internal_identical=True,
                )
            except Exception:
                vm.save(self.out / "failure.png")
                raise

    def cut(self, raw, *, writethrough):
        cache = "writethrough" if writethrough else "writeback"
        with fixture(raw) as backend:
            disk = backend.disk
            with (
                self.machine(raw, backend=backend, writethrough=writethrough) as env,
                rehearse.live_radio(env[0]),
            ):
                radio, _, vm, stick, row = env
                label = visible(vm, screen.AVAIL, timeout=45)
                check(
                    not radio.advertising and order(radio, raw)["next"] is None,
                    "Unexpected boot",
                )
                opened = disk.read(0, len(raw))
                consumed(raw, opened, self.at)
                before = boot.stats(radio)[1]
                mark = len(disk.log)
                edit(vm, self.out if writethrough else None)
                check(
                    boot.stats(radio)[1] == before,
                    "Read the internal disk while editing",
                )
                live = disk.read(0, len(raw))
                expected = first_save(self.notebook(raw), label)
                dated = audit(opened, live, self.start, expected)
                cut = len(disk.log)
                lost = disk.lose_cache()
                durable = stick.read_bytes()
            check(backend.wait_disconnected(8), "Drive still in use")
            check(
                not any(op[0] == "write" for op in traffic(disk.log[cut:])),
                "Write after cut",
            )
            check(
                stick.read_bytes() == durable,
                "Disk changed after cut",
            )
            check(
                durable == (raw if lost["bytes"] else live),
                "Unexpected partial persistence",
            )
            check(not writethrough or durable == live, "Write-through failed")
            cold = reader.recover(self.notebook(durable), self.identity, self.binding)
            row.update(
                cache=cache,
                writer=label,
                editor_internal_reads=0,
                opened=digest(opened),
                readback=digest(live),
                durable=digest(durable),
                file_readback=digest(expected),
                cold_file=asdict(cold),
                file_durable=digest(self.notebook(durable)),
                directory_dated=dated,
                selector_io=traffic(disk.log[:mark]),
                editor_io=traffic(disk.log[mark:cut]),
                lost_bytes=lost["bytes"],
                lost_writes=lost["writes"],
                trial_pending=any(durable[self.at + 512 : self.at + 1024]),
            )
        return row, durable

    async def leave(self, env, state, draft, *, dirty=False):
        radio, capture, vm, stick, stats = env
        current = stick.read_bytes()
        before = boot.stats(radio)
        vm.press("esc")
        visible(vm, state, draft, checkpoint=DISCARD if dirty else EXIT)
        vm.press("esc")
        visible(vm, state, draft)
        vm.press("esc")
        visible(vm, state, draft, checkpoint=DISCARD if dirty else EXIT)
        vm.press("d")
        radio.native = True
        op = await rehearse.dashboard(radio, capture)
        async with operator.maintenance(op, self.key, development=True) as job:
            status = await job.status()
            check(
                (status["slot"], status["sequence"], status["kind"])
                == (1, 2, slots.KEEP)
                and not status["seq_a"]
                and not status["selected"],
                "Unexpected fallback",
            )
        check(
            stick.read_bytes() == current and boot.stats(radio)[0] == before[0],
            "Exit wrote storage",
        )
        check(not stall.resets(radio.monitor), "Exit reset the guest")
        stats.update(
            returned_slot=status["slot"],
            returned_sequence=status["sequence"],
            trial_pending=False,
            exit_writes=0,
            final=digest(current),
        )

    async def reopen(self, raw, prior):
        check(digest(raw) == prior["durable"], "No repair before the cold boot")
        replay = prior["trial_pending"]
        with self.machine(raw) as env:
            radio, capture, vm, stick, row = env
            candidate = raw
            if not replay:
                op = await rehearse.dashboard(radio, capture)
                original = order(radio, raw)
                check(original["next"] is None, "Unexpected BootNext")
                stall.resets(radio.monitor)
                check(stick.read_bytes() == raw, "Cold dashboard changed the medium")
                _, receipt, _, candidate = await rehearse.stage(
                    op,
                    self.key,
                    self.confirmed,
                    self.image,
                    stick,
                    self.at,
                    original,
                    lambda: order(radio, raw),
                )
                boot.unchanged_except(raw, candidate, self.at, slots.FILE_SIZE)
                row.update(patch_bytes=receipt["changed_bytes_sent"])
            with rehearse.live_radio(radio):
                if replay:
                    status, draft = screen.AVAIL, ""
                    label = visible(
                        vm, status, draft, cursor=0, confirmed="", timeout=45
                    )
                else:
                    status, draft = screen.RECOVERED, "sunrise"
                    label = visible(
                        vm,
                        status,
                        draft,
                        cursor=3,
                        confirmed="sun",
                        origin=prior["writer"],
                        checkpoint=CHOOSE,
                        timeout=50,
                    )
                    vm.save(self.out / "recovered.png")
                check(label != prior["writer"], "Repeated boot")
                current_order = order(radio, raw)
                check(
                    current_order["next"] is None and not radio.advertising,
                    "Unexpected boot or radio",
                )
                check(
                    stall.resets(radio.monitor) == ([] if replay else ["guest-reset"]),
                    "Unexpected reset",
                )
                if not replay:
                    check(current_order == original, "Boot order changed")
                opened = stick.read_bytes()
                consumed(candidate, opened, self.at)
                before = boot.stats(radio)
                note = self.notebook(raw)
                row.update(
                    replayed=replay,
                    boot=label,
                    recovered=draft,
                    cursor=0 if replay else 3,
                    initial_dashboard=not replay,
                    staged_again=not replay,
                    opened=digest(opened),
                )
                if not replay:
                    vm.press("spc", "f4", "f3")
                    draft = "sun rise"
                    visible(vm, status, draft, checkpoint=CHOOSE, cursor=4)
                    vm.press("f2")
                    visible(vm, status, draft, checkpoint=AGAIN)
                    vm.press("f2", "f4")
                    visible(vm, status, draft, checkpoint=CHOOSE)
                    check(
                        boot.stats(radio) == before and stick.read_bytes() == opened,
                        "Unselected save",
                    )
                    vm.press("f2", "f4")
                    visible(vm, status, draft, checkpoint=screen.SAVED, cursor=4)
                    note = put(
                        note,
                        screen.FIRST,
                        record(note, screen.FIRST, label, draft, 4, generation=3),
                    )
                    audit(opened, stick.read_bytes(), self.start, note)
                after = boot.stats(radio)
                check(after[1] == before[1], "Read the internal disk while editing")
                if replay:
                    check(
                        after == before and stick.read_bytes() == opened,
                        "Automatic retry",
                    )
                row.update(
                    editor_write_bytes=after[0] - before[0],
                    editor_internal_reads=0,
                    file_final=digest(note),
                    saved=asdict(reader.recover(note, self.identity, self.binding)),
                )
                await self.leave(env, status, draft)
                check(order(radio, raw) == current_order, "Boot order changed on exit")
        return row

    async def reject(self, raw, case):
        """Corrupt only the named file or its directory entry, keeping the same selector."""
        disk = bytearray(raw)
        status, draft, checkpoint = OFFLINE, "", None
        note = self.notebook(raw)
        if case == "missing":
            disk[ENTRY] = 0xE5
        elif case == "short":
            disk[ENTRY + 28 : ENTRY + 32] = (build.SIZE - 512).to_bytes(4, "little")
        elif case == "identity":
            disk[self.start + 8] ^= 1
        elif case == "selector":
            other = bytes([self.binding[0] ^ 1]) + self.binding[1:]
            disk[self.start : self.start + build.SIZE] = build.empty(
                self.identity, other
            )
        elif case == "footer":
            disk[self.start + build.SIZE - 512] ^= 1
        elif case == "reserved":
            disk[self.start + 512] ^= 1
        elif case in ("revision", "torn"):
            prepared = first_save(note, "1234567890ABCDEF")
            checkpoint = "Incomplete history    /    Read only"
            if case == "revision":
                prepared = put(prepared, screen.REVISION, bytes(screen.LENGTH))
                status, draft = screen.MISSING, "sunrise"
            else:
                prepared = put(
                    prepared, screen.SECOND + screen.PREFIX // screen.BLOCK, bytes(512)
                )
                status, draft = screen.SURVIVED, "sun"
            disk[self.start : self.start + build.SIZE] = prepared
        else:
            raise ValueError(case)
        raw = bytes(disk)
        with self.machine(raw) as env, rehearse.live_radio(env[0]):
            radio, _, vm, stick, row = env
            visible(vm, status, draft, checkpoint=checkpoint, timeout=45)
            opened = stick.read_bytes()
            consumed(raw, opened, self.at)
            before = boot.stats(radio)
            vm.press("end", "x", "y", "f2", "f3", "f4", "f5", "f10", "f6")
            draft += "xy"
            if case == "torn":
                status = screen.RECOVERED
            visible(
                vm,
                status,
                draft,
                checkpoint=checkpoint,
                report=screen.COUNT
                + f"    {len(draft)} characters / 1 line    Checked locally (full)",
            )
            check(
                stick.read_bytes() == opened and boot.stats(radio) == before,
                "Rejected file received I/O",
            )
            row.update(
                case=case,
                opened=digest(opened),
                typed=draft,
                editor_write_bytes=0,
                editor_internal_reads=0,
            )
            await self.leave(env, status, draft, dirty=True)
        return row
