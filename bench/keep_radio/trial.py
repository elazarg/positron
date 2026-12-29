"""Exercise the signed workspace through a simulated USB radio and real files."""

import asyncio
import errno
import secrets
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bench import ble_usb
from bench.boot_cycle import media, operator, ovmf, stall
from bench.boot_cycle import rehearse as boot
from bench.dev_cycle import dwell, guest, preview, rehearse, route, startup
from bench.input_lab.wire import check
from bench.portable_boot.guest import Guest
from bench.portable_boot.observe import CYAN, DIM, WHITE, wait
from bench.portable_keep.__main__ import VERIFIED, reopen
from bench.portable_keep.service import HELLO, Frame
from bench.readback import linux, score, study
from bench.readback.workspace import CONFLICT, UNKNOWN
from bench.x86_ble import Peer
from harness import x86_ble
from harness.worlds.native.linux import Folder
from tools import x86_media
from tools.boot_cycle import build as slots

from . import long, verify
from .controller import follow
from .protocol import BLOCK, COMMAND, PUSH, REVISION, Connection, Service

WAIT = "Waiting for ThinkPad    /    Edits in RAM"
CHECK = "Checking revision 1    /    Edits in RAM"
CHANGED = "Folder changed    /    Draft in RAM"
CASES = ("keep", "lost", "conflict", "prefix", "controller")


class TestLink(Peer):
    """Present the controller's open/close interface over the USB fixture."""

    connected = False
    misses = 0

    async def reconnect(self):
        await self.close()
        if self.misses:
            self.misses -= 1
            raise ConnectionError("No advertisement during this scan")
        self.connect()
        self.connected = True

    async def close(self):
        if self.connected:
            self.radio.disconnect()
            self.connected = False


class UnconfirmedClose(TestLink):
    """One error before disconnection, one after. Leave the radio up on the first."""

    refused = None
    pause = None

    async def close(self):
        if not self.connected:
            return
        if self.refused is None:
            self.refused = time.monotonic()
            raise ConnectionError("Failed to disconnect")
        if self.connections == 1:
            self.pause = time.monotonic() - self.refused
        await super().close()
        if self.connections == 2:
            raise EOFError("No confirmation on final close")


class ReadError(study.Recorded):
    """Fail the first requested transfer after the RV64 reader selects its span."""

    def _read(self, number, span):
        if not self.attempts:
            return linux.Sample(error=errno.EIO)
        return super()._read(number, span)


