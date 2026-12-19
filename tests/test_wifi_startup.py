"""Evidence for the first station boot from the updated SanDisk."""

import json
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from bench import wifi_rates, wifi_startup
from bench import wifi_service as service

RESULTS = Path(__file__).parents[1] / "bench/results/x86-touch"


class Sampling(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.before = {"phase": 1, "commands": 0, "completed": 0, "active_ms": 0}
        self.busy = {
            "phase": 3,
            "commands": 1,
            "requested": 2,
            "completed": 0,
            "active_ms": 1,
        }
        self.later = dict(self.busy, completed=1, active_ms=9)
        self.end = dict(
            self.later, completed=2, phase=1, tx=48, done=48, batch_us=50, active_ms=10
        )
        self.op = SimpleNamespace(request=AsyncMock())

    async def run_batch(self, replies):
        with (
            patch.object(service, "status", side_effect=replies),
            patch.object(service.asyncio, "sleep"),
            patch.object(service, "emit") as emit,
        ):
            result = await service.batch(self.op, self.before, 2, observe_input=True)
        return result, emit.call_args_list

    async def test_observe_without_changing_input_or_reissuing_batch(self):
        self.op.request.side_effect = [
            None,
            SimpleNamespace(data=struct.pack("<10I", *range(10))),
            SimpleNamespace(data=struct.pack("<4I", 1, 2, 3, 4)),
            SimpleNamespace(data=struct.pack("<6I", *range(1, 7))),
        ]
        (state, receipt), events = await self.run_batch(
            [self.busy, self.later, self.end]
        )
        self.assertEqual(state, self.end)
        self.assertEqual(
            self.op.request.await_args_list,
            [
                call(12, 32768, b"\2\0"),
                call(offset=19),
                call(offset=18),
                call(offset=42),
            ],
        )
        sample = {
            "start_ms": 1,
            "end_ms": 9,
            "before": 0,
            "after": 1,
            "flips": 0,
            "map_us": 3,
            "stats_us": 4,
            "pad_reports": 7,
            "mouse_phase": 1,
            "mouse_reports": 4,
        }
        self.assertEqual(receipt["input_samples"], [sample])
        self.assertEqual(receipt["status_reads"], 3)
        self.assertEqual(events[0], call({"input_sample": sample}))

    async def test_ignore_sample_straddling_completion_or_stop(self):
        self.op.request.return_value = SimpleNamespace(data=bytes(24))
        with patch.object(service, "input_counters", return_value={}):
            (_, receipt), events = await self.run_batch([self.busy, self.end])
            self.assertEqual(receipt["input_samples"], [])
            self.assertEqual(len(events), 1)
            closed = {"phase": service.CLOSED}
            self.assertEqual(
                await self.run_batch([self.busy, closed]), ((closed, None), [])
            )

    async def test_check_both_ends_of_read(self):
        for replies in (
            [dict(self.busy, requested=3)],
            [dict(self.busy, phase=0)],
            [self.busy, dict(self.later, commands=2)],
            [self.later, self.busy],
            [self.busy, dict(self.later, completed=2)],
        ):
            with (
                self.subTest(replies=replies),
                patch.object(service, "input_counters", return_value={}) as read,
                self.assertRaisesRegex(ValueError, "Unexpected"),
            ):
                await self.run_batch(replies)
            self.assertEqual(read.await_count, len(replies) - 1)


class Predator(unittest.TestCase):
    def setUp(self):
        self.record = json.loads(
            (RESULTS / "wifi-station-usb-physical.json").read_text()
        )
        self.rows = self.record["runs"]
        self.live = self.rows[-1]["load"]["join"]

    def test_station_boot_and_receipts(self):
        r = wifi_rates.rates(self.record)["resident"]
        self.assertEqual((r["starts"], r["associations"], r["objects"]), (5, 5, 2376))
        self.assertEqual(r["bytes_each_way"], 38928384)
        self.assertEqual(r["active_Mbps"], 4.717)
        self.assertEqual(r["message_median_us"], 4016)
        self.assertEqual(len(r["MiB_batches_us"]), 37)
        self.assertEqual(len(r["startup"]["automatic"]), 3)
        self.assertEqual(
            r["startup"]["median"],
            {
                "upload_bytes": 2848,
                "upload_s": 1.306,
                "station_upload_bytes": 352,
                "station_upload_s": 0.15,
                "station_ms": 39631.03,
                "first_receipt_ms": 40457.565,
                "elapsed_ms": 83292.697,
            },
        )
        self.assertEqual(
            self.record["cleanup"]["carrier_changes_before"],
            self.record["cleanup"]["carrier_changes_after"],
        )
        self.assertEqual(self.record["summary_card"]["effect"], "applied")
        self.assertEqual(
            self.record["summary_card"]["wifi_card"]["evidence"],
            f"{r['objects']} X 16 KIB. OFFLINE",
        )
        self.assertEqual(self.rows[0]["load"]["join"]["tx"], 0)
        self.assertTrue(self.rows[1]["load"]["join"]["authorized"])
        for row in self.rows:
            self.assertFalse(row["retries"] or row["calibration"]["retries"])
            if row["mode"] == "resident":
                station = row["load"]["join"]
                self.assertGreater(station["dashboard_windows"], 0)
                self.assertEqual(station["live_edit"]["effect"], "applied")

    def test_separate_quiet_and_active_windows(self):
        quiet, active = wifi_rates.rates(self.record)["resident"]["startup"][
            "interactive"
        ]
        self.assertEqual((quiet["objects"], quiet["samples"]), (641, 36))
        self.assertEqual((quiet["flips"], quiet["pad_reports"]), (0, 0))
        self.assertEqual(self.rows[-2]["after_reconnect"]["flips"], 5)
        self.assertEqual(self.rows[-2]["after_reconnect"]["pad_reports"], 2526)
        self.assertEqual(
            (active["objects"], active["samples"], active["intervals"]), (1537, 86, 62)
        )
        self.assertEqual((active["flips"], active["pad_reports"]), (7, 4620))
        self.assertEqual(
            active["redraws_us"], [9527, 9858, 9541, 9838, 9527, 9521, 9961]
        )
        self.assertEqual((active["mouse_phases"], active["mouse_reports"]), ([1], 0))
        self.assertEqual(self.rows[-1]["dashboard_changes"], ["performance", "pin"])
        self.assertEqual(
            [s["completed"] for s in self.rows[-1]["operator_status"]], [0, 1537]
        )

    def test_ignore_gaps_and_stalled_intervals(self):
        samples = self.live["batches"][1]["input_samples"]
        with patch.dict(samples[1], before=samples[0]["after"]):
            result = wifi_startup.activity(self.live)
        self.assertEqual(result["intervals"], 61)
        self.assertEqual(
            result["pad_reports"],
            4620 - samples[1]["pad_reports"] + samples[0]["pad_reports"],
        )

    def test_refuse_mismatched_measurements(self):
        row = self.rows[2]
        batch = self.live["batches"][1]
        sample = batch["input_samples"][1]
        for item, key, value in (
            (self.record["initial"], "source", "other"),
            (row, "upload_bytes", [312] * 4),
            (row, "signed_bytes", row["upload_bytes"]),
            (row, "staging", ["usb"] * 3 + ["full"]),
            (row["calibration"], "upload_s", 0),
            (row["progress_ms"][1], "ms", 1),
            (row["progress_ms"][2], "event", "station"),
            (row["progress_ms"][2], "ms", row["progress_ms"][1]["ms"]),
            (self.rows[-1], "elapsed_ms", 1),
            (batch, "status_reads", 1),
            (sample, "start_ms", 0),
            (sample, "end_ms", batch["end_ms"] + 1),
            (sample, "before", 0),
            (sample, "after", batch["completed"]),
            (sample, "pad_reports", 0),
            (sample, "flips", -1),
            (sample, "mouse_phase", 100),
            (self.record["owner"]["transfers"][-1], "verified", False),
        ):
            with (
                self.subTest(key=key),
                patch.dict(item, {key: value}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.record)
