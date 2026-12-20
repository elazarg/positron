"""Check the same edit proof with and without auxiliary telemetry."""

import json
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bench import wifi_edit, wifi_load, wifi_modes
from bench.operator import dashboard, progress
from harness import x86_ble as ble
from tests.test_wifi_service import RESULTS
from tools import touch_observer


class Operator:
    key = bytes(16)
    retries = 0

    def __init__(self):
        self.state = SimpleNamespace(next=4, receipt=bytes(16))
        self.reads = []
        self.writes = 0
        self.overrides = {}
        self.receiver = touch_observer.PRELOAD_SOURCE
        self.identity = (76, bytes(32).hex())

    async def request(self, op=0, offset=0, data=b""):
        if op:
            if (op, offset) != (12, 17):
                raise AssertionError("Unexpected action")
            self.writes += 1
            tag = ble.encode(self.key, self.state.next, op, offset, data)[-16:]
            self.state = SimpleNamespace(next=self.state.next + 1, receipt=tag)
            return self.state
        self.reads.append(offset)
        pages = {
            0: b"PAD1",
            1: (b"PAD1" + self.receiver.encode()).ljust(128, b"\0"),
            13: struct.pack("<4I32s", 76, 2, 0, 1, bytes(32)),
            14: struct.pack("<I", 76),
            15: bytes(4),
            17: b"VIS8" + struct.pack("<II", 1, 10 + self.writes) + bytes(64),
            19: bytes(40),
            22: bytes(2),
            23: struct.pack("<21s45s9s8s", b"GUIDE", b"READY", b"00:00:00", b"RUNNING"),
        }
        return SimpleNamespace(
            data=self.overrides.get((self.writes, offset), pages[offset])
        )


