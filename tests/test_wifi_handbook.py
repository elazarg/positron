"""A single public object across the native station and the actual paired peer."""

import io
import json
import platform
import shutil
import struct
import tarfile
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import wifi_direct as direct
from bench import wifi_handbook as book
from bench import wifi_join as join
from bench import wifi_pair, wifi_programs, wifi_rates
from bench import wifi_service as service
from bench.operator import progress
from tests.git_history import require_revision
from tests.test_wifi_service import Station
from tools import live_x86, touch_observer, usb_programs

RESULTS = Path(__file__).parents[1] / "bench/results/x86-touch"


class Archive(unittest.TestCase):
    def test_reproducible_archive_contains_only_public_guides(self):
        image, meta = book.current()
        self.assertEqual(len(image), 1 << 20)
        self.assertEqual(meta["bytes"], direct.BOOK_BYTES)
        self.assertEqual(sha256(image).hexdigest(), meta["sha256"])
        with tarfile.open(fileobj=io.BytesIO(image)) as t:
            self.assertEqual(
                t.getnames(), ["SHORTCUTS.txt", *book.paths(meta["revision"])]
            )
            self.assertTrue(all(m.isfile() and m.mtime == 0 for m in t))
            self.assertEqual(sum(m.size for m in t), meta["content_bytes"])
            self.assertEqual(
                t.extractfile("SHORTCUTS.txt").readline().rstrip(), book.TIP
            )
            rebuilt = book.pack((m.name, t.extractfile(m).read()) for m in t)
        self.assertEqual(image, rebuilt)
        self.assertEqual(book.archive(meta["revision"]), (image, meta))
        with self.assertRaisesRegex(ValueError, "commit ID"):
            book.archive("HEAD")
        with self.assertRaisesRegex(ValueError, "fits"):
            book.pack([("too-large", bytes(book.SIZE))])

    def test_index_check_catches_each_overflow_and_ignores_unstaged_changes(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(book, "ROOT", Path(tmp)),
        ):
            book.git("init", "--quiet")
            names = json.loads((RESULTS.parents[1] / "handbook.json").read_bytes())
            (book.ROOT / book.CATALOG).parent.mkdir()
            (book.ROOT / book.CATALOG).write_text(json.dumps(names))
            for name in set().union(*names.values()):
                path = book.ROOT / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(b"public")
            book.git("add", ".")
            before = book.check_sizes(staged=True)
            self.assertEqual(set(before), {"handbook", "reference"})
            self.assertLess(max(before.values()), book.SIZE)
            for key, other in (("handbook", "reference"), ("reference", "handbook")):
                name = next(n for n in names[key] if n not in names[other])
                path = book.ROOT / name
                path.write_bytes(bytes(book.SIZE - 8000))
                self.assertEqual(book.check_sizes(staged=True), before)
                book.git("add", "--", name)
                path.write_bytes(b"public")
                oversize = book.check_sizes(staged=True)
                self.assertGreater(oversize[key], book.SIZE)
                self.assertEqual(oversize[other], before[other])
                book.git("add", "--", name)

    def test_owner_prepares_in_user_process_and_always_erases(self):
        args = SimpleNamespace(
            session=True, forget=False, echo=False, handbook=True, drop_first=True
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(direct, "NET", Path(tmp)),
            patch.object(
                wifi_pair, "run", AsyncMock(side_effect=["ticket", None])
            ) as run,
            patch.object(book, "current", return_value=(b"example", {})),
            patch.object(
                wifi_pair, "own", side_effect=ValueError("group failed")
            ) as own,
            patch("builtins.print"),
        ):
            with self.assertRaisesRegex(ValueError, "group failed"):
                wifi_pair.main(args)
            self.assertTrue(args.forget)
            self.assertEqual(run.await_count, 2)
            own.assert_called_once_with("ticket", handbook=b"example", drop_first=True)
            args.handbook = False
            with self.assertRaisesRegex(ValueError, "handbook"):
                wifi_pair.main(args)
            self.assertEqual(run.await_count, 2)

    def test_fixed_transfer_constraints(self):
        with self.assertRaisesRegex(ValueError, "1 MiB"):
            direct.Handbook(bytes(32), bytes(32), {}, b"")
        image = bytes(book.SIZE)
        transfer = direct.Handbook(bytes(32), bytes(32), {}, image)
        for have, window in ((65535, 0), (0, 64), (0, 65535)):
            head = b"POS1READ" + struct.pack("<HH", have, window) + bytes(28)
            self.assertFalse(transfer.reply(head + transfer.tag(head)))
        self.assertFalse(transfer.reply(b"POS1READ" + bytes(64)))
        self.assertEqual(transfer.counts["reads"], 0)
        head = b"POS1READ" + bytes(32)
        replies = transfer.reply(head + transfer.tag(head))
        self.assertEqual(
            [struct.unpack_from("<HH", d, 8) for d in replies],
            [(k, 0) for k in range(4)],
        )
        receipt = (
            b"POS1SAVE"
            + bytes(32)
            + sha256(image).digest()
            + struct.pack("<II", book.SIZE, 1)
        )
        self.assertFalse(transfer.reply(receipt + transfer.tag(receipt)))
        transfer.deadline = 0
        self.assertFalse(transfer.reply(head + transfer.tag(head)))

    def test_templates_and_new_mode_fit_without_replacing_the_usb(self):
        self.assertGreaterEqual(set(join.SERVICES), {"resident", "handbook", "library"})
        prior = {
            "receiver": touch_observer.PRELOAD_SOURCE,
            "generation": 13,
            "digest": touch_observer.GEN13_SHA,
        }
        with tempfile.TemporaryDirectory() as tmp:
            for mode in join.SERVICES:
                raw, meta = wifi_programs.loader(mode).build(Path(tmp), prior)
                self.assertEqual(
                    (meta["trial"], meta["header_sha256"]), join.program(mode)
                )
                self.assertLessEqual(len(raw) - live_x86.HEADER.size, live_x86.BANK)
                bound, _ = join.bind(raw, None, mode)
                release = (
                    bound[: live_x86.HEADER.size]
                    + bytes(live_x86.SIGNATURE)
                    + bound[live_x86.HEADER.size :]
                )
                compact = usb_programs.compact(release, prior["receiver"])
                self.assertIsNone(compact)
                if mode == "resident":
                    old, _ = wifi_programs.loader(mode, catalog=True).build(
                        Path(tmp), prior
                    )
                    with self.assertRaises(ValueError):
                        join.bind(old, None, mode)
                    inactive, _ = join.bind_catalog_guest(old, mode)
                    legacy = (
                        inactive[: live_x86.HEADER.size]
                        + bytes(live_x86.SIGNATURE)
                        + inactive[live_x86.HEADER.size :]
                    )
                    self.assertEqual(
                        len(usb_programs.compact(legacy, prior["receiver"])), 352
                    )

    def test_guest_start_and_shutdown(self):
        rows = json.loads((RESULTS / "wifi-handbook-guests.json").read_text())
        self.assertEqual([r["platform"] for r in rows], ["kvm", "tcg"])
        for row in rows:
            self.assertTrue(row["screen_checked"])
            self.assertEqual(row["mode"], "handbook")
            load = row["load"]
            build = load["build"]
            self.assertEqual(
                (build["trial"], build["template_header_sha256"]),
                join.recorded_program("handbook"),
            )
            self.assertEqual(build["receiver"], touch_observer.PRELOAD_SOURCE)
            self.assertEqual(load["staging"], "full")
            self.assertEqual(load["bytes"], load["upload_bytes"])
            self.assertEqual(load["loaded"]["stage"], 0)
            for cycle in (row, row["calibration"]):
                self.assertFalse(cycle["retries"] or cycle["alive"])
                self.assertTrue(
                    cycle["restored"]
                    and cycle["translation_off"]
                    and cycle["view_selection_and_mouse_preserved"]
                )

    def test_statuses_fit_one_card(self):
        for missed in (0, 1):
            for passed in (True, False):
                row = {
                    "stage": 11,
                    "passed": passed,
                    "book": {"missed": missed, "commits": 1},
                }
                status, now, evidence, nxt = join.outcome(row, "handbook")
                evt = {
                    "v": 1,
                    "seq": 1,
                    "source": "Wi-Fi",
                    "state": status,
                    "now": now,
                    "evidence": evidence,
                    "next": nxt,
                }
                self.assertLessEqual(len(progress.encode(evt, 0)), 128)


