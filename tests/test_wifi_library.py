"""Exercise independent deliveries with the native station and real Python owner."""

import asyncio
import io
import json
import os
import platform
import shutil
import struct
import tarfile
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import wifi_direct as direct
from bench import wifi_handbook as book
from bench import wifi_join as join
from bench import wifi_library as library
from bench import wifi_library_rates as rates
from bench import wifi_load, wifi_pair
from bench import wifi_receipts as journal
from bench import wifi_service as service
from bench.operator import progress
from tests.test_wifi_service import RESULTS, Station
from tools import touch_observer


class Catalog(unittest.TestCase):
    def test_command_timing_excludes_prompt_and_idle_from_a_warm_request(self):
        # Controller clock in ms. The first request includes start-up,
        # the second follows a long time at the interactive prompt.
        station = {
            "elapsed_us": 25_000_000,
            "interactive": True,
            "deliveries": [
                {
                    "batch_us": 1_000_000,
                    "attempts": [{"request_ms": 1800}],
                    "ready_ms": 3000,
                },
                {
                    "batch_us": 1_200_000,
                    "attempts": [{"request_ms": 1900}],
                    "ready_ms": 3100,
                },
            ],
        }
        events = [
            ("event", 200),
            ("station", 40000),
            ("ready", 40050),
            ("request", 41000),
            ("handbook", 42800),
            ("delivered", 44000),
            ("ready", 44010),
            ("status", 53000),
            ("request", 61000),
            ("handbook", 62900),
            ("delivered", 64100),
            ("event", 80000),
        ]
        row = {
            "elapsed_ms": 81000,
            "card": {"state": "PASSED"},
            "load": {"join": station},
            "progress_ms": [{"event": label, "ms": ms} for label, ms in events],
        }
        self.assertEqual(
            rates.command_clock(row),
            {
                "station_ms": 40000,
                "first_receipt_ms": 42800,
                "request_span_ms": 23100,
                "span_Mbps": 0.726,
                "elapsed_ms": 81000,
            },
        )
        quiet = {**row, "progress_ms": row["progress_ms"][1:-1]}
        del quiet["card"]
        self.assertEqual(rates.command_clock(quiet), rates.command_clock(row))
        for index, key, wrong in (
            (8, "ms", 4000),
            (8, "event", "station"),
            (10, "event", "handbook"),
        ):
            with (
                patch.dict(row["progress_ms"][index], {key: wrong}),
                self.assertRaises(ValueError),
            ):
                rates.command_clock(row)
        with (
            patch.dict(station["deliveries"][1], {"batch_us": 2_000_000}),
            self.assertRaises(ValueError),
        ):
            rates.command_clock(row)

    def test_public_pair_rebuilt_from_one_revision(self):
        catalog = library.catalog()
        (first, meta), (second, reference) = catalog
        self.assertEqual(book.current(), (first, meta))
        self.assertEqual(catalog, library.catalog(meta["revision"]))
        self.assertEqual(meta["revision"], reference["revision"])
        self.assertNotEqual(meta["sha256"], reference["sha256"])
        self.assertEqual(len(second), direct.BOOK_BYTES)
        self.assertEqual(sha256(second).hexdigest(), reference["sha256"])
        with tarfile.open(fileobj=io.BytesIO(second)) as archive:
            self.assertEqual(
                archive.getnames(),
                ["SHORTCUTS.txt", *book.paths(meta["revision"], reference=True)],
            )
            self.assertTrue(all(m.isfile() and not m.mtime for m in archive))
            self.assertEqual(
                archive.extractfile("SHORTCUTS.txt").readline().strip(), book.PAD
            )
            self.assertEqual(sum(m.size for m in archive), reference["content_bytes"])

    def test_owner_passes_only_two_fixed_volumes_and_erases_after_failure(self):
        args = SimpleNamespace(
            session=True,
            echo=False,
            forget=False,
            handbook=False,
            library=True,
            drop_first=True,
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(direct, "NET", Path(tmp)),
            patch.object(
                wifi_pair, "run", AsyncMock(side_effect=["ticket", None])
            ) as run,
            patch.object(
                library, "catalog", return_value=((b"first", {}), (b"second", {}))
            ),
            patch.object(wifi_pair, "own", side_effect=ValueError("failed")) as own,
            patch("builtins.print"),
        ):
            with self.assertRaisesRegex(ValueError, "failed"):
                wifi_pair.main(args)
            own.assert_called_once_with(
                "ticket", library=(b"first", b"second"), drop_first=True
            )
            self.assertTrue(args.forget)
            self.assertEqual(run.await_count, 2)
        for blobs in ((), (bytes(book.SIZE),), (bytes(book.SIZE), b"")):
            with self.assertRaisesRegex(ValueError, "1 MiB"):
                wifi_pair.own("", library=blobs)

    def test_guest_evidence(self):
        guests = json.loads((RESULTS / "wifi-library-guests.json").read_text())
        self.assertEqual([g["platform"] for g in guests], ["kvm", "tcg"] * 3)
        for version, row in zip((74, 74, 75, 75, 76, 76), guests, strict=True):
            self.assertTrue(row["screen_checked"])
            self.assertEqual(row["mode"], "library")
            load = row["load"]
            build = load["build"]
            self.assertEqual(
                (build["trial"], build["template_header_sha256"]),
                (version, rates.EARLIER[version])
                if version in rates.EARLIER
                else join.recorded_program("library"),
            )
            self.assertEqual(build["receiver"], touch_observer.PRELOAD_SOURCE)
            self.assertEqual(load["staging"], "full")
            self.assertEqual(load["bytes"], load["upload_bytes"])
            self.assertEqual(load["loaded"]["stage"], 0)
            for cycle in (row, row["calibration"]):
                self.assertFalse(cycle["retries"] or cycle["alive"])
                self.assertTrue(cycle["translation_off"] and cycle["restored"])
                self.assertTrue(cycle["view_selection_and_mouse_preserved"])