async def paired(vm, peer, key, image, folder, hold, case, output):
    """Only the local QMP keyboard can respond to the controller's progress."""
    events = []
    first_notice = {}
    teardown = case == "teardown"
    retry = case == "read-error"
    pending = "Write unverified    /    Edits in RAM"
    offline = "Offline after publication"
    interrupted = "Link interrupted. Checking the trial again."

    def notify(message):
        events.append(message)
        first_notice.setdefault(message, time.monotonic())
        if message == "idle":
            wait(
                vm.capture,
                lambda s: s.says(16, s.h - 21, "F2  Select ThinkPad folder"),
                "offer",
            )
            vm.press("f2", "f3")
            if not hold:
                vm.press(*"rise")
        if message == offline:
            # Exercise the controller's real retry loop past the original
            # lifetime limit. These are failed scans, not elapsed scan time.
            peer.misses = 14
            vm.press(*"rise")
            wait(
                vm.capture,
                lambda s: s.note("sunrise ") and s.says(16, s.h - 40, UNKNOWN, CYAN),
                "offline edits",
            )
        if message == "Pausing requests after publication.":
            check(teardown and peer.connected, "Expected a live connection")
            vm.press(*"rise")
            wait(
                vm.capture,
                lambda s: s.note("sunrise ") and s.says(16, s.h - 40, pending, CYAN),
                "edits while still connected",
            )
        if message == "uncertain" and retry:
            (first,) = folder.attempts
            (read,) = first["reads"]
            check(
                folder.puts == [1]
                and not first["forwarded"]
                and read["errno"] == errno.EIO,
                "Expected the injected read error after one publication",
            )
            wait(
                vm.capture,
                lambda s: (
                    s.note("sunrise ")
                    and s.says(232, 57, "sun ", WHITE)
                    and s.says(16, s.h - 40, UNKNOWN, CYAN)
                    and s.says(16, s.h - 21, "F5  Check again with the same folder")
                ),
                "fresh check offered",
            )
            if output:
                vm.save(output / "read-error.png")
            vm.press("f5")

    vm.press(*"sun", "f6")
    async with asyncio.timeout(hold + 120):
        state = await follow(
            peer, key, image, Service(folder), offline=hold, notify=notify
        )
    misses = events.count(interrupted)
    check(
        state == "verified"
        and peer.connections == 1 + bool(hold)
        and misses == (14 if hold and not teardown else 0),
        "Wrong controller result",
    )
    wait(
        vm.capture,
        lambda s: (
            s.note("sunrise ")
            and s.says(16, s.h - 40, VERIFIED, CYAN)
            and s.says(232, 57, "sun ", WHITE)
        ),
        "verified earlier revision",
    )
    if retry and output:
        vm.save(output / "after-f5.png")
    vm.press("f6")
    wait(
        vm.capture,
        lambda s: s.says(s.w - 282, s.h - 21, "F6  Start radio", DIM),
        "radio stopped",
        10,
    )
    check(
        folder.puts == [1]
        and folder.reads == ([1, 1] if retry else [1])
        and verify.reopen(folder),
        "Controller reopen failed",
    )
    score.replay_live(folder.attempts, 3)
    record = {
        "case": case,
        "failed_scans": misses,
        "events": events,
        "connections": peer.connections,
        "att_writes": peer.writes,
        "publications": folder.puts,
        "reads": folder.reads,
        "attempts": folder.attempts,
        "reopened": "sun",
        "final": state,
    }
    if retry:
        check(
            events[-4:] == ["reading", "uncertain", "reading", "verified"]
            and folder.attempts[-1]["forwarded"],
            "Expected a fresh read on F5",
        )
        record["observed"] = [["sunrise", UNKNOWN], ["sunrise", VERIFIED]]
        if hold:
            pause = first_notice[interrupted] - first_notice[offline]
            check(pause >= hold, "Scan before the requested pause ended")
            record["seconds_to_first_miss"] = round(pause, 3)
    if teardown:
        check(
            events.count("Bluetooth disconnect unconfirmed.") == 2
            and events.count("Pausing requests after publication.") == 1
            and offline not in events
            and peer.pause is not None
            and peer.pause >= hold,
            "Missing disconnect evidence",
        )
        record.update(
            seconds_to_retry=round(peer.pause, 3),
            observed=[["sunrise", pending], ["sunrise", VERIFIED]],
        )
    return record


