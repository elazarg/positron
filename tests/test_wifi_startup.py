"""Evidence for the first station boot from the updated SanDisk."""

import json
import struct
import unittest
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from bench import wifi_input, wifi_load, wifi_rates, wifi_startup
from bench import wifi_service as service
from bench.operator import progress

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
            "pad_taps": 8,
            "pad_clicks": 9,
            "mouse_phase": 1,
            "mouse_reports": 4,
        }
        self.assertEqual(receipt["input_samples"], [sample])
        self.assertEqual(receipt["status_reads"], 3)
        self.assertEqual(events[0], call({"input_sample": sample}))

    async def test_ignore_sample_straddling_completion_or_stop(self):
        self.op.request.return_value = SimpleNamespace(data=bytes(24))
        with patch.object(wifi_input, "counters", return_value={}):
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
                patch.object(wifi_input, "counters", return_value={}) as read,
                self.assertRaisesRegex(ValueError, "Unexpected"),
            ):
                await self.run_batch(replies)
            self.assertEqual(read.await_count, len(replies) - 1)


class LocalCheck(unittest.IsolatedAsyncioTestCase):
    def test_end_state_accounts_only_for_confirmed_cues(self):
        edit = {"effect": "applied"}
        before = (1, 3, 0, 6, 0, 1)
        self.assertEqual(wifi_load.dashboard_changes(before, before, {}), [])
        station = {
            "live_edit": edit,
            "input_checks": [{"start": edit, "end": edit}, {"start": edit}],
        }
        self.assertEqual(
            wifi_load.dashboard_changes(before, (1, 7, 0, 6, 0, 1), station), []
        )
        station["input_checks"][-1]["end"] = {"effect": "monitor_only"}
        changed = wifi_load.dashboard_changes(before, (1, 8, 1, 3, 0, 1), station)
        self.assertEqual(changed, ["edits", "performance", "pin"])

    def setUp(self):
        self.result = {"batches": []}
        self.state = {"phase": 1, "completed": 0, "active_ms": 0}
        self.op = object()
        self.writer = progress.Progress(self.op)
        self.events = []

        def mock(target, name, **kwargs):
            return self.enterContext(patch.object(target, name, **kwargs))

        mock(
            progress,
            "deliver",
            side_effect=lambda op, data, **kw: {"wifi_card": kw["wifi"]},
        )
        mock(service, "emit", side_effect=self.events.append)
        self.ready = mock(service, "console_ready", return_value=False)
        self.keyboard = mock(service.render, "keyboard", return_value="dashboard")
        self.display = mock(service.render, "status", return_value={"performance": 0})
        self.status = mock(service, "status", return_value=self.state)
        self.batch = mock(service, "batch", side_effect=self.transfer)

    async def transfer(self, op, state, count, *, observe_input):
        self.assertIs(op, self.op)
        self.assertTrue(observe_input)
        self.assertEqual(count, 64)
        self.assertEqual(self.events[0]["input_cue"]["now"], "TAB TWICE + TOUCHPAD")
        n = state["completed"]
        sample = {
            "start_ms": n,
            "end_ms": n + 1,
            "before": n,
            "after": n + 2,
            "flips": n,
            "pad_reports": n,
            "pad_taps": 0,
            "pad_clicks": 0,
            "mouse_reports": 0,
            "mouse_phase": 1,
            "map_us": 0,
            "stats_us": 0,
        }
        self.state = dict(state, completed=n + 64, active_ms=n + 64)
        self.status.return_value = self.state
        return self.state, {
            "objects": 64,
            "completed": n + 64,
            "end_ms": n + 64,
            "status_reads": 5,
            "input_samples": [
                sample,
                dict(
                    sample,
                    start_ms=n + 8,
                    end_ms=n + 9,
                    before=n + 8,
                    after=n + 9,
                    flips=n + 1,
                    pad_reports=n + 3,
                    pad_taps=1,
                    pad_clicks=2,
                    map_us=15,
                ),
            ],
        }

    async def check_input(self):
        return await service.input_check(self.op, self.writer, self.state, self.result)

    async def test_explicit_command_and_visible_interval(self):
        self.ready.return_value = True
        with patch("sys.stdin", StringIO("input\nstop\n")):
            self.assertEqual(await service.command(self.op, False), 0)
            self.assertNotIn("input", self.events[-1]["expected"])
        with patch("sys.stdin", StringIO("input\n")):
            self.assertEqual(await service.command(self.op, True), "input")
        self.events.clear()
        self.ready.return_value = False
        end = await self.check_input()
        self.assertEqual(end["completed"], 640)
        self.assertEqual(self.batch.await_count, 10)
        (window,) = self.result["input_checks"]
        self.assertEqual((window["first_batch"], window["batches"]), (0, 10))
        self.assertEqual(self.events[-1]["input_cue"]["now"], "INPUT DONE")
        self.assertEqual(
            self.events[-1]["input_cue"]["evidence"], "10 FLIPS. 10 TAPS. 20 CLICKS"
        )
        self.assertEqual(window["end"]["event"]["seq"], 2)
        self.assertEqual(window["activity"]["intervals"], 10)

    async def test_pause_between_batches_for_operator(self):
        self.ready.return_value = True
        with patch("sys.stdin", StringIO("stop\n")):
            end = await self.check_input()
            self.assertEqual(end["completed"], 64)
            self.assertEqual(await service.command(self.op, True), 0)
        self.assertEqual(self.batch.await_count, 1)

    async def test_map_required_and_capacity_checked_before_cue(self):
        self.display.return_value = {"performance": 1}
        await self.check_input()
        self.display.return_value = {"performance": 0}
        self.keyboard.return_value = "local pad"
        await self.check_input()
        self.keyboard.return_value = "dashboard"
        self.state["completed"] = 4096 - 639
        await self.check_input()
        self.assertEqual([list(e) for e in self.events], [["blocked"]] * 3)
        self.batch.assert_not_awaited()
        self.assertEqual(self.writer.expected, 1)

    async def test_never_edit_local_pad_or_claim_success_after_close(self):
        self.keyboard.side_effect = ["dashboard", "local pad", "dashboard"]
        self.ready.return_value = True
        await self.check_input()
        self.assertIn("blocked", self.events[-1])
        self.assertNotIn("end", self.result["input_checks"][-1])
        self.events.clear()
        self.batch.side_effect = None
        self.batch.return_value = ({"phase": service.CLOSED}, None)
        self.assertEqual(await self.check_input(), {"phase": service.CLOSED})
        self.assertEqual([list(e) for e in self.events], [["input_cue"]])
        self.assertNotIn("end", self.result["input_checks"][-1])

    async def test_zero_coverage_is_distinct_from_no_observed_input(self):
        cue = await wifi_input.finish(self.writer, {"intervals": 0})
        self.assertEqual(cue["wifi_card"]["evidence"], "NO PAIRED READINGS")
        for count, expected in (
            (0, "0 FLIPS. 0 TAPS. 0 CLICKS"),
            (2**32 - 1, "4294967295 FLIPS. 8589934590 TAPS/CLICKS"),
        ):
            cue = await wifi_input.finish(
                self.writer,
                {
                    "intervals": 1,
                    "flips": count,
                    "pad_reports": 1850,
                    "pad_taps": count,
                    "pad_clicks": count,
                },
            )
            self.assertEqual(cue["wifi_card"]["evidence"], expected)
            self.assertLessEqual(cue["bytes"], 128)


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
        self.assertNotIn("pad_taps", active)
        self.assertNotIn("pad_clicks", active)
        self.assertEqual(
            active["redraws_us"], [9527, 9858, 9541, 9838, 9527, 9521, 9961]
        )
        self.assertEqual((active["mouse_phases"], active["mouse_reports"]), ([1], 0))
        self.assertEqual(self.rows[-1]["dashboard_changes"], ["performance", "pin"])
        self.assertEqual(
            [s["completed"] for s in self.rows[-1]["operator_status"]], [0, 1537]
        )

    def test_incomplete_gesture_evidence_is_not_a_zero(self):
        batches = self.live["batches"]
        sample = batches[1]["input_samples"][0]
        for added in (
            {"pad_taps": 0},
            {"pad_clicks": 0},
            {"pad_taps": 0, "pad_clicks": 0},
        ):
            with (
                patch.dict(sample, added),
                self.assertRaisesRegex(ValueError, "touchpad"),
            ):
                wifi_input.activity(batches, self.live["opened"]["active_ms"])

    def test_ignore_gaps_and_stalled_intervals(self):
        samples = self.live["batches"][1]["input_samples"]
        with patch.dict(samples[1], before=samples[0]["after"]):
            result = wifi_input.activity(
                self.live["batches"], self.live["opened"]["active_ms"]
            )
        self.assertEqual(result["intervals"], 61)
        self.assertEqual(
            result["pad_reports"],
            4620 - samples[1]["pad_reports"] + samples[0]["pad_reports"],
        )

    def test_replay_cues_around_their_own_batches(self):
        # Insert synthetic cues around two existing batches. Neither
        # the earlier single object nor the remaining batches count.
        row = self.rows[-1]
        events = row["progress_ms"]
        batches = self.live["batches"]
        counts = wifi_input.activity(batches[1:3], batches[0]["end_ms"])
        window = {"first_batch": 1, "batches": 2, "activity": counts, "end": {}}
        start = next(i for i, e in enumerate(events) if e["event"] == "input_sample")
        end = [i for i, e in enumerate(events) if e["event"] == "batch"][2]
        with_cues = [
            *events[:start],
            dict(events[start], event="input_cue"),
            *events[start : end + 1],
            dict(events[end], event="input_result"),
            dict(events[end], event="input_cue"),
            *events[end + 1 :],
        ]
        with (
            patch.dict(self.live, input_checks=[window]),
            patch.dict(row, progress_ms=with_cues),
        ):
            wifi_startup.command_clock(row)
            with (
                patch.dict(counts, flips=1234),
                self.assertRaisesRegex(ValueError, "Wrong input"),
            ):
                wifi_startup.command_clock(row)
            with (
                patch.dict(window, first_batch=-1),
                self.assertRaisesRegex(ValueError, "range"),
            ):
                wifi_startup.command_clock(row)
            with (
                patch.dict(row, progress_ms=events),
                self.assertRaisesRegex(ValueError, "progress event"),
            ):
                wifi_startup.command_clock(row)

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
