"""Run the EFI mailbox against the actual folder protocol without a radio."""

import asyncio
import os
import shutil
import subprocess
import tempfile
import unittest
from collections import Counter
from contextlib import nullcontext
from itertools import product
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from bench.input_lab.wire import FRAME
from bench.keep_radio import build, controller, cuts, protocol, score, trial, verify
from bench.keep_radio.protocol import BLOCK, PAGE, PUSH, Connection, Service
from bench.operator.note_folder import ObservedFolder
from bench.portable_keep.service import HEADER, MAX_TEXT, UNAVAILABLE, Frame
from tools import build_x86, kloc, portable


class Profile(unittest.TestCase):
    @unittest.skipUnless(
        shutil.which(build_x86.compiler()) and shutil.which(build_x86.linker()[0]),
        "EFI toolchain",
    )
    def test_signed_slot_only(self):
        image, meta = build.bundle()
        self.assertTrue(image and not len(image) % 512)
        for name in ("workspace", "trial"):
            self.assertLessEqual(meta[name]["lines"], kloc.BUDGETS["stage1"])
        files = meta["workspace"]["inputs"]
        self.assertIn("worlds/portable/keep.c", files)
        self.assertFalse(
            {Path(p).name for p in files} & {"media.c", "discover.c", "main.c"}
        )
        self.assertNotIn("bench/keep_radio/transport.c", build.cycle.PARENT)
        self.assertFalse(any("keep_radio" in f for f in portable.inputs()))

    def test_identification_precedes_any_folder_poll(self):
        async def exercise():
            link = AsyncMock()
            with (
                patch.object(protocol.Monitor, "open", return_value=link),
                patch.object(
                    protocol.protocol,
                    "identify",
                    side_effect=ValueError("Unexpected trial"),
                ) as identify,
            ):
                with self.assertRaisesRegex(ValueError, "Unexpected trial"):
                    await Connection.open(Mock(), bytes(16), bytes(512))
                identify.assert_awaited_once_with(
                    link, protocol.controller.expected(bytes(512))
                )
                link.exchange.assert_not_awaited()

        asyncio.run(exercise())

    def test_consumption_is_limited_to_one_header_and_its_fat_dates(self):
        with patch.object(trial.x86_media, "ROOT_LBA", 0):
            raw = bytearray(4096)
            raw[64:75] = b"POSBOOT UPD"
            raw[1024:1536] = b"x" * 512
            opened = bytearray(raw)
            opened[1024:1536] = bytes(512)
            self.assertFalse(trial.consumed(raw, opened, 512))
            opened[82:84] = b"xx"
            opened[86:90] = b"xxxx"
            self.assertTrue(trial.consumed(raw, opened, 512))
            for index in (20, 64, 81, 84, 85, 90, 1023, 1024, 1535, 1536, 4095):
                changed = opened.copy()
                changed[index] ^= 1
                with self.assertRaisesRegex(ValueError, "Unexpected USB"):
                    trial.consumed(raw, changed, 512)

    def test_short_invalid_and_unexpected_pages(self):
        def page(turn=1, length=15, offset=protocol.NONE, received=0, state=0, flags=0):
            return protocol.STATUS.pack(
                b"KRP1", turn, length, offset, received, state, flags
            ).ljust(FRAME, b"\0")

        for raw in (
            page()[:-1],
            page() + b"x",
            page()[:-1] + b"x",
            page(turn=0),
            page(length=14),
            page(length=4112),
            page(offset=1),
            page(offset=PAGE),
            page(received=1),
            page(received=4112),
            page(state=8),
            page(flags=4),
            page(length=100, received=PAGE, state=3, flags=8),
            page(length=100, received=PAGE, state=4, flags=4),
            page(length=100, received=PAGE, offset=0, state=3, flags=4),
            page(length=100, received=PAGE - 1, state=3, flags=4),
            page(length=PAGE, received=PAGE, state=3, flags=4),
        ):
            with self.assertRaises(ValueError):
                protocol.Page.parse(raw)