async def exercise(vm, peer, key, image, folder, hold, case, output):
    service = Service(folder)
    path = folder.path / folder.filename(1)
    radio, fresh = peer.radio, folder.fresh
    record = {"case": case}
    observed, requests, workers = [], [], []

    def shown(text, status, hint=None, save=None):
        wait(
            vm.capture,
            lambda s: (
                s.note(text + " ")
                and s.says(16, s.h - 40, status, CYAN)
                and (not hint or s.says(16, s.h - 21, hint))
                and (status == "RAM only" or s.says(232, 57, "sun ", WHITE))
            ),
            f"{text} / {status}",
            10,
        )
        observed.append([text, status])
        if save and output:
            vm.save(output / f"{save}.png")

    async def connect():
        peer.connect()
        return await Connection.open(peer, key, image)

    async def receive(expected):
        row = await link.poll()
        request = await link.request(row, service)
        check(request == expected, "Unexpected folder frame")
        response = service.reply(request)
        requests.append(
            [row.turn, request.op.decode(), request.number, response.op.decode()]
        )
        if request.op == b"R" and service.attempted:
            workers.append(fresh.generation)
        return row, response

    async def exchange(expected, answer):
        row, response = await receive(expected)
        check(response == answer, "Unexpected folder response")
        return await link.answer(row, response, service)

    vm.press(*"su", "f6")
    radio.wait(lambda: radio.advertising, 55)
    link = await connect()
    if case == "keep":
        # End the first connection after an ATT write acknowledged just
        # the first fragment of a poll, before the application sees it.
        monitor = link.monitor
        poll = x86_ble.encode(
            monitor.key, monitor.seq, REVISION, data=COMMAND.pack(0, 1, b"")
        )
        prefix = next(x86_ble.fragments(poll))
        check(
            not prefix[0] & 128 and radio.att(b"\x12\x09\0" + prefix) == b"\x13",
            "No prefix",
        )
        radio.disconnect()
        vm.press("n")
        shown("sun", "RAM only", "Waiting for a folder")
        link = await connect()
        record["interrupted_att"] = True
    else:
        vm.press("n")

    binding = service.binding
    await exchange(HELLO, Frame(b"O", binding, 0))
    shown("sun", "RAM only", "F2  Select ThinkPad folder")
    check(not (await link.poll()).length, "Offered draft before confirmation")
    vm.press("f2", "f3")
    shown("sun", WAIT)
    if case == "keep":
        # Same path, same slot, new open directory. Check both the live
        # descriptor's path guard and a new service's attachment id.
        old = folder.path.with_name("away")
        folder.path.rename(old)
        folder.path.mkdir()
        check((await link.serve(service)).changed, "Missing path change")
        shown("sun", CHANGED)
        radio.disconnect()
        with closing(Folder(folder.path, create=False)) as other:
            alternate = Service(other)
            check(alternate.binding != binding, "Repeated attachment")
            link = await connect()
            result = await link.serve(alternate)
            check(
                result.changed and not result.length and not alternate.attempted,
                "Accepted substitute",
            )
            shown("sun", CHANGED, save="changed")
            check(
                not any(folder.path.iterdir()) and not any(old.iterdir()),
                "Unexpected publication",
            )
        folder.path.rmdir()
        old.rename(folder.path)
        vm.press("f5")
        record["replacement_refused"] = True
    query = Frame(b"Q", binding)
    await exchange(query, Frame(b"O", binding, 0))
    if case == "keep":
        # The controller has seen a pending W but no page of its body.
        # Reconnect and require another check before the first dispatch.
        pending = await link.poll()
        check(pending.state == "queued" and pending.length == 18, "Premature dispatch")
        radio.disconnect()
        shown("sun", WAIT)
        check(not service.attempted and not folder.puts, "Publication before pull")
        link = await connect()
        await exchange(query, Frame(b"O", binding, 0))
        record["interrupted_before_pull"] = True
    if case == "lost":
        # The owner handed the final W page to ATT, but Linux never saw
        # the complete request. Only this service can rule out a put.
        row = await link.poll()
        check(row.state == "queued" and row.length == 18, "No pending write")
        peer.drop = True
        try:
            await link.request(row, service)
        except ConnectionError as exc:
            check(str(exc) == "Deliberate lost reply", "Unexpected interruption")
        else:
            raise AssertionError("Write page arrived")
        radio.disconnect()
        vm.press(*"rise")
        shown("sunrise", UNKNOWN, save="lost")
        link = await connect()
        await exchange(query, Frame(b"O", binding, 0))
        await exchange(Frame(b"R", binding, number=1), Frame(b"U", binding, number=1))
        shown("sunrise", WAIT)
        check(
            not any(folder.path.iterdir()) and not folder.puts and not folder.reads,
            "A lost page reached the store",
        )
        await exchange(query, Frame(b"O", binding, 0))
        await exchange(Frame(b"W", binding, data=b"sun"), Frame(b"A", binding))
        shown("sunrise", CHECK)
        await exchange(
            Frame(b"R", binding, number=2), Frame(b"D", binding, number=2, data=b"sun")
        )
        shown("sunrise", VERIFIED, save="recovered")
        saved = b"sun"
        record["lost_write_page"] = True
    else:
        row, receipt = await receive(Frame(b"W", binding, data=b"sun"))
        check(receipt == Frame(b"A", binding), "No publication")
        if case == "keep":
            shown("sun", "Write unverified    /    Edits in RAM")
            radio.disconnect()
            start = time.monotonic()
            print("  lost receipt, offline", hold, "seconds", flush=True)
            for i, char in enumerate("rise"):
                if i:
                    await asyncio.sleep(max(0, start + i * hold / 3 - time.monotonic()))
                vm.press(char)
                shown("sunrise"[: 4 + i], UNKNOWN)
            record["offline_seconds"] = round(time.monotonic() - start, 3)
            vm.press("f4")
            shown("sunrise", UNKNOWN, save="offline")
            wait(
                vm.capture,
                lambda s: s.says(s.w - 146, s.h - 21, "Worker replaced", DIM),
                "worker",
            )
            link = await connect()
            await exchange(query, Frame(b"O", binding))
            row, reply = await receive(Frame(b"R", binding, number=1))
            check(
                reply == Frame(b"D", binding, number=1, data=b"sun"),
                "First read failed",
            )
            partial = await link.page(row.turn, PUSH, reply.encode()[:BLOCK])
            check(
                partial.received == BLOCK and partial.state == "reading",
                "Premature verification",
            )
            shown("sunrise", CHECK)
            radio.disconnect()
            fresh.retire()
            shown("sunrise", UNKNOWN)
            link = await connect()
            await exchange(query, Frame(b"O", binding))
            # A late suffix from the previous read cannot settle this one.
            try:
                await link.page(row.turn, PUSH + BLOCK, reply.encode()[BLOCK:])
            except ConnectionError as exc:
                check(
                    str(exc) == "Workspace refused this fragment", "Unexpected refusal"
                )
            else:
                raise AssertionError("Stale response accepted")
            # Reopen after the deliberately refused transfer.
            radio.disconnect()
            link = await connect()
            await exchange(query, Frame(b"O", binding))
            shown("sunrise", CHECK)
            await exchange(
                Frame(b"R", binding, number=3),
                Frame(b"D", binding, number=3, data=b"sun"),
            )
            check(workers[1] == workers[0] + 1, "Read worker survived retirement")
            shown("sunrise", VERIFIED, save="verified")
            record.update(
                lost_receipt=True, interrupted_reply_bytes=BLOCK, refused_suffix=True
            )
            saved = b"sun"
        else:
            await link.answer(row, receipt, service)
            vm.press(*"rise")
            shown("sunrise", CHECK)
            check(path.read_bytes() == b"sun", "Wrong saved copy")
            path.write_bytes(b"sin")  # External edit of the same length.
            await exchange(
                Frame(b"R", binding, number=1),
                Frame(b"D", binding, number=1, data=b"sin"),
            )
            shown("sunrise", CONFLICT, save="conflict")
            saved = b"sin"
    check(
        folder.puts == [1]
        and list(folder.path.iterdir()) == [path]
        and reopen(path) == saved,
        "Independent reopen failed",
    )
    record["reopened"] = saved.decode()
    score.replay_live(folder.attempts, 3)
    vm.press("f3", "f5")
    final = await link.poll()
    check(
        not final.length
        and final.state
        == {"lost": "verified", "conflict": "different", "keep": "verified"}[case],
        "New request after final check",
    )
    record.update(
        connections=peer.connections,
        att_writes=peer.writes,
        observed=observed,
        requests=requests,
        publications=folder.puts,
        reads=folder.reads,
        workers=workers,
        attempts=folder.attempts,
        final=final.state,
    )
    return record