class Companion(unittest.IsolatedAsyncioTestCase):
    async def test_same_proof_on_both_paths(self):
        for compact in (False, True):
            op = Operator()
            result = await progress.deliver(
                op,
                b"report",
                companion=op.identity,
                full_sample=not compact,
                wifi={
                    "now": "GUIDE",
                    "state": "RUNNING",
                    "evidence": "READY",
                    "utc": "00:00:00",
                },
            )
            pages = wifi_edit.PAGES["compact" if compact else "full"]
            self.assertEqual(op.reads, [*pages, 23, *pages])
            self.assertEqual(op.writes, 1)
            self.assertEqual(result["effect"], "applied")
            self.assertEqual(
                (result["generation"], result["frames"], result["edits"]), (13, 1, 11)
            )

    async def test_both_snapshots_reject_changes(self):
        for side in (0, 1):
            for page, data in (
                (1, b"PAD1"),
                (1, b"BAD1" + bytes(124)),
                (1, b"PAD1" + bytes(124)),
                (13, struct.pack("<4I32s", 76, 1, 0, 1, bytes(32))),
                (13, struct.pack("<4I32s", 76, 2, 1, 1, bytes(32))),
                (13, struct.pack("<4I32s", 76, 2, 0, 0, bytes(32))),
                (13, struct.pack("<4I32s", 76, 2, 0, 1, b"x" * 32)),
                (14, struct.pack("<I", 75)),
                (22, b"\1\0"),
                (17, b"VIS8" + bytes(72)),
                (17, b"VIS8" + struct.pack("<III", 1, 10, 1) + bytes(60)),
            ):
                if side and page == 1:
                    continue  # A writer checks the immutable receiver once.
                op = Operator()
                op.overrides[side, page] = data
                writer = progress.Progress(op, companion=op.identity)
                with (
                    self.subTest(side=side, page=page),
                    patch.object(progress.time, "time", return_value=0),
                ):
                    with self.assertRaises(ValueError):
                        await writer.report(
                            "Wi-Fi", "running", "Guide", "Ready", "Next"
                        )
                    with self.assertRaises(ValueError):
                        await writer.report(
                            "Wi-Fi", "running", "Guide", "Ready", "Next"
                        )
                    self.assertEqual(op.writes, side)

    async def test_receiver_reuse_stops_on_reconnect(self):
        op = Operator()
        op.transport = SimpleNamespace(client=object())
        check = dashboard.ReceiverCheck()
        for _ in range(2):
            self.assertEqual(await check.identify(op), op.receiver)
        self.assertEqual(op.reads, [1])
        op.transport.client = object()
        with self.assertRaisesRegex(ValueError, "connection changed"):
            await check.identify(op)
        check = dashboard.ReceiverCheck()
        await check.identify(op)
        op.retries += 1
        with self.assertRaisesRegex(ValueError, "connection changed"):
            await check.identify(op)

    async def test_reconnect_during_snapshot_stops_writer(self):
        op = Operator()
        original = op.request

        async def reconnect(*args, **kwargs):
            if kwargs.get("offset") == 14:
                op.retries += 1
            return await original(*args, **kwargs)

        op.request = reconnect
        writer = progress.Progress(op, companion=op.identity)
        with self.assertRaisesRegex(ValueError, "connection changed"):
            await writer.report("Wi-Fi", "running", "Guide", "Ready", "Next")
        self.assertEqual(op.writes, 0)

    async def test_comparison_needs_a_live_interactive_library_and_cards(self):
        parser = wifi_modes.parser("test")
        for opts in (
            ["--library", "--progress"],
            ["--library", "--interactive"],
            ["--resident", "--interactive", "--progress"],
        ):
            args = parser.parse_args(["--session", "unused", "--compare-edits", *opts])
            with (
                self.subTest(opts=opts),
                self.assertRaisesRegex(ValueError, "Edit comparison"),
            ):
                await wifi_load.run(args)

    async def test_no_compact_checks_without_companion(self):
        with self.assertRaises(ValueError):
            await dashboard.sample(Operator(), None, compact=True)

    async def test_changed_receipt_during_snapshot_is_not_a_baseline(self):
        op = Operator()
        original = op.request

        async def other_action(*args, **kwargs):
            reply = await original(*args, **kwargs)
            if kwargs.get("offset") == 14:
                op.state = SimpleNamespace(next=5, receipt=b"x" * 16)
            return reply

        op.request = other_action
        with self.assertRaisesRegex(ValueError, "changing"):
            await progress.deliver(op, b"report", companion=op.identity)
        self.assertEqual(op.writes, 0)

    async def test_stream_identifies_once_and_checks_both_revisions_each_time(self):
        op = Operator()
        writer = progress.Progress(op, companion=op.identity)
        with patch.object(progress.time, "time", return_value=0):
            for _ in range(2):
                await writer.report("Wi-Fi", "running", "Guide", "Ready", "Next")
        sample = [13, 14, 22, 17]
        self.assertEqual(op.reads, [1] + [*sample, 23, *sample] * 2)
        self.assertEqual(op.writes, 2)

    async def test_wrong_card_or_changed_frame_stops_the_stream(self):
        for page, bad in (
            (
                23,
                struct.pack("<21s45s9s8s", b"WRONG", b"READY", b"00:00:00", b"RUNNING"),
            ),
            (17, b"VIS8" + struct.pack("<II", 2, 11) + bytes(64)),
            (17, b"VIS8" + struct.pack("<II", 1, 12) + bytes(64)),
        ):
            op = Operator()
            op.overrides[1, page] = bad
            writer = progress.Progress(op, companion=op.identity)
            with (
                self.subTest(page=page),
                patch.object(progress.time, "time", return_value=0),
            ):
                for _ in range(2):
                    with self.assertRaises(ValueError):
                        await writer.report(
                            "Wi-Fi", "running", "Guide", "Ready", "Next"
                        )
                self.assertEqual(op.writes, 1)


