"""Recompute delivery, idle and timing claims from the two laptop reports."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from bench import wifi_handbook as book
from bench import wifi_join as join
from bench import wifi_library as library
from bench import wifi_library_rates, wifi_programs, wifi_rates
from tests.git_history import require_revision
from tests.test_wifi_service import RESULTS
from tools import live_x86


class Measurements(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((RESULTS / "wifi-library-physical.json").read_text())
        self.runs = [r for r in self.data["runs"] if r["mode"] == "library"]

    def test_rebuild_both_guides(self):
        revision = self.data["catalog"][0]["revision"]
        require_revision(self, revision)
        rebuilt = library.catalog(revision)
        self.assertEqual([m for _, m in rebuilt], self.data["catalog"])
        self.assertEqual([m["content_bytes"] for _, m in rebuilt], [906251, 585310])

    def test_rebuild_archived_stations_outside_the_live_selection(self):
        current = wifi_programs.loader("library", catalog=True)
        self.assertEqual(
            set(wifi_library_rates.EARLIER),
            set(wifi_library_rates.FULL) - {current.version},
        )
        self.assertGreaterEqual(wifi_library_rates.EARLIER.keys(), {74, 75})
        prior = {
            "generation": self.data["generation"],
            "digest": self.data["dashboard_sha256"],
            "receiver": self.data["receiver"],
        }
        for version, digest in wifi_library_rates.EARLIER.items():
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                old = replace(current, version=version, expected=digest)
                raw, meta = old.build(Path(tmp), prior)
                self.assertEqual(meta["header_sha256"], digest)
                self.assertEqual(
                    len(raw) - live_x86.HEADER.size, wifi_library_rates.FULL[version]
                )
                with self.assertRaises(ValueError):
                    join.bind(raw, None, "library")

    def test_receipts_and_independent_commands(self):
        result = wifi_rates.rates(self.data)["library"]
        sessions = result["sessions"]
        counts = [len(s["deliveries"]) for s in sessions]
        self.assertEqual(counts, [3, 3, 11, 11, 60, 44, 17, 3, 64, 64])
        self.assertEqual(result["station_attempts"], 12)
        self.assertEqual(result["associations"], 10)
        self.assertEqual(result["requests"], 283)
        self.assertEqual(result["publications"], 281)
        self.assertEqual(result["deliveries"], 280)
        self.assertEqual(result["failed_requests"], 3)
        self.assertEqual(result["deliveries"], sum(counts))
        self.assertEqual(result["warm_deliveries"], sum(counts) - len(sessions))
        self.assertEqual(result["bytes"], sum(counts) * book.SIZE)
        self.assertEqual(result["median_Mbps"], 6.185)
        self.assertEqual(result["peak_Mbps"], 7.782)
        self.assertEqual(result["warm_min_ms"]["opening_ms"], 2.515)
        self.assertEqual(result["warm_median_ms"]["opening_ms"], 15.253)
        self.assertEqual(result["warm_p95_ms"]["opening_ms"], 103.666)
        self.assertEqual(result["warm_min_ms"]["confirmed_ms"], 1888.378)
        self.assertEqual(result["warm_min_ms"]["publication_ms"], 1077.902)
        self.assertEqual(result["warm_edits"], 154)
        self.assertTrue(all(s["upload_bytes"] == 31992 for s in sessions))
        self.assertEqual(self.data["owner"]["messages"]["verified"], result["requests"])
        self.assertEqual(result["requests"], sum(counts) + result["failed_requests"])
        first = sessions[0]["deliveries"][0]
        self.assertEqual(first["receipt_sends"], 2)
        self.assertEqual(first["bluetooth_recovery_ms"], 285.615)
        self.assertEqual(first["commits"], 1)
        self.assertLess(first["first_receipt_ms"], first["confirmed_ms"])
        for row in self.runs:
            self.assertTrue(row["view_selection_and_mouse_preserved"])
            self.assertTrue(row["calibration"]["view_selection_and_mouse_preserved"])
            self.assertGreater(row["load"]["join"]["dashboard_windows"], 0)
            self.assertFalse(row["load"]["join"]["faults"])

    def test_final_station_reports_each_dashboard_update(self):
        result = wifi_rates.rates(self.data, summary=True)["library"]
        live = result["sessions"][-1]
        self.assertNotIn("deliveries", live)
        self.assertEqual(live["version"], 76)
        self.assertTrue(live["passed"])
        self.assertEqual(live["confirmed"], 64)
        self.assertEqual(live["live_edits"], 64)
        self.assertEqual(live["opening_repeats"], 2)
        self.assertEqual(live["clock"]["span_Mbps"], 1.014)
        self.assertEqual(live["warm_median_ms"]["confirmed_ms"], 2248.095)
        self.assertEqual(live["warm_median_ms"]["ready_ms"], 7843.689)
        self.assertEqual(live["warm_p95_ms"]["ready_ms"], 10709.467)
        self.assertEqual(live["warm_edits"], 63)
        self.assertEqual(live["warm_median_ms"]["dashboard_ack_ms"], 134.19)
        self.assertEqual(live["warm_median_ms"]["after_receipt_ms"], 5505.533)
        self.assertFalse(self.data["owner_opening_replay"])
        card = self.data["summary_card"]
        self.assertEqual((card["effect"], card["generation"]), ("applied", 13))
        self.assertEqual(card["wifi_card"]["evidence"], "64 MIB TWICE. OFFLINE")
        reconnect = self.data["reconnected"]
        self.assertEqual((reconnect["generation"], reconnect["enabled"]), (13, 1))
        self.assertEqual((reconnect["trial"], reconnect["staged"]), (0, 0))
        self.assertEqual(reconnect["digest"], self.data["dashboard_sha256"])

    def test_earlier_physical_failures_are_not_credited_as_deliveries(self):
        sessions = wifi_rates.rates(self.data)["library"]["sessions"]
        self.assertEqual(
            [
                (r["requested"], r["published"], len(r["deliveries"]))
                for r in sessions
                if r["version"] == 74 and not r["passed"]
            ],
            [(61, 60, 60), (45, 45, 44), (18, 17, 17)],
        )
        opening, receipt, partial = [r["load"]["join"] for r in self.runs[4:7]]
        for trial in (opening, receipt, partial):
            self.assertFalse(join.passed(trial, "library"))
            self.assertFalse(library.passed(trial))
        self.assertEqual(opening["error"], 24)
        self.assertEqual(receipt["book"]["missed"], 2)
        self.assertEqual(partial["book"]["blocks"], 360)
        self.assertEqual(partial["tx_status"], 0x83)
        missing = [p for p in self.data["owner"]["handbooks"] if not p["accepted"]]
        for item, key, value in (
            (opening, "passed", True),
            (opening["service"], "commands", 60),
            (opening["message"], "protected_rx", 1),
            (missing[0], "reads", 1),
            (receipt["book"], "seen", 1),
            (receipt["deliveries"][-1]["attempts"][-1], "receipt_sha256", "a" * 64),
            (missing[1], "distinct_blocks", 1023),
            (partial["book"], "commits", 1),
            (partial["transfer"], "checked", 1024),
            (partial["traffic"], "status", 1),
            (missing[2], "blocks_sent", 0),
        ):
            with (
                self.subTest(key=key),
                patch.dict(item, {key: value}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.data)

    def test_idle_pause_and_follow_up_latency(self):
        sessions = wifi_rates.rates(self.data)["library"]["sessions"]
        cards, quiet = [s for s in sessions if len(s["deliveries"]) == 11]
        self.assertEqual([x["live_edits"] for x in (cards, quiet)], [11, 0])
        self.assertEqual(cards["quiet_intervals_ms"], [63202])
        self.assertEqual(quiet["quiet_intervals_ms"], [62452])
        self.assertEqual(cards["warm_median_ms"]["after_receipt_ms"], 5144.867)
        self.assertEqual(quiet["warm_median_ms"]["after_receipt_ms"], 1928.948)
        self.assertEqual(cards["deliveries"][6]["confirmed_ms"], 10547.467)
        self.assertEqual(quiet["deliveries"][6]["confirmed_ms"], 2515.416)

    def test_uninterrupted_session_and_failed_starts(self):
        result = wifi_rates.rates(self.data)["library"]
        (quiet,) = (s for s in result["sessions"] if s["version"] == 75)
        self.assertEqual(quiet["live_edits"], 0)
        self.assertTrue(quiet["passed"])
        self.assertEqual(quiet["requested"], 64)
        self.assertEqual(quiet["published"], 64)
        self.assertEqual(quiet["opening_repeats"], 6)
        self.assertEqual(
            [d["name"] for d in quiet["deliveries"]], list(library.VOLUMES) * 32
        )
        self.assertEqual(quiet["deliveries"][18]["receipt_sends"], 2)
        self.assertEqual(quiet["warm_median_ms"]["publication_ms"], 1411.595)
        self.assertEqual(quiet["warm_median_ms"]["confirmed_ms"], 2309.352)
        self.assertEqual(quiet["warm_median_ms"]["ready_ms"], 4289.792)
        self.assertEqual(quiet["warm_p95_ms"]["ready_ms"], 5881.207)
        self.assertEqual(quiet["warm_edits"], 0)
        self.assertNotIn("dashboard_ack_ms", quiet["warm_median_ms"])
        self.assertEqual(quiet["clock"]["request_span_ms"], 290234.714)
        self.assertEqual(quiet["clock"]["span_Mbps"], 1.850)
        self.assertEqual(
            [r["elapsed_us"] for r in result["beacon_timeouts"] if r["version"] == 75],
            [1101342, 1101360],
        )
        self.assertEqual(
            result["station_attempts"],
            result["associations"] + len(result["beacon_timeouts"]),
        )
        missed = next(
            r["load"]["join"] for r in self.runs if r["load"]["join"]["stage"] == 3
        )
        for field, replacement in (
            ("tx", 1),
            ("elapsed_us", 100),
            ("deliveries", [{}]),
        ):
            with (
                self.subTest(field=field),
                patch.dict(missed, {field: replacement}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.data)

    def test_reject_incomplete_or_misordered_evidence(self):
        owner = self.data["owner"]
        peer = owner["handbooks"][1]
        auto = self.runs[0]
        first = auto["load"]["join"]["deliveries"][0]
        run = next(row for row in self.runs if "status_reads" in row)
        pause = run["status_reads"][2]
        for data, key, value in (
            (owner["libraries"][0], "started", 1),
            (peer, "serial", 1),
            (peer, "volume", 0),
            (peer, "receipt_sha256", owner["handbooks"][0]["receipt_sha256"]),
            (auto, "staging", ["usb"] * 4),
            (auto, "upload_bytes", [312] * 4),
            (auto["calibration"], "stop_confirmed", False),
            (auto, "translation_off", False),
            (first["attempts"][0], "receipt_sha256", "0" * 64),
            (first["attempts"][0], "request_ms", 1),
            (first["live_edit"], "ack_ms", first["ready_ms"]),
            (pause, "tx", pause["tx"] + 1),
            (pause, "turns", run["status_reads"][1]["turns"]),
            (self.data["cleanup"], "interface_removed", False),
            (self.data["erasure"], "status", 1),
            (self.data["final_cache"], "matches", 46),
        ):
            with (
                self.subTest(field=key),
                patch.dict(data, {key: value}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.data)

    def test_early_receipt_cannot_be_used_as_a_speed_measurement(self):
        row = self.runs[0]
        timeline = row["progress_ms"]
        at = next(i for i, event in enumerate(timeline) if event["event"] == "handbook")
        with (
            patch.dict(timeline[at], {"ms": timeline[at - 1]["ms"]}),
            self.assertRaises(ValueError),
        ):
            wifi_library_rates.command_clock(row)