def prepare_folder(root):
    folder = root / "copy"
    folder.mkdir()
    return folder


def consumed(raw, opened, at):
    """The selector clears the trial. OVMF can date that FAT directory entry."""
    entry = x86_media.ROOT_LBA * 512 + 2 * 32
    check(raw[entry : entry + 11] == b"POSBOOT UPD", "Wrong trial directory entry")
    expected = bytearray(raw)
    expected[at + 512 : at + 1024] = bytes(512)
    for start, end in ((18, 20), (22, 26)):
        stamp = slice(entry + start, entry + end)
        expected[stamp] = opened[stamp]
    check(expected == opened, "Unexpected USB change before editing")
    return opened[entry : entry + 32] != raw[entry : entry + 32]


async def run(
    accel, key, kit, confirmed, image, fresh, binary, disk, hold, case, output
):
    launch = case in ("controller", "teardown", "read-error")
    store = ReadError if case == "read-error" else study.Recorded
    if launch:
        entry, _ = startup.profile(kit[0])
        trace = secrets.token_bytes(16)
        raw, at = preview.disk(entry, kit[1], kit[2], trace)
    else:
        raw, at, _, trace = dwell.one_shot(key, kit, image)
    with (
        TemporaryDirectory(dir=disk) as tmp,
        closing(store(prepare_folder(Path(tmp)), fresh, binary)) as folder,
        patch.object(ble_usb, "Controller", rehearse.Radio),
        media.guest(
            accel,
            raw,
            revision=16,
            files=kit[2],
            witness=True,
            variable_store=guest.variables(raw),
        ) as env,
    ):
        radio, capture, _, stick, internal = env
        vm = Guest(radio.monitor, radio.work)
        before = internal.read_bytes()

        def boot_order():
            return ovmf.selection(
                radio.variables.read_bytes(), expected_path=guest.device_path(raw)
            )

        if launch:
            op = await rehearse.dashboard(radio, capture)
            summary = await route.inspect(op, key)
            prior = boot_order()
            check(
                summary["route"]["short_match"] and prior["next"] is None,
                "Unexpected boot path",
            )
            stall.resets(radio.monitor)
            _, receipt, _, raw = await rehearse.stage(
                op, key, confirmed, image, stick, at, prior, boot_order
            )
        with rehearse.live_radio(radio):
            try:
                wait(
                    vm.capture,
                    lambda s: s.says(16, s.h - 40, "RAM only", CYAN),
                    "editor",
                    50,
                )
                order = boot_order()
                check(
                    order["next"] is None and not radio.advertising,
                    "Unexpected boot or radio",
                )
                opened = stick.read_bytes()
                dated = consumed(raw, opened, at)
                counters = boot.stats(radio)
                if launch:
                    check(
                        order == prior
                        and stall.resets(radio.monitor) == ["guest-reset"],
                        "Wrong trial restart",
                    )
                    link = (
                        UnconfirmedClose(radio)
                        if case == "teardown"
                        else TestLink(radio)
                    )
                    record = await paired(
                        vm,
                        link,
                        trace,
                        image,
                        folder,
                        hold,
                        case,
                        output if accel == "kvm" else None,
                    )
                    record.update(
                        boot_next_consumed=True,
                        patch_bytes=receipt["changed_bytes_sent"],
                    )
                elif case == "prefix":
                    record = await long.run(
                        vm,
                        radio,
                        trace,
                        image,
                        folder,
                        output if accel == "kvm" else None,
                    )
                else:
                    record = await exercise(
                        vm,
                        Peer(radio),
                        trace,
                        image,
                        folder,
                        hold,
                        case,
                        output if accel == "kvm" else None,
                    )
                check(boot.stats(radio) == counters, "Disk I/O during editing")
                vm.press("esc")
                wait(
                    vm.capture,
                    lambda s: s.says(
                        16, s.h - 40, "Leave and discard this draft?", CYAN
                    ),
                    "local exit",
                )
                vm.press("esc")
                radio.native = True
                op = await rehearse.dashboard(radio, capture)
                async with operator.maintenance(op, key, development=True) as job:
                    state = await job.status()
                    check(
                        (state["slot"], state["sequence"], state["kind"])
                        == (1, 2, slots.KEEP)
                        and not state["seq_a"]
                        and not state["selected"],
                        "Missing fallback",
                    )
                check(
                    boot_order() == order and not stall.resets(radio.monitor),
                    "Unexpected boot change",
                )
                writes, reads = boot.stats(radio)
                check(stick.read_bytes() == opened, "USB changed after consumption")
                check(internal.read_bytes() == before, "Internal fixture changed")
                return dict(
                    record,
                    accelerator=accel,
                    qemu=radio.monitor.greeting["QMP"]["version"]["qemu"],
                    trial_consumed=True,
                    update_timestamp_changed=dated,
                    usb_identical_after_start=True,
                    returned_sequence=state["sequence"],
                    returned_slot=state["slot"],
                    boot_order_unchanged=True,
                    usb_write_bytes=writes,
                    internal_read_bytes=reads,
                    internal_identical=True,
                    internal_write_or_discard_attempts=0,
                    internal_read_bytes_while_editing=0,
                )
            except Exception:
                vm.save(output / "failure.png")
                raise