class Prompt(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.name == "posix", "requires a selectable input pipe")
    async def test_open_pipe_keeps_a_second_command_and_yields_on_a_fragment(self):
        read, write = os.pipe()
        with (
            os.fdopen(read) as reader,
            os.fdopen(write, "wb", buffering=0) as writer,
            patch.object(service.sys, "stdin", reader),
            patch.object(
                service, "status", return_value={"phase": service.IDLE}
            ) as status,
            patch.object(service, "emit"),
        ):
            writer.write(b"handbook\nreference\nhand")
            for expected in library.VOLUMES:
                self.assertEqual(
                    await service.command(None, False, volumes=library.VOLUMES),
                    expected,
                )
            status.assert_not_awaited()

            def finish_command(_):
                writer.write(b"book\n")
                return {"phase": service.IDLE}

            status.side_effect = finish_command
            async with asyncio.timeout(3):
                self.assertEqual(
                    await service.command(None, False, volumes=library.VOLUMES),
                    "handbook",
                )
            status.assert_awaited_once()

    @unittest.skipUnless(os.name == "posix", "requires a selectable input pipe")
    async def test_input_wakes_prompt_without_a_status_round_trip(self):
        read, write = os.pipe()
        with (
            os.fdopen(read) as reader,
            os.fdopen(write, "wb", buffering=0) as writer,
            patch.object(service.sys, "stdin", reader),
            patch.object(
                service, "status", return_value={"phase": service.CLOSED}
            ) as status,
            patch.object(service, "emit"),
        ):
            asyncio.get_running_loop().call_later(0.025, writer.write, b"reference\n")
            chosen = await service.command(None, False, volumes=library.VOLUMES)
            self.assertEqual(chosen, "reference")
            status.assert_not_awaited()

    async def test_idle_poll_notices_a_stopped_station(self):
        with (
            patch.object(service, "console_ready", return_value=False) as ready,
            patch.object(service, "status", return_value={"phase": service.CLOSED}),
            patch.object(service, "emit") as emit,
        ):
            self.assertEqual(
                await service.command(None, False, volumes=library.VOLUMES), 0
            )
        ready.assert_called_once_with(1)
        emit.assert_called_with({"stopped": {"phase": service.CLOSED}})