class RecordedEdits(unittest.TestCase):
    def test_inactive_comparison(self):
        data = json.loads((RESULTS / "wifi-edit.json").read_text())
        self.assertEqual(
            [r["platform"] for r in data["runs"]], ["kvm", "tcg", "physical"]
        )
        for r in data["runs"]:
            self.assertEqual(r["summary"], wifi_edit.summarize(r["rows"]))
            self.assertTrue(r["restored"])
            self.assertEqual(r["retries"], 0)
            self.assertEqual(r["radio_stage_before_after"], [0, 0])
            self.assertEqual(r["build"]["dashboard_sha256"], touch_observer.GEN13_SHA)
            self.assertEqual(r["summary"]["full"]["calls"], 19)
            self.assertEqual(r["summary"]["compact"]["calls"], 13)
            if r["platform"] == "physical":
                self.assertEqual(r["translation_before_after"], [1, 1])
                self.assertEqual(r["summary"]["full"]["median_ms"], 3179.7645)
                self.assertEqual(r["summary"]["compact"]["median_ms"], 2354.968)
            else:
                self.assertTrue(r["screen_checked"])
        for guest in data["companion"]:
            self.assertTrue(guest["restored"] and guest["pin_tab_and_local_typing"])
            self.assertEqual(
                guest["stops_verified"], ["explicit", "disconnect", "local_takeover"]
            )

    def test_missing_or_unconfirmed_readback_invalidates_sample(self):
        data = json.loads((RESULTS / "wifi-edit.json").read_text())
        rows = data["runs"][-1]["rows"]
        for key, bad in (
            ("effect", "unknown"),
            ("elapsed_us", 1),
            ("calls", rows[0]["calls"][:-1]),
            ("retries", 1),
        ):
            with (
                self.subTest(key=key),
                patch.dict(rows[0], {key: bad}),
                self.assertRaises(ValueError),
            ):
                wifi_edit.summarize(rows)

    def test_live_comparison_is_backed_by_both_laptops(self):
        from bench import wifi_rates

        data = json.loads((RESULTS / "wifi-edit-live.json").read_text())
        rates = wifi_rates.rates(data, summary=True)["library"]
        self.assertEqual((rates["station_attempts"], rates["associations"]), (2, 2))
        self.assertEqual(
            (rates["requests"], rates["publications"], rates["deliveries"]),
            (88, 88, 88),
        )
        paired, normal = rates["sessions"]
        self.assertEqual([r["confirmed"] for r in (paired, normal)], [24, 64])
        self.assertEqual([r["live_edits"] for r in (paired, normal)], [24, 64])
        self.assertEqual(normal["active_us"], 388535091)
        self.assertEqual(normal["active_Mbps"], 1.382)
        self.assertEqual(normal["warm_median_ms"]["ready_ms"], 5834.019)
        self.assertEqual(normal["opening_repeats"], 1)
        self.assertEqual(data["owner"]["libraries"][-1]["replies_repeated"], 1)
        self.assertNotIn("edit_comparison", normal)
        comparison = paired["edit_comparison"]
        full, compact = comparison["full"], comparison["compact"]
        self.assertEqual([full["guides"], compact["guides"]], [12, 12])
        self.assertEqual([full["calls"], compact["calls"]], [26, 18])
        self.assertEqual(
            [full["dashboard_ms"], compact["dashboard_ms"]], [3315.135, 1814.092]
        )
        self.assertEqual(
            [full["after_receipt_ms"], compact["after_receipt_ms"]], [5274.17, 3772.765]
        )
        self.assertEqual([full["ready_ms"], compact["ready_ms"]], [7380.046, 5925.472])
        self.assertLess(compact["max_after_receipt_ms"], full["min_after_receipt_ms"])
        for r in data["runs"]:
            for cycle in (r, r["calibration"]):
                self.assertTrue(cycle["view_selection_and_mouse_preserved"])
                self.assertFalse(cycle["retries"])
        for r in data["runs"][2:]:
            guides = r["load"]["join"]["deliveries"]
            self.assertEqual([d["volume"] for d in guides], [0, 1] * (len(guides) // 2))

    def test_live_comparison_rejects_missing_samples_and_changed_timing(self):
        data = json.loads((RESULTS / "wifi-edit-live.json").read_text())
        guides = data["runs"][2]["load"]["join"]["deliveries"]
        timing = guides[1]["after_receipt"]
        calls = timing["calls"]
        for field, value in (
            ("mode", "full"),
            ("calls", calls[1:]),
            ("calls", calls[:-1]),
            ("calls", [calls[1], calls[0], *calls[2:]]),
            ("calls", [[0, 64, 100_000_000], *calls[1:]]),
        ):
            with (
                self.subTest(field=field),
                patch.dict(timing, {field: value}),
                self.assertRaises(ValueError),
            ):
                wifi_edit.live_summary(guides)