class IndependentCheck(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path = self.root / "selected"
        self.folder = ObservedFolder(self.path)
        self.addCleanup(self.folder.close)
        self.file = self.path / self.folder.filename(1)

    def test_reopen_uses_the_original_folder_and_checks_the_only_entry(self):
        self.assertFalse(verify.reopen(self.folder))
        self.folder.put(1, b"sun")
        self.assertTrue(verify.reopen(self.folder))
        extra = self.path / ".another"
        extra.write_bytes(b"sun")
        self.assertFalse(verify.reopen(self.folder))
        extra.unlink()
        saved = self.path.rename(self.root / "saved")
        self.path.mkdir()
        self.file.write_bytes(b"sun")
        self.assertFalse(verify.reopen(self.folder))
        self.file.unlink()
        self.path.rmdir()
        self.path.symlink_to(saved, target_is_directory=True)
        self.assertFalse(verify.reopen(self.folder))
        self.path.unlink()
        saved.rename(self.path)
        self.assertTrue(verify.reopen(self.folder))
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], []))

    def test_reopen_requires_exact_bytes_and_a_regular_file(self):
        for content in (b"", b"sin", b"sun\n", b"sunrise"):
            self.file.write_bytes(content)
            self.assertFalse(verify.reopen(self.folder))
            self.assertEqual(self.file.read_bytes(), content)
        self.file.unlink()
        other = self.root / "other"
        other.write_bytes(b"sun")
        self.file.symlink_to(other)
        self.assertFalse(verify.reopen(self.folder))
        self.file.unlink()
        os.mkfifo(self.file)
        self.assertFalse(verify.reopen(self.folder))

    def test_a_failed_or_silent_process_cannot_attest_to_the_copy(self):
        self.folder.put(1, b"sun")
        for outcome in (OSError(), subprocess.TimeoutExpired("check", 5), b""):
            with patch.object(subprocess, "check_output", side_effect=[outcome]):
                self.assertFalse(verify.reopen(self.folder))
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], []))

    def test_replacing_the_named_file_during_the_check_is_inconclusive(self):
        self.folder.put(1, b"sun")
        selected = os.fstat(self.folder.fd)
        original_read = os.read

        def replace_after_read(fd, count):
            data = original_read(fd, count)
            self.file.rename(self.root / "moved")
            self.file.write_bytes(data)
            return data

        with patch.object(os, "read", side_effect=replace_after_read):
            self.assertFalse(
                verify.matches(self.path, selected.st_dev, selected.st_ino)
            )
        self.assertTrue(verify.reopen(self.folder))

    def test_a_late_change_is_reported_separately_without_republishing(self):
        async def verified(link, key, image, service, **options):
            service.folder.put(1, b"sun")
            self.file.write_bytes(b"sin")
            return "verified"

        with (
            patch.object(controller, "default_key"),
            patch.object(controller, "controller_key"),
            patch.object(controller, "Radio"),
            patch.object(controller, "announce") as announce,
            patch.object(controller.linux, "alignment"),
            patch.object(
                controller.workshop, "workshop", return_value=nullcontext((None, None))
            ),
            patch.object(controller, "follow", side_effect=verified) as follow,
            self.assertRaisesRegex(SystemExit, "verified an earlier read"),
        ):
            asyncio.run(controller.serve(self.path, bytes(512), 0))
        follow.assert_awaited_once()
        self.assertFalse(
            any("found only" in call.args[0] for call in announce.call_args_list)
        )
        self.assertEqual(self.file.read_bytes(), b"sin")