class Predator(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((RESULTS / "wifi-handbook-physical.json").read_text())
        self.books = [row for row in self.record["runs"] if row["mode"] == "handbook"]

    def test_recorded_public_object(self):
        expected = self.record["archive"]
        self.assertEqual(expected["content_bytes"], 890968)
        rev = expected["revision"]
        require_revision(self, rev)
        image, meta = book.archive(rev)
        self.assertEqual(meta, expected)
        self.assertEqual(
            sha256(image).hexdigest(), self.record["owner"]["handbooks"][0]["sha256"]
        )

    def test_one_receipt_per_publication(self):
        result = wifi_rates.rates(self.record)["handbook"]
        deliveries = result["deliveries"]
        self.assertEqual(result["bytes"], 5 * book.SIZE)
        self.assertEqual([r["commits"] for r in deliveries], [1] * 5)
        self.assertEqual([r["receipt_sends"] for r in deliveries], [2, 1, 1, 1, 1])
        self.assertEqual([r["extra_reads"] for r in deliveries], [0, 0, 1, 0, 0])
        self.assertEqual(result["median_Mbps"], 5.705)
        self.assertEqual(deliveries[0]["bluetooth_recovery_ms"], 270.032)
        self.assertEqual(
            [r["receipt_ms"] for r in result["startup"]],
            [51434.593, 51031.327, 51648.615],
        )
        for row in self.books:
            self.assertEqual(row["staging"], ["usb", "usb", "full", "usb"])
            self.assertEqual(row["upload_bytes"], [312, 312, 29496, 312])
            r = row["load"]["join"]
            self.assertGreater(r["dashboard_windows"], 0)
            self.assertEqual(r["live_edit"]["effect"], "applied")
        for row in self.record["runs"]:
            for c in (row, row["calibration"]):
                self.assertFalse(c["retries"])
                self.assertTrue(c["view_selection_and_mouse_preserved"])
        cleanup = self.record["cleanup"]
        self.assertEqual(
            cleanup["carrier_changes_before"], cleanup["carrier_changes_after"]
        )
        self.assertEqual(self.record["summary_card"]["effect"], "applied")

    def test_unattended_cues(self):
        result = wifi_rates.rates(self.record)["handbook"]["resident"]
        self.assertEqual(result["objects"], 1280)
        first, second = result["input"]
        self.assertEqual([r["pad_reports"] for r in (first, second)], [1850, 2027])
        self.assertNotIn("pad_taps", first)
        self.assertEqual(
            (second["flips"], second["pad_taps"], second["pad_clicks"]), (0, 0, 0)
        )
        windows = [
            row["load"]["join"]["input_checks"][0]
            for row in self.record["runs"]
            if row["mode"] == "resident"
        ]
        for window in windows:
            self.assertEqual(window["batches"], 10)
            self.assertEqual(window["start"]["effect"], "applied")
            self.assertEqual(window["end"]["effect"], "applied")
        self.assertEqual(
            windows[-1]["end"]["wifi_card"]["evidence"], "0 FLIPS. 0 TAPS. 0 CLICKS"
        )

    def test_inconsistent_records_do_not_produce_a_rate(self):
        r = self.books[0]["load"]["join"]
        first, last = r["attempts"]
        owner = self.record["owner"]
        peer = owner["handbooks"][0]
        for part, field, value in (
            (first, "recovery", False),
            (first["book"], "receipt_us", 749999),
            (first, "receipt_sha256", "0" * 64),
            (last, "tx", first["tx"] + 2),
            (r["book"], "commits", 2),
            (r["live_edit"]["wifi_card"], "evidence", "Different text"),
            (self.books[-1]["progress_ms"][2], "ms", 0),
            (peer, "reads", 257),
            (peer, "blocks_sent", 1025),
            (peer, "distinct_blocks", 1023),
            (peer, "accepted", 0),
            (peer, "dropped", 0),
            (peer, "receipt_sha256", owner["handbooks"][1]["receipt_sha256"]),
            (owner, "handbooks", owner["handbooks"][1:]),
            (owner["messages"], "verified", 1284),
            (self.record["initial"], "trial", 1),
            (self.record["erasure"], "status", 1),
            (self.record["final_cache"], "whole_verified", False),
            (self.record["cleanup"], "interface_removed", False),
        ):
            with (
                self.subTest(field=field),
                patch.dict(part, {field: value}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.record)


@unittest.skipUnless(
    platform.machine() == "x86_64" and shutil.which("cc"), "needs x86-64 cc"
)
class Exchange(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.image, cls.meta = book.current()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.enterContext(patch.object(direct, "ours", return_value=True))
        self.enterContext(patch.object(direct, "station_authorized", return_value=True))
        self.enterContext(
            patch.object(
                service.render, "status", side_effect=[{"windows": 0}, {"windows": 3}]
            )
        )
        self.enterContext(patch("builtins.print"))

    def station(self, *, drop_first=False):
        op = Station(self.tmp, handbook=self.image, drop_first=drop_first)
        self.enterContext(patch.object(service.asyncio, "sleep", op.wait))
        return op

    async def transfer(self, op):
        row = {}
        await book.exercise(op, (73, "test"), (self.image, self.meta), False, row)
        self.assertTrue(op.lib.peer_restored())
        self.assertTrue(book.passed(row))
        self.assertEqual(row["service"]["tx"], row["service"]["done"])
        self.assertEqual(row["transfer"]["checked"], book.SIZE)
        self.assertEqual(
            row["attempts"][-1]["receipt_sha256"],
            op.record["handbooks"][0]["receipt_sha256"],
        )
        self.assertEqual(row["book"]["commits"], 1)
        self.assertEqual(row["probes"], list(book.PROBES))
        with self.assertRaises(ValueError):
            await op.request(offset=53)
        with self.assertRaises(ValueError):
            await op.request(offset=64)
        return row

    async def test_direct(self):
        op = self.station()
        row = await self.transfer(op)
        self.assertEqual(len(op.commands), 1)
        self.assertFalse(row["attempts"][0]["recovery"])
        self.assertEqual(row["book"]["missed"], 0)
        self.assertEqual(row["service"]["tx"], 262)

    async def test_drop_after_commit_recover_before_replaying(self):
        op = self.station(drop_first=True)
        original = op.request
        trace = []

        async def request(action=0, offset=0, data=b""):
            reply = await original(action, offset, data)
            trace.append((action, offset))
            return reply

        op.request = request
        row = await self.transfer(op)
        first, last = row["attempts"]
        self.assertTrue(first["recovery"])
        self.assertFalse(last["recovery"])
        self.assertEqual(first["receipt_sha256"], last["receipt_sha256"])
        self.assertEqual(last["tx"], first["tx"] + 1)
        self.assertEqual(
            [p for p in trace if p[1] in (32768, 53)], [(12, 32768), (0, 53)] * 2
        )
        self.assertEqual(len(op.commands), 2)
        self.assertEqual(*op.commands)
        peer = op.record["handbooks"][0]
        self.assertFalse(op.echo.drop_first)
        self.assertEqual(
            (peer["reads"], peer["dropped"], peer["accepted"]), (256, 1, 1)
        )
        self.assertEqual(peer["blocks_sent"], 1024)
        for part, field, value in (
            (first, "receipt_sha256", "0" * 64),
            (last, "tx", 262),
            (row["book"], "commits", 2),
            (row["service"], "reads", 300),
            (row, "probes", []),
            (row["workspace"], "verified", 0),
            (row["transfer"], "checked", book.SIZE - 1),
        ):
            with self.subTest(field=field), patch.dict(part, {field: value}):
                self.assertFalse(book.passed(row))

    async def test_repeated_request_only_reads_cached_result(self):
        op = self.station()
        command = b"A" * 32 + sha256(self.image).digest()
        for page in (53, 64, 8255):
            with self.assertRaises(ValueError):
                await op.request(offset=page)
        await op.request(12, 32768, command)
        self.assertFalse(op.lib.peer_restored())
        receipt = (await op.request(offset=53)).data
        await op.request(12, 32768, command)
        self.assertEqual((await op.request(offset=53)).data, receipt)
        for conflict in (b"X" + command[1:], command[:-1] + b"!", command[:-2]):
            with self.assertRaises(ValueError):
                await op.request(12, 32768, conflict)
        for page in (63, 8256, 65535):
            with self.assertRaises(ValueError):
                await op.request(offset=page)
        self.assertEqual((await service.status(op))["commands"], 1)
        self.assertEqual((await book.counters(op))["commits"], 1)
        returned = b"".join(
            [(await op.request(offset=64 + i)).data for i in range(book.SIZE // 128)]
        )
        self.assertEqual(returned, self.image)
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())
        with self.assertRaises(ValueError):
            await op.request(offset=53)

    async def test_owner_accepts_once_if_its_acknowledgement_is_lost(self):
        op = self.station()
        send = op.sendto
        replies = []

        def lose_ack(packet, peer):
            if packet.startswith(b"POS1SEEN"):
                replies.append(packet)
                if len(replies) == 1:
                    return len(packet)
            return send(packet, peer)

        op.sendto = lose_ack
        row = await self.transfer(op)
        self.assertEqual(len(replies), 2)
        self.assertEqual(*replies)
        self.assertEqual(row["book"]["missed"], 1)
        (peer,) = op.record["handbooks"]
        self.assertEqual(
            (peer["accepted"], peer["dropped"], peer["reads"]), (1, 0, 256)
        )

    async def test_two_missing_acknowledgements_stop_after_one_retry(self):
        op = self.station(drop_first=True)
        send = op.sendto

        def lose_ack(packet, peer):
            return len(packet) if packet.startswith(b"POS1SEEN") else send(packet, peer)

        op.sendto = lose_ack
        row = {}
        await book.exercise(op, (73, "test"), (self.image, self.meta), False, row)
        self.assertFalse(book.passed(row))
        self.assertEqual((row["book"]["commits"], row["book"]["missed"]), (1, 2))
        self.assertEqual(len(op.commands), 2)
        self.assertEqual(len({a["receipt_sha256"] for a in row["attempts"]}), 1)
        self.assertEqual(row["transfer"]["confirmed"], 0)
        self.assertTrue(op.lib.peer_restored())

    async def test_missing_one_block_only_requests_missing_data(self):
        op = self.station()
        send = op.sendto
        missed = []

        def lose(packet, peer):
            if packet[:8] == b"POS1PAGE" and not missed:
                missed.append(packet)
                return len(packet)
            return send(packet, peer)

        op.sendto = lose
        row = await self.transfer(op)
        self.assertEqual(row["service"]["timeouts"], 1)
        self.assertEqual(row["service"]["reads"], 257)
        self.assertEqual(op.record["handbooks"][0]["distinct_blocks"], 1024)
        self.assertEqual(op.record["handbooks"][0]["blocks_sent"], 1025)

    async def test_wrong_whole_digest_is_never_published(self):
        op = self.station()
        send = op.sendto

        def change_source(packet, peer):
            if packet[:8] == b"POS1PONG":
                transfer = op.echo.transfer
                transfer.source = b"!" + transfer.source[1:]
            return send(packet, peer)

        op.sendto = change_source
        row = {}
        await book.exercise(op, (73, "test"), (self.image, self.meta), False, row)
        self.assertEqual(row["service"]["error"], 28)
        self.assertEqual(row["book"]["blocks"], 1024)
        self.assertEqual(row["book"]["commits"], 0)
        self.assertFalse(book.passed(row))
        self.assertTrue(op.lib.peer_restored())
        with self.assertRaises(ValueError):
            await op.request(offset=64)

    async def test_cancel_hides_partial_data_and_requires_stop(self):
        op = self.station(drop_first=True)
        send = op.sendto

        def drop_tail(packet, peer):
            if packet[:8] == b"POS1PAGE" and packet[10]:
                return len(packet)
            return send(packet, peer)

        op.sendto = drop_tail
        command = b"A" * 32 + sha256(self.image).digest()
        await op.request(12, 32768, command)
        self.assertEqual((await book.counters(op))["blocks"], 16)
        self.assertTrue(op.echo.drop_first)
        for page in (53, 64):
            with self.assertRaises(ValueError):
                await op.request(offset=page)
        with self.assertRaises(ValueError):
            await op.request(12, 32768, command)
        self.assertFalse(op.lib.peer_restored())
        op.lib.peer_cancel(0)
        self.assertFalse((await service.status(op))["cleared"])
        self.assertFalse(op.lib.peer_restored())
        self.assertEqual((await book.counters(op))["commits"], 0)