@unittest.skipUnless(
    platform.machine() == "x86_64" and shutil.which("cc"), "needs x86-64 cc"
)
class Exchange(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = library.catalog()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.enterContext(patch.object(direct, "ours", return_value=True))
        self.enterContext(patch.object(direct, "station_authorized", return_value=True))
        self.enterContext(
            patch.object(
                service.render, "status", side_effect=[{"windows": 0}, {"windows": 3}]
            )
        )
        self.enterContext(patch("builtins.print"))

    def station(self, drop=False):
        op = Station(
            self.tmp, library=tuple(i for i, m in self.payload), drop_first=drop
        )
        self.enterContext(patch.object(service.asyncio, "sleep", op.wait))
        return op

    async def run_service(self, op, *, commands=None, cards=False, compare=False):
        row = {}
        if commands is not None:
            self.enterContext(patch.object(service, "command", side_effect=commands))
        if cards:
            self.enterContext(
                patch.object(service.render, "keyboard", return_value="dashboard")
            )
            self.enterContext(
                patch.object(
                    progress,
                    "deliver",
                    side_effect=lambda op, data, **kw: {
                        "wifi_card": kw["wifi"],
                        "effect": "applied",
                        "ack_ms": 0,
                    },
                )
            )
        await library.exercise(
            op,
            (join.LIBRARY_VERSION, "test"),
            self.payload,
            commands is not None,
            cards,
            row,
            compare_edits=compare,
        )
        self.assertTrue(op.lib.peer_restored())
        for page in (53, 64):
            with self.assertRaises(ValueError):
                await op.request(offset=page)
        return row

    def action(self, serial, volume=0):
        return (
            struct.pack("<IB", serial, volume)
            + bytes(27)
            + sha256(self.payload[volume % 2][0]).digest()
        )

    async def test_comparison_times_the_reads_after_the_final_receipt(self):
        row = await self.run_service(
            self.station(drop=True),
            commands=["handbook", "reference"] * 2 + [0],
            cards=True,
            compare=True,
        )
        self.assertTrue(library.passed(row))
        self.assertEqual(len(row["deliveries"][0]["attempts"]), 2)
        modes = []
        for guide in row["deliveries"]:
            timing = guide["after_receipt"]
            modes.append(timing["mode"])
            # This native fixture mocks the dashboard. The seven sample
            # and report reads use the actual station.
            self.assertEqual(
                [p for _, p, _ in timing["calls"]],
                [*(64 + p for p in book.PROBES), 39, 40],
            )
        self.assertEqual(modes, ["full", "compact", "compact", "full"])

    @unittest.skipUnless(os.name == "posix", "private job journal")
    async def test_receipt_recovery_keeps_the_original_publication_number(self):
        path = self.tmp / "job.jsonl"
        args = SimpleNamespace(journal=path, session=None, accel="tcg", mode="library")
        op = self.station(drop=True)
        with journal.recording(args):
            result = await self.run_service(op)
        self.assertTrue(library.passed(result))
        report = journal.inspect(path)
        self.assertEqual(report["driver"], "returned")
        self.assertFalse(report["dispatch_or_result_unknown"])
        attempts = [
            (r["serial"], r["attempt"], r["seen"])
            for r in report["records"]
            if r["kind"] == "receipt" and r["name"] == "publication"
        ]
        self.assertEqual(attempts, [(1, 1, 0), (1, 2, 1), (2, 1, 1), (3, 1, 1)])
        for stage in ("readback", "delivered"):
            self.assertEqual(
                [r["serial"] for r in report["records"] if r.get("name") == stage],
                [1, 2, 3],
            )
        self.assertEqual(len(op.commands), 4)

    async def test_three_deliveries_one_link_and_one_receipt_replay(self):
        op = self.station(drop=True)
        row = await self.run_service(op, cards=True)
        self.assertTrue(library.passed(row))
        self.assertEqual(op.record["libraries"], [{"started": 3, "verified": 3}])
        self.assertEqual(row["service"]["tx"], 4 + 3 + 3 * 256 + 4)
        self.assertEqual(op.commands[0], op.commands[1])
        self.assertEqual(len(op.commands), 4)
        self.assertEqual([d["volume"] for d in row["deliveries"]], [0, 1, 0])
        self.assertEqual([d["serial"] for d in row["deliveries"]], [1, 2, 3])
        self.assertEqual(row["after_idle"]["completed"], 2)
        self.assertEqual(len({p["receipt_sha256"] for p in op.record["handbooks"]}), 3)
        for item, peer in zip(row["deliveries"], op.record["handbooks"], strict=True):
            self.assertEqual(peer["volume"], item["volume"])
            self.assertEqual(peer["serial"], item["serial"])
            self.assertEqual(peer["sha256"], item["archive"]["sha256"])
            self.assertEqual(
                item["live_edit"]["wifi_card"]["evidence"], item["tip"].upper()
            )
            self.assertEqual(
                peer["receipt_sha256"], item["attempts"][0]["receipt_sha256"]
            )
            self.assertEqual(peer["reads"], 256)
            self.assertEqual(peer["distinct_blocks"], 1024)
        self.assertFalse(wifi_load.dashboard_changes([0] * 6, [0, 4, 0, 0, 0, 0], row))
        self.assertEqual(
            wifi_load.dashboard_changes([0] * 6, [0, 5, 0, 0, 0, 0], row), ["edits"]
        )
        for key, field in (
            ("service", "reads"),
            ("after_idle", "tx"),
            ("book", "missed"),
            ("transfer", "checked"),
        ):
            bad = deepcopy(row)
            bad[key][field] += 1
            self.assertFalse(library.passed(bad))
        for field in ("volume", "serial", "batch_us", "end_ms", "ready_ms"):
            bad = deepcopy(row)
            bad["deliveries"][1][field] = 0
            self.assertFalse(library.passed(bad))

    async def test_choose_reference_twice_then_handbook(self):
        op = self.station()
        row = await self.run_service(
            op, commands=("reference", "reference", "handbook", 0)
        )
        self.assertTrue(library.passed(row))
        self.assertEqual([x["volume"] for x in row["deliveries"]], [1, 1, 0])
        self.assertEqual(
            [x["tip"] for x in row["deliveries"]],
            [book.PAD.decode()] * 2 + [book.TIP.decode()],
        )
        self.assertNotIn("after_idle", row)

    async def test_rates_match_each_operation_to_the_owner(self):
        op = self.station(drop=True)
        row = await self.run_service(op, cards=True)
        (flow,) = op.record["libraries"]
        peers = op.record["handbooks"]
        catalog = [meta for _, meta in self.payload]
        results = rates.match(row, flow, peers, catalog, True)
        self.assertEqual([m["receipt_sends"] for m in results], [2, 1, 1])
        self.assertEqual([m["name"] for m in results], list(library.REHEARSAL))
        for data, key, value in (
            (flow, "verified", 2),
            (peers[0], "dropped", 0),
            (peers[1], "volume", 0),
            (peers[2], "serial", 1),
            (peers[2], "receipt_sha256", peers[0]["receipt_sha256"]),
            (peers[1], "accepted", 0),
            (peers[2], "distinct_blocks", 1023),
            (row["deliveries"][0]["live_edit"]["wifi_card"], "now", "WRONG"),
        ):
            with (
                self.subTest(key=key),
                patch.dict(data, {key: value}),
                self.assertRaises(ValueError),
            ):
                rates.match(row, flow, peers, catalog, True)

    async def test_idle_report_is_stable_when_a_late_block_arrives(self):
        op = self.station()
        real = op.sendto
        copies = []

        def remember(packet, peer):
            if packet.startswith(b"POS1PAGE") and not copies:
                copies.append(packet)
            return real(packet, peer)

        op.sendto = remember
        await op.request(12, 32768, self.action(1))
        report = await join.application_report(op, "library")
        op.lib.peer_reply(copies[0], len(copies[0]))
        self.assertEqual(report, await join.application_report(op, "library"))
        await op.request(12, 32768, self.action(2, 1))
        self.assertEqual((await service.status(op))["completed"], 2)
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())

    async def test_two_digit_delivery_cards_fit_and_limit_closes_session(self):
        op = self.station()
        choices = ("reference", "handbook") * (direct.BOOK_LIMIT // 2)
        row = await self.run_service(op, commands=choices, cards=True)
        self.assertTrue(library.passed(row))
        last = row["deliveries"][-1]["live_edit"]
        self.assertEqual(last["wifi_card"]["now"], "HANDBOOK 64 READY")
        self.assertLessEqual(last["bytes"], 128)
        self.assertEqual(
            join.outcome(row | {"passed": True}, "library")[2],
            "64 MiB on 1 link. Offline",
        )

    async def test_interactive_commands_are_independent_of_test_batches(self):
        op = self.station()
        with (
            patch.object(service, "console_ready", return_value=True),
            patch.object(
                service.sys,
                "stdin",
                io.StringIO("input\nsend 1\nstatus\nreference\nhandbook\nstop\n"),
            ),
        ):
            row = {}
            await library.exercise(
                op, (join.LIBRARY_VERSION, "test"), self.payload, True, False, row
            )
        self.assertTrue(library.passed(row))
        self.assertEqual([x["volume"] for x in row["deliveries"]], [1, 0])
        self.assertEqual(len(op.commands), 2)
        self.assertTrue(op.lib.peer_restored())

    async def test_replacement_revokes_readback_until_verified(self):
        op = self.station()
        first, second = self.action(1), self.action(2, 1)
        for invalid in (self.action(0), second, self.action(1, 2), self.action(65537)):
            with self.assertRaises(ValueError):
                await op.request(12, 32768, invalid)
        await op.request(12, 32768, first)
        before = await service.status(op)
        await op.request(12, 32768, first)
        self.assertEqual(before, await service.status(op))
        for invalid in (
            first[:-1] + bytes([first[-1] ^ 1]),
            self.action(1, 1),
            self.action(3),
        ):
            with self.assertRaises(ValueError):
                await op.request(12, 32768, invalid)
        self.assertEqual((await op.request(offset=68)).data[: len(book.TIP)], book.TIP)
        real = op.sendto

        def stall(packet, peer):
            if packet[:8] == b"POS1PAGE" and packet[10]:
                return len(packet)
            return real(packet, peer)

        op.sendto = stall
        await op.request(12, 32768, second)
        self.assertEqual((await book.counters(op))["blocks"], 16)
        self.assertEqual((await service.status(op))["completed"], 1)
        for page in (53, 64, 68, 8255):
            with self.assertRaises(ValueError):
                await op.request(offset=page)
        with self.assertRaises(ValueError):
            await op.request(12, 32768, first)
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())

    async def test_old_operation_cannot_replace_the_newer_publication(self):
        op = self.station()
        first = self.action(1)
        await op.request(12, 32768, first)
        await op.request(12, 32768, self.action(2, 1))
        with self.assertRaises(ValueError):
            await op.request(12, 32768, first)
        receipt = (await op.request(offset=53)).data
        self.assertEqual(struct.unpack_from("<II", receipt, 72), (book.SIZE, 2))
        self.assertEqual(receipt[8:72], self.action(2, 1))
        content = bytearray()
        for i in range(64, 8256):
            content.extend((await op.request(offset=i)).data)
        self.assertEqual(content, self.payload[1][0])
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())

    async def test_missing_final_receipt_blocks_the_next_request(self):
        op = self.station()
        real = op.sendto

        def lose_ack(packet, peer):
            return len(packet) if packet.startswith(b"POS1SEEN") else real(packet, peer)

        op.sendto = lose_ack
        command = self.action(1)
        receipts = []
        for attempt in (1, 2, 3):
            await op.request(12, 32768, command)
            await op.wait(0.76)
            state = await service.status(op)
            self.assertEqual(state["commands"], attempt)
            self.assertEqual(state["completed"], 1)
            self.assertEqual((await book.counters(op))["seen"], 0)
            receipts.append((await op.request(offset=53)).data)
            with self.assertRaises(ValueError):
                await op.request(12, 32768, self.action(2, 1))
        await op.request(12, 32768, command)
        self.assertEqual(await service.status(op), state)
        self.assertEqual(len(set(receipts)), 1)
        self.assertEqual(op.record["handbooks"][0]["accepted"], 1)
        self.assertEqual(op.record["handbooks"][0]["reads"], 256)
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())

    async def test_recover_a_lost_reply_exhausted_read_and_two_lost_receipts(self):
        op = self.station()
        send, receive = op.sendto, op.recvfrom
        replies, receipts = [], []

        def lose_first_reply(packet, peer):
            if packet.startswith(b"POS1PONG"):
                replies.append(packet)
                if len(replies) == 1:
                    return len(packet)
            return send(packet, peer)

        def lose_two_receipts(size):
            packet, peer = receive(size)
            if packet.startswith(b"POS1SAVE"):
                receipts.append(packet)
                if len(receipts) <= 2:
                    raise BlockingIOError
            return packet, peer

        op.sendto, op.recvfrom = lose_first_reply, lose_two_receipts
        op.lib.peer_exhaust_read()
        row = await self.run_service(op, commands=("handbook", "reference", 0))
        self.assertTrue(library.passed(row))
        self.assertEqual(len(replies), 3)
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(receipts[:3], [receipts[0]] * 3)
        self.assertEqual(len(receipts), 4)
        self.assertEqual(row["traffic"]["repeated"], 1)
        self.assertEqual(row["traffic"]["unconfirmed"], 1)
        self.assertEqual(row["service"]["reads"], 513)
        self.assertEqual(row["service"]["completed"], 2)
        self.assertEqual(op.record["libraries"][0]["verified"], 2)
        self.assertEqual(op.record["libraries"][0]["replies_repeated"], 1)
        self.assertEqual(op.record["handbooks"][0]["reads"], 256)
        self.assertEqual(row["deliveries"][0]["book"]["commits"], 1)

    async def test_delayed_original_reply_during_the_download(self):
        op = self.station()
        send = op.sendto
        held = []

        def delay_reply(packet, peer):
            if packet.startswith(b"POS1PONG"):
                if not held:
                    held.append(packet)
                    return len(packet)
                send(packet, peer)
                return send(held[0], peer)
            return send(packet, peer)

        op.sendto = delay_reply
        row = await self.run_service(op, commands=("reference", 0))
        self.assertTrue(library.passed(row))
        self.assertEqual(row["service"]["duplicates"], 1)
        self.assertEqual(row["service"]["rejected"], 0)
        self.assertEqual(row["traffic"]["unconfirmed"], 0)
        self.assertEqual(row["traffic"]["repeated"], 1)

    async def test_owner_repeats_only_a_current_unread_opening(self):
        op = self.station()
        with patch.object(op, "sendto", side_effect=lambda data, _: len(data)) as sent:
            await op.request(12, 32768, self.action(1))
            original = op.echo.opening[0]
            _, peer = op.recvfrom(1101)
            self.assertEqual(original[:8], b"POS1OPEN")
            counter = op.echo.transfer.counts
            deadline = op.echo.transfer.deadline

            def offer(packet):
                with patch.object(op, "recvfrom", return_value=(packet, peer)):
                    op.echo.answer("8")

            offer(original[:-1] + bytes([original[-1] ^ 1]))
            with patch.object(direct, "station_authorized", return_value=False):
                offer(original)
            with patch.object(op.echo.transfer, "deadline", 0):
                offer(original)
            self.assertEqual(sent.call_count, 1)
            for _ in range(3):
                offer(original)
            self.assertEqual(sent.call_count, 3)
            self.assertEqual(sent.call_args_list, [sent.call_args] * 3)
            self.assertEqual(op.echo.transfer.deadline, deadline)
            self.assertIs(op.echo.transfer.counts, counter)
            self.assertEqual(len(op.record["handbooks"]), 1)
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())

    async def test_opening_reply_lost_after_a_verified_guide(self):
        op = self.station()
        send = op.sendto

        def lose_reply(packet, peer):
            if packet.startswith(b"POS1PONG") and len(op.commands) == 2:
                return len(packet)
            return send(packet, peer)

        op.sendto = lose_reply
        row = await self.run_service(op, commands=("handbook", "reference", "handbook"))
        self.assertFalse(library.passed(row))
        self.assertEqual(row["service"]["error"], 24)
        self.assertEqual(row["service"]["completed"], 1)
        self.assertEqual(row["service"]["final_phase"], service.CHALLENGE)
        self.assertEqual(row["deliveries"][-1]["attempts"], [])
        self.assertEqual(op.record["handbooks"][-1]["reads"], 0)
        self.assertEqual(op.record["messages"]["sent"], 4)
        self.assertEqual(join.outcome(row, "library")[1], "Reply timeout")

    async def test_local_copy_without_a_peer_receipt_does_not_count_as_delivered(self):
        op = self.station()
        receive = op.recvfrom

        def lose_receipts(size):
            packet, peer = receive(size)
            if packet.startswith(b"POS1SAVE") and len(op.commands) >= 2:
                raise BlockingIOError
            return packet, peer

        op.recvfrom = lose_receipts
        row = await self.run_service(op, commands=("handbook", "reference", "handbook"))
        self.assertFalse(library.passed(row))
        self.assertEqual(row["service"]["completed"], 2)
        self.assertEqual(op.record["libraries"], [{"started": 2, "verified": 1}])
        self.assertEqual(row["book"]["missed"], 3)
        self.assertEqual(row["book"]["commits"], 1)
        self.assertEqual(op.commands[1], op.commands[2])
        self.assertNotIn("ready_ms", row["deliveries"][-1])
        self.assertEqual(
            join.outcome(row, "library")[1:3],
            ("Receipt unconfirmed", "1 confirmed. Offline"),
        )

    async def test_peer_loss_mid_replacement_stops_locally(self):
        op = self.station()
        await op.request(12, 32768, self.action(1))
        real = op.sendto

        def lose_after_one_window(packet, peer):
            if packet.startswith(b"POS1PAGE") and packet[10] >= 1:
                return len(packet)
            return real(packet, peer)

        op.sendto = lose_after_one_window
        await op.request(12, 32768, self.action(2, 1))
        await op.wait(20.1)
        state = await service.status(op)
        self.assertEqual(state["error"], 25)
        self.assertEqual(state["completed"], 1)
        self.assertEqual(state["requested"], 2)
        self.assertEqual(state["phase"], service.CLOSED)
        self.assertEqual((await book.counters(op))["commits"], 0)
        self.assertTrue(op.lib.peer_restored())
        for page in (53, 64):
            with self.assertRaises(ValueError):
                await op.request(offset=page)

    async def test_enrollment_expires_during_replacement(self):
        op = self.station()
        await op.request(12, 32768, self.action(1))
        await op.wait(3597)
        send = op.sendto

        def pause_after_first_read(packet, peer):
            if packet.startswith(b"POS1PAGE") and packet[8] >= 4:
                return len(packet)
            return send(packet, peer)

        op.sendto = pause_after_first_read
        await op.request(12, 32768, self.action(2, 1))
        self.assertEqual((await book.counters(op))["blocks"], 4)
        await op.wait(3)
        state = await service.status(op)
        self.assertEqual((state["error"], state["final_phase"]), (32, service.DOWNLOAD))
        self.assertEqual((state["completed"], state["cleared"]), (1, 1))
        self.assertTrue(op.lib.peer_restored())
        with self.assertRaises(ValueError):
            await op.request(offset=53)
        with self.assertRaises(ValueError):
            await op.request(12, 32768, self.action(2, 1))

    async def test_interrupted_stop_does_not_restore_early(self):
        op = self.station()
        await op.request(12, 32768, self.action(1))
        await op.request(12, 32768, self.action(2, 1))
        op.lib.peer_cancel(0)
        self.assertFalse((await service.status(op))["cleared"])
        self.assertFalse(op.lib.peer_restored())
        with self.assertRaises(ValueError):
            await op.request(offset=64)

    async def test_session_limit_and_packet_numbers_cross_sixteen_bits(self):
        op = self.station()
        for serial in range(1, direct.BOOK_LIMIT + 1):
            await op.request(12, 32768, self.action(serial, serial % 2))
        state = await service.status(op)
        self.assertEqual(state["completed"], direct.BOOK_LIMIT)
        self.assertEqual(state["tx"], 4 + 258 * direct.BOOK_LIMIT)
        self.assertGreater(state["consumed"], 65536)
        self.assertEqual(op.record["libraries"][0]["verified"], direct.BOOK_LIMIT)
        with self.assertRaises(ValueError):
            await op.request(12, 32768, self.action(direct.BOOK_LIMIT + 1))
        self.assertEqual(state, await service.status(op))
        op.lib.peer_cancel(1)
        self.assertTrue(op.lib.peer_restored())

    async def test_end_of_input_without_delivery(self):
        op = self.station()
        with (
            patch.object(service, "console_ready", return_value=True),
            patch.object(service.sys, "stdin", io.StringIO("send 1\nstatus\n")),
        ):
            self.assertEqual(
                await service.command(op, True, volumes=library.VOLUMES), 0
            )
        row = await self.run_service(op, commands=(0,))
        self.assertFalse(library.passed(row))
        self.assertEqual(join.outcome(row, "library")[0], "paused")
        self.assertFalse(op.commands)
        self.assertEqual(row["service"]["commands"], 0)