@unittest.skipUnless(shutil.which("cc"), "C compiler")
class Recovery(unittest.TestCase):
    def test_interrupt_every_recovery(self):
        async def exercise(efi, size):
            text = (b"sunrise" * (1 + size // 7))[:size]
            _, wire = await cuts.one(efi, text)
            results = Counter()
            sides = ("before", "after")
            for i, side in product(range(1, len(wire) + 1), sides):
                first = i, side
                _, recovery = await cuts.one(efi, text, first)
                self.assertEqual(wire[:i], recovery[:i])
                # Recovery can add a query, abandon a partial read or stop
                # immediately. Enumerate its actual remaining exchanges.
                for j, later in product(range(i + 1, len(recovery) + 1), sides):
                    row, seen = await cuts.one(efi, text, first, (j, later))
                    self.assertEqual(recovery[:j], seen[:j])
                    results[row["reads"]] += 1
            return results

        with tempfile.TemporaryDirectory() as tmp:
            efi = cuts.compile_editor(Path(tmp))
            for size, counts in (
                (3, [388, 99, 9]),
                (96, [466, 455, 169]),
                (180, [550, 925, 625]),
            ):
                with self.subTest(size=size):
                    self.assertEqual(
                        asyncio.run(exercise(efi, size)), dict(enumerate(counts, 1))
                    )


@unittest.skipUnless(shutil.which("cc"), "C compiler")
class Mailbox(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.efi = cuts.compile_editor(Path(directory.name))

    def setUp(self):
        self.link = Connection(cuts.Local(self.efi))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = ObservedFolder(Path(directory.name))
        self.addCleanup(self.folder.close)
        self.service = Service(self.folder)
        self.binding = self.service.binding

    def key(self, scan, draft=b""):
        return self.efi.press(scan, draft, len(draft))

    def reconnect(self):
        self.efi.connection(0)
        self.efi.connection(1)

    async def confirm(self, data=b"sun"):
        self.assertFalse(self.key(12))
        self.assertFalse(self.key(13, data))
        self.assertEqual((await self.link.serve(self.service)).state, "idle")
        self.assertTrue(self.key(12))
        self.assertFalse(self.key(13))
        self.assertFalse((await self.link.poll()).length)
        self.assertTrue(self.key(13, data))
        self.assertFalse(self.key(13, b"sunrise"))
        pending = await self.link.serve(self.service)
        self.assertEqual(
            (pending.state, pending.length), ("queued", HEADER.size + len(data))
        )

    async def test_interruption_on_either_side_of_each_exchange(self):
        sweep = await cuts.sweep(self.efi)
        self.assertEqual(len(sweep["cuts"]), 26)
        self.assertEqual(sweep["baseline"]["final"], "verified")
        self.assertTrue(all(row["puts"] == 1 for row in sweep["cuts"]))
        self.assertEqual(
            [row["cut"] for row in sweep["cuts"] if row["confirmed_no_attempt"]],
            [(8, "after")],
        )
        self.assertEqual(score.replay(sweep), {"verified": 26, "uncertain": 0})
        lost = next(r for r in sweep["cuts"] if r["confirmed_no_attempt"])
        self.assertEqual((lost["handed_to_link"], lost["write_frame_bytes"]), (2, 36))
        lost["confirmed_no_attempt"] = 0
        with self.assertRaisesRegex(ValueError, "Unexpected outcome"):
            score.replay(sweep)
        lost["confirmed_no_attempt"] = 1
        sweep["cuts"][-1]["reads"] += 1
        with self.assertRaisesRegex(ValueError, "Unexpected outcome"):
            score.replay(sweep)

    async def test_controller_reauthenticates_without_repeating_publication(self):
        radio = AsyncMock()
        events = []

        def notify(message):
            events.append(message)
            if message == "idle":
                self.key(12)
                self.key(13, b"sun")
            elif message == "Offline after publication":
                self.reconnect()

        with (
            patch.object(Connection, "open", return_value=self.link) as identify,
            patch.object(controller.asyncio, "sleep", new=AsyncMock()),
        ):
            result = await controller.follow(
                radio,
                bytes(16),
                bytes(512),
                self.service,
                offline=60,
                reconnects=0,
                notify=notify,
            )
        self.assertEqual(result, "verified")
        self.assertEqual(
            (
                identify.await_count,
                radio.reconnect.await_count,
                radio.close.await_count,
            ),
            (2, 2, 2),
        )
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], [1]))
        self.assertEqual(events.count("Offline after publication"), 1)

    async def test_another_controller_cannot_claim_an_old_verification(self):
        await self.confirm()
        await self.link.serve(self.service)
        await self.link.serve(self.service)
        self.reconnect()
        radio = AsyncMock()
        with (
            patch.object(Connection, "open", return_value=self.link),
            self.assertRaisesRegex(ValueError, "No matching check"),
        ):
            await controller.follow(
                radio, bytes(16), bytes(512), Service(self.folder), notify=Mock()
            )
        radio.close.assert_awaited_once()

    async def test_uncertain_disconnect_neither_skips_pause_nor_claims_an_outage(self):
        radio = AsyncMock()
        radio.close.side_effect = [ConnectionError("BlueZ"), EOFError()]
        events = []

        def notify(message):
            events.append(message)
            if message == "idle":
                self.key(12)
                self.key(13, b"sun")

        async def pause(seconds):
            self.assertLess(sleep.await_count, 12, "Controller made no progress")
            if seconds == 60:
                self.assertEqual((self.folder.puts, self.folder.reads), ([1], []))
                self.reconnect()

        with (
            patch.object(Connection, "open", return_value=self.link) as identify,
            patch.object(controller.asyncio, "sleep", side_effect=pause) as sleep,
        ):
            state = await controller.follow(
                radio,
                bytes(16),
                bytes(512),
                self.service,
                offline=60,
                reconnects=0,
                notify=notify,
            )
        self.assertEqual(state, "verified")
        self.assertEqual(identify.await_count, 2)
        self.assertEqual([c.args[0] for c in sleep.await_args_list].count(60), 1)
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], [1]))
        self.assertNotIn("Offline after publication", events)
        self.assertEqual(events.count("Bluetooth disconnect unconfirmed."), 2)

    async def test_live_binding_outlasts_repeated_scan_failures(self):
        radio = AsyncMock()
        radio.reconnect.side_effect = [
            *([ConnectionError()] * 15),
            None,
            *([OSError("No adapter")] * 17),
            None,
        ]

        def notify(message):
            if message == "idle":
                self.key(12)
                self.key(13, b"sun")
            elif message == "Offline after publication":
                self.reconnect()

        with (
            patch.object(Connection, "open", return_value=self.link) as identify,
            patch.object(controller.asyncio, "sleep", new=AsyncMock()),
        ):
            state = await controller.follow(
                radio, bytes(16), bytes(512), self.service, offline=1, notify=notify
            )
        self.assertEqual(state, "verified")
        self.assertEqual((radio.reconnect.await_count, identify.await_count), (34, 2))
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], [1]))

    async def test_retry_stops_on_cancellation_or_wrong_identity(self):
        for error in (asyncio.CancelledError(), ValueError("Wrong trial")):
            radio = AsyncMock()
            radio.close.side_effect = OSError("Teardown failed")
            with (
                self.subTest(error=error),
                patch.object(Connection, "open", side_effect=error),
                self.assertRaises(type(error)),
            ):
                await controller.follow(
                    radio, bytes(16), bytes(512), self.service, notify=Mock()
                )
            radio.reconnect.assert_awaited_once()
            radio.close.assert_awaited_once()

    async def test_controller_reports_unavailable_until_a_new_offer(self):
        events = []

        def notify(message):
            events.append(message)
            if message == "folder unavailable":
                self.assertTrue(self.key(15))
            elif message == "idle":
                self.assertTrue(self.key(12))
                self.assertTrue(self.key(13, b"sun"))

        with (
            patch.object(Connection, "open", return_value=self.link),
            patch.object(controller.asyncio, "sleep", new=AsyncMock()),
            patch.object(
                self.service,
                "offer",
                side_effect=[
                    UNAVAILABLE,
                    Frame(b"O", self.binding, 0),
                    Frame(b"O", self.binding, 0),
                    Frame(b"O", self.binding, 0),
                ],
            ),
        ):
            state = await controller.follow(
                AsyncMock(), bytes(16), bytes(512), self.service, notify=notify
            )
        self.assertLess(events.index("folder unavailable"), events.index("idle"))
        self.assertEqual(state, "verified")
        self.assertEqual(self.folder.puts, [1])

    async def test_f5_after_a_failed_read_rechecks_the_original_copy(self):
        await self.confirm()
        events = []

        def notify(message):
            events.append(message)
            if message == "uncertain":
                self.assertEqual(self.folder.puts, [1])
                self.assertTrue(self.key(15))

        with (
            patch.object(Connection, "open", return_value=self.link),
            patch.object(self.folder, "read", side_effect=[OSError(), b"sun"]) as read,
        ):
            async with asyncio.timeout(5):
                state = await controller.follow(
                    AsyncMock(), bytes(16), bytes(512), self.service, notify=notify
                )
        self.assertEqual(state, "verified")
        self.assertEqual(events[-3:], ["uncertain", "reading", "verified"])
        self.assertEqual([call.args for call in read.call_args_list], [(1,), (1,)])
        self.assertEqual(self.folder.puts, [1])
        self.assertTrue(verify.reopen(self.folder))

    async def test_the_physical_study_declines_other_text(self):
        await self.confirm(b"test")
        with (
            patch.object(Connection, "open", return_value=self.link),
            self.assertRaisesRegex(ValueError, "test word"),
        ):
            await controller.follow(
                AsyncMock(), bytes(16), bytes(512), self.service, notify=Mock()
            )
        self.assertFalse(self.folder.puts)

    async def test_occupied_folder_after_confirmation_blocks_dispatch(self):
        await self.link.serve(self.service)
        self.key(12)
        self.key(13, b"sun")
        (self.folder.path / "other").touch()
        blocked = await self.link.serve(self.service)
        self.assertEqual(blocked.state, "different")
        self.assertFalse(blocked.length or self.folder.puts)

    async def test_storage_outage_during_offer_query_and_before_put(self):
        def failed_listing():
            return patch(
                "bench.portable_keep.service.os.listdir",
                side_effect=OSError("I/O error"),
            )

        with failed_listing():
            self.assertEqual((await self.link.serve(self.service)).state, "idle")
        self.assertFalse(self.key(12))
        self.assertTrue(self.key(15))
        await self.confirm()
        self.reconnect()
        with failed_listing():
            row = await self.link.serve(self.service)
            self.assertEqual((row.state, row.length), ("queued", 0))
            self.assertFalse(self.service.queried)
        self.assertTrue(self.key(15))
        row = await self.link.serve(self.service)
        request = await self.link.request(row, self.service)
        with failed_listing():
            reply = self.service.respond(row, request)
        self.assertEqual(reply, UNAVAILABLE)
        self.assertFalse(self.service.attempted or self.service.queried)
        self.assertEqual(
            (await self.link.answer(row, reply, self.service)).state, "uncertain"
        )
        for state in ("reading", "queued", "queued", "reading", "verified"):
            self.assertEqual((await self.link.serve(self.service)).state, state)
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], [1]))

    async def pending_read_after_loss(self):
        await self.confirm()
        row = await self.link.poll()
        self.assertEqual(
            await self.link.request(row, self.service),
            Frame(b"W", self.binding, data=b"sun"),
        )
        self.reconnect()
        read = await self.link.serve(self.service)
        self.assertEqual(
            await self.link.request(read, self.service),
            Frame(b"R", self.binding, number=1),
        )
        return read

    async def test_negative_reply_requires_current_turn_attachment_slot_revision_and_number(
        self,
    ):
        for fake in (
            Frame(b"U", self.binding, number=2),
            Frame(b"U", 0, number=1),
            Frame(b"U", self.binding, number=1, slot=2),
            Frame(b"U", self.binding, revision=2, number=1),
            Frame(b"U", self.binding, number=1, data=b"x"),
        ):
            with self.subTest(reply=fake):
                self.link = Connection(cuts.Local(self.efi))
                read = await self.pending_read_after_loss()
                with self.assertRaises(ConnectionError):
                    await self.link.answer(read, fake, self.service)
                self.assertEqual((await self.link.poll()).state, "uncertain")
                self.assertFalse(self.folder.puts)
        self.link = Connection(cuts.Local(self.efi))
        old = await self.pending_read_after_loss()
        self.reconnect()
        with self.assertRaises(ConnectionError):
            await self.link.answer(
                old, Frame(b"U", self.binding, number=1), self.service
            )
        self.assertEqual((await self.link.poll()).state, "uncertain")

    async def test_recheck_the_offer_after_ruling_out_an_attempt(self):
        read = await self.pending_read_after_loss()
        reply = self.service.reply(Frame(b"R", self.binding, number=1))
        self.assertEqual(reply, Frame(b"U", self.binding, number=1))
        self.assertEqual(
            (await self.link.answer(read, reply, self.service)).state, "queued"
        )
        foreign = self.folder.path / self.folder.filename(1)
        foreign.write_bytes(b"sin")
        self.assertEqual((await self.link.serve(self.service)).state, "different")
        self.assertEqual(self.link.monitor.disclosures, 1)
        self.assertFalse(self.folder.puts)
        self.assertEqual(foreign.read_bytes(), b"sin")

    async def test_no_retry_after_put_even_when_the_folder_is_empty(self):
        await self.confirm()
        with patch.object(self.folder, "put", side_effect=OSError("No space")) as put:
            self.assertEqual((await self.link.serve(self.service)).state, "uncertain")
            put.assert_called_once_with(1, b"sun")
        self.assertTrue(self.service.attempted)
        for i in range(2):
            if i:
                self.assertTrue(self.key(15))
            self.assertEqual((await self.link.serve(self.service)).state, "reading")
            self.assertEqual((await self.link.serve(self.service)).state, "uncertain")
        self.assertEqual(
            self.service.reply(Frame(b"W", self.binding, data=b"sun")).op, b"X"
        )
        self.assertEqual(self.link.monitor.disclosures, 1)
        self.assertFalse(list(self.folder.path.iterdir()))

    async def test_negative_reply_cannot_override_receipt(self):
        await self.confirm()
        read = await self.link.serve(self.service)
        await self.link.request(read, self.service)
        with self.assertRaises(ConnectionError):
            await self.link.answer(
                read, Frame(b"U", self.binding, number=1), self.service
            )
        self.assertEqual((await self.link.poll()).state, "uncertain")
        self.assertTrue(self.key(15))
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual(self.folder.puts, [1])

    async def test_maximum_transfer_checks_every_byte(self):
        data = b"0123456789abcdef" * 256
        await self.confirm(data)
        self.assertTrue(self.key(14))
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.reconnect()
        self.key(15)
        self.assertFalse((await self.link.poll()).length)
        self.assertEqual(self.folder.puts, [1])
        self.assertEqual(self.folder.read(1), data)

    async def cut_before_next_page(self, side="before"):
        monitor = self.link.monitor
        # Poll, pull the next page, then interrupt the following pull.
        monitor.cut = len(monitor.wire) + 3, side
        with self.assertRaises(cuts.Cut):
            await self.link.serve(self.service)
        self.reconnect()
        self.assertFalse(self.folder.puts)
        return await self.link.poll()

    async def test_resume_each_page_through_multiple_reconnects(self):
        data = b"abc" * 111
        await self.confirm(data)
        for i in (1, 2, 3):
            row = await self.cut_before_next_page()
            self.assertEqual(row.prefix, i * PAGE)
            self.assertEqual(len(self.service.pending[-1]), row.prefix)
            self.assertTrue(self.key(14))
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertIsNone(self.service.pending)
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual(
            (self.link.monitor.disclosures, self.link.monitor.sent),
            (1, len(data) + HEADER.size),
        )
        self.assertEqual(self.folder.puts, [1])
        self.assertEqual(self.folder.read(1), data)

    async def test_missing_page_requires_a_negative_check_before_a_new_frame(self):
        data = b"abc" * 111
        await self.confirm(data)
        row = await self.cut_before_next_page("after")
        self.assertEqual(row.prefix, 2 * PAGE)
        self.assertEqual(len(self.service.pending[-1]), PAGE)
        self.assertEqual((await self.link.serve(self.service)).state, "uncertain")
        self.assertIsNone(self.service.pending)
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "queued")
        self.assertEqual(self.link.monitor.sent, 2 * PAGE)
        self.assertFalse(self.folder.puts)
        self.assertFalse(self.service.queried)
        self.assertEqual(
            self.service.reply(Frame(b"W", self.binding, data=data)).op, b"X"
        )
        self.assertTrue(self.key(14))
        self.assertFalse(self.key(13, b"sunrise"))
        self.assertEqual((await self.link.serve(self.service)).state, "queued")
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual(self.link.monitor.disclosures, 2)
        self.assertEqual(self.folder.puts, [1])
        self.assertEqual(self.folder.read(1), data)

    async def test_corrupt_prefix_cannot_collect_a_suffix(self):
        await self.confirm(b"abc" * 111)
        await self.cut_before_next_page()
        self.service.pending[-1][-1] ^= 1
        with self.assertRaises(ConnectionError):
            await self.link.serve(self.service)
        self.assertEqual(self.link.monitor.sent, PAGE)
        self.reconnect()
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "queued")
        self.assertEqual(self.link.monitor.sent, PAGE)
        self.assertFalse(self.folder.puts)

    async def test_partial_write_refuses_read_data_and_receipts(self):
        for fake in (
            Frame(b"D", self.binding, number=1, data=b"abc" * 111),
            Frame(b"A", self.binding),
        ):
            with self.subTest(fake.op):
                self.link = Connection(cuts.Local(self.efi))
                await self.confirm(b"abc" * 111)
                row = await self.cut_before_next_page()
                with self.assertRaises(ConnectionError):
                    await self.link.page(row.turn, PUSH, fake.encode()[:BLOCK])
                self.assertEqual((await self.link.poll()).state, "uncertain")
                self.reconnect()
                self.assertEqual((await self.link.serve(self.service)).state, "reading")
                self.assertEqual((await self.link.serve(self.service)).state, "queued")
                self.assertFalse(self.folder.puts)

    async def test_new_service_cannot_continue_on_the_same_directory(self):
        await self.confirm(b"abc" * 111)
        await self.cut_before_next_page()
        other = Service(self.folder)
        blocked = await self.link.serve(other)
        self.assertTrue(blocked.changed)
        self.assertFalse(other.pending or other.attempted or self.folder.puts)
        self.assertEqual(self.link.monitor.sent, PAGE)

    async def test_a_second_page_changes_the_interruption_boundary(self):
        for size in (PAGE - HEADER.size, PAGE - HEADER.size + 1):
            result = await cuts.sweep(self.efi, size)
            score.replay(result)
            missed = [
                row["cut"] for row in result["cuts"] if row["confirmed_no_attempt"]
            ]
            expected = [(8, "after")]
            if size + HEADER.size > PAGE:
                expected.append((9, "after"))
            self.assertEqual(missed, expected)

    async def test_wrong_attachment_never_pulls_a_write_page(self):
        await self.confirm()
        row = await self.link.poll()
        other = Service(self.folder)
        self.assertNotEqual(other.binding, self.binding)
        self.assertIsNone(await self.link.request(row, other))
        refused = await self.link.serve(other)
        self.assertTrue(refused.changed)
        self.assertEqual(refused.state, "queued")
        self.assertFalse(self.folder.puts)
        self.reconnect()
        self.assertEqual((await self.link.serve(self.service)).state, "queued")
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual(self.folder.puts, [1])

    async def test_query_can_resume_write_can_only_be_checked(self):
        await self.link.serve(self.service)
        self.key(12)
        self.efi.connection(0)
        self.assertTrue(self.key(13, b"sun"))
        self.assertFalse((await self.link.poll()).length)
        self.efi.connection(1)
        stale = await self.link.poll()
        await self.link.request(stale, self.service)
        self.reconnect()
        with self.assertRaises(ConnectionError):
            await self.link.answer(stale, Frame(b"O", self.binding, 0), self.service)
        current = await self.link.serve(self.service)
        self.assertEqual(current.state, "queued")
        self.assertEqual(
            await self.link.request(current, self.service),
            Frame(b"W", self.binding, data=b"sun"),
        )
        self.reconnect()
        await self.link.serve(self.service)
        check = await self.link.poll()
        self.assertEqual(
            await self.link.request(check, self.service),
            Frame(b"R", self.binding, number=1),
        )
        self.assertFalse(self.folder.puts)

    async def test_lost_receipt_and_partial_read_renew_the_check(self):
        await self.confirm()
        row = await self.link.poll()
        request = await self.link.request(row, self.service)
        self.assertEqual(self.service.reply(request), Frame(b"A", self.binding))
        self.reconnect()
        row = await self.link.serve(self.service)
        read = await self.link.request(row, self.service)
        data = self.service.reply(read).encode()
        first = await self.link.page(row.turn, PUSH, data[:BLOCK])
        self.assertEqual((first.state, first.received), ("reading", BLOCK))
        self.reconnect()
        check = await self.link.serve(self.service)
        with self.assertRaises(ConnectionError):
            await self.link.page(row.turn, PUSH + BLOCK, data[BLOCK:])
        self.assertEqual(check, await self.link.poll())
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], [1, 1]))

    async def test_changed_path_stops_a_partial_reply(self):
        await self.confirm()
        row = await self.link.serve(self.service)
        data = self.service.reply(await self.link.request(row, self.service))
        with (
            patch.object(self.service, "current", side_effect=[True, False]),
            self.assertRaisesRegex(ConnectionError, "Attachment changed"),
        ):
            await self.link.answer(row, data, self.service)
        self.reconnect()
        self.assertEqual((await self.link.poll()).state, "uncertain")
        self.assertEqual(self.folder.puts, [1])

    async def test_ambiguous_sync_still_needs_a_fresh_read(self):
        await self.confirm()
        self.folder._sync_directory = Mock(side_effect=OSError())
        self.assertEqual((await self.link.serve(self.service)).state, "uncertain")
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual((self.folder.puts, self.folder.reads), ([1], [1]))

    async def test_wrong_identity_length_cursor_and_replayed_fragment(self):
        await self.confirm()
        await self.link.serve(self.service)
        for fault in (
            "attachment",
            "number",
            "revision",
            "slot",
            "length",
            "prefix",
            "padding",
            "gap",
            "receipt",
        ):
            with self.subTest(fault=fault):
                row = await self.link.poll()
                read = await self.link.request(row, self.service)
                encoded = bytearray(self.service.reply(read).encode())
                if fault in ("attachment", "number", "revision", "slot", "receipt"):
                    encoded[
                        {
                            "attachment": 7,
                            "number": 5,
                            "revision": 2,
                            "slot": 1,
                            "receipt": 0,
                        }[fault]
                    ] ^= 1
                if fault == "length":
                    encoded[3:5] = (MAX_TEXT + 1).to_bytes(2, "little")
                if fault == "padding":
                    encoded.extend(b"x")
                with self.assertRaises(ConnectionError):
                    await self.link.page(row.turn, PUSH, encoded[:BLOCK])
                    if fault == "prefix":
                        await self.link.page(row.turn, PUSH, encoded[:BLOCK])
                    else:
                        await self.link.page(
                            row.turn, PUSH + BLOCK + (fault == "gap"), encoded[BLOCK:]
                        )
                self.assertEqual((await self.link.poll()).state, "uncertain")
                self.key(15)
                self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "verified")
        self.assertEqual(self.folder.puts, [1])

    async def test_full_read_that_differs_at_the_last_byte(self):
        await self.confirm(b"a" * MAX_TEXT)
        row = await self.link.serve(self.service)
        request = await self.link.request(row, self.service)
        conflict = Frame(
            b"D", self.binding, number=request.number, data=b"a" * (MAX_TEXT - 1) + b"b"
        )
        self.assertEqual(
            (await self.link.answer(row, conflict, self.service)).state, "different"
        )
        self.reconnect()
        self.assertFalse((await self.link.poll()).length)

    async def test_no_publication_on_incomplete_uplink(self):
        await self.confirm(b"x" * MAX_TEXT)
        row = await self.link.poll()
        name = self.binding.to_bytes(8, "little")
        for pos in range(0, MAX_TEXT + HEADER.size - PAGE, PAGE):
            page = await self.link.page(row.turn, pos, name)
            self.assertEqual((page.state, len(page.data)), ("sent", PAGE))
        self.reconnect()
        with self.assertRaises(ConnectionError):
            await self.link.page(row.turn, pos + PAGE, name)
        self.assertEqual((await self.link.serve(self.service)).state, "reading")
        self.assertEqual((await self.link.serve(self.service)).state, "queued")
        self.assertFalse(self.folder.puts)
