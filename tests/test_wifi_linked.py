"""The direct peer can advance only after the previous delivery completes."""

import hmac
import json
import unittest
from unittest.mock import Mock, patch

from bench import wifi_direct as direct
from bench import wifi_join as join
from bench import wifi_rates
from tools import touch_observer


class Linked(unittest.TestCase):
    def test_eight_distinct_objects_one_station(self):
        port, record = Mock(), {}
        port.sendto.side_effect = lambda p, addr: len(p)
        endpoint = direct.Echo("12345678 " + "01" * 32 + "\n", record, port)
        endpoint.owner = bytes.fromhex("020000112233")
        address = bytes.fromhex("020000445566")
        peer = (direct.GROUP, direct.LOCAL_TYPE, 0, 1, address)
        context = b"POSITRON Wi-Fi check v1" + endpoint.name + endpoint.owner + address
        key = hmac.digest(endpoint.key, context, "sha256")

        def request(i):
            head = b"POS1FLOW" + bytes([i]) * 32
            return head + hmac.digest(key, head, "sha256")

        def offer(packet):
            port.recvfrom.return_value = packet, peer
            endpoint.answer("8")

        with (
            patch.object(direct, "ours", return_value=True),
            patch.object(direct, "station_authorized", return_value=True) as authorized,
            patch("builtins.print"),
        ):
            previous = None
            for i in range(8):
                offer(request(i))
                obj = endpoint.transfer
                self.assertIsNot(obj, previous)
                self.assertEqual(len(record["transfers"]), i + 1)
                offer(request(i + 1))
                self.assertIs(obj, endpoint.transfer)
                self.assertFalse(obj.counts["verified"])
                for block in range(16):
                    data = obj.source[block * 1024 : (block + 1) * 1024]
                    head = b"POS1BACK" + block.to_bytes(4, "little") + obj.digest
                    offer(head + obj.tag(head, data) + data)
                head = b"POS1POLL" + bytes(32)
                offer(head + obj.tag(head))
                self.assertTrue(obj.counts["verified"])
                offer(request(0))
                self.assertIs(obj, endpoint.transfer)
                previous = obj
                if i == 0:
                    authorized.return_value = False
                    offer(request(1))
                    authorized.return_value = True
                    self.assertIs(obj, endpoint.transfer)
                    with patch.object(
                        direct.time, "monotonic", return_value=endpoint.until
                    ):
                        offer(request(1))
                    self.assertIs(obj, endpoint.transfer)
            offer(request(8))
            self.assertEqual(record["flows"], [{"started": 8, "verified": 8}])
            self.assertEqual(len(record["transfers"]), 8)
            self.assertEqual(record["messages"]["verified"], 8)
            self.assertEqual(len(endpoint.used), 1)


class Evidence(unittest.TestCase):
    def setUp(self):
        path = wifi_rates.ARCHIVE.with_name("wifi-linked-physical.json")
        self.record = json.loads(path.read_text())
        self.runs = [r for r in self.record["runs"] if r["mode"] == "linked"]

    def test_current_receiver_and_controls(self):
        record = self.record
        self.assertEqual(record["receiver"], touch_observer.FIRST_PRELOAD_SOURCE)
        self.assertEqual(record["dashboard_sha256"], touch_observer.GEN13_SHA)
        for name in ("initial_cache", "final_cache"):
            cache = record[name]
            self.assertEqual(
                (cache["initial_matches"], cache["matches"], cache["sent"]),
                (47, 47, []),
            )
            self.assertEqual(cache["upload_bytes"], 312)
            self.assertTrue(cache["whole_verified"] and cache["restored"])
        live = record["reconnected"]
        self.assertEqual(live["source"], record["receiver"])
        self.assertEqual(live["digest"], record["dashboard_sha256"])
        self.assertEqual(
            (live["generation"], live["trial"], live["staged"], live["retries"]),
            (13, 0, 0, 0),
        )
        self.assertEqual({row["platform"] for row in record["guests"]}, {"kvm", "tcg"})
        for row in record["guests"]:
            self.assertTrue(
                row["screen_checked"] and row["translation_off"] and row["restored"]
            )
            self.assertTrue(row["first_translation_off"] and row["first_restored"])
            self.assertFalse(row["alive"] or row["retries"])
            self.assertEqual(
                row["station_build"]["template_header_sha256"], join.LINKED_TEMPLATE
            )
        for row in record["runs"] + record["prototypes"]:
            for cycle in (row["calibration"], row):
                self.assertTrue(
                    cycle["stop_confirmed"]
                    and cycle["restored"]
                    and cycle["translation_off"]
                )
                self.assertEqual(cycle["off"], "yes")
            r = row["load"]["join"]
            self.assertEqual(r["passed"], join.passed(r, row["mode"]))
        ctrl, auth = record["runs"][:2]
        self.assertEqual(ctrl["mode"], "associate-control")
        self.assertEqual(ctrl["load"]["join"]["tx"], 0)
        self.assertEqual(auth["mode"], "authorize")
        self.assertTrue(auth["load"]["join"]["authorized"])
        early, first, late = (r["load"]["join"] for r in record["prototypes"])
        self.assertEqual(
            (early["error"], early["tx"], early["message"]["sent"]), (5, 2, 0)
        )
        self.assertEqual(first["series"]["completed"], 8)
        self.assertEqual((late["error"], late["tx"], late["tx_done"]), (5, 8, 7))

    def test_only_count_complete_series(self):
        stats = wifi_rates.rates(self.record)["linked"]
        self.assertEqual(stats["associations"], len(self.runs))
        summary = self.record["summary_card"]
        self.assertEqual(
            (summary["effect"], summary["generation"], summary["retries"]),
            ("applied", 13, 0),
        )
        count = stats["objects"]
        self.assertEqual(
            summary["wifi_card"]["evidence"], f"{count}/{count} OK. OFFLINE"
        )
        self.assertEqual(stats["bytes_each_way"], len(self.runs) * 8 * 16384)
        self.assertEqual(
            stats["series_Mbps"],
            round(16 * stats["bytes_each_way"] / sum(stats["series_us"]), 3),
        )
        self.assertLessEqual(stats["message_min_us"], stats["message_median_us"])
        self.assertLessEqual(stats["message_median_us"], stats["message_p95_us"])
        self.assertLessEqual(stats["message_p95_us"], stats["message_max_us"])
        row = self.runs[-1]
        report = row["load"]["join"]
        self.assertEqual(row["card"]["evidence"], "8 ON 1 LINK. OFFLINE")
        self.assertEqual(report["stage"], 10)
        series = report["series"]
        owner = self.record["owner"]
        for fields, name, bad in (
            (series, "completed", 7),
            (series, "rejected", 1),
            (series, "elapsed_us", 100000),
            (series, "polls", 7),
            (series, "times_us", series["times_us"][:-1]),
            (report, "posted", 512),
            (report, "tx_done", report["tx"] - 1),
            (owner["flows"][-1], "verified", 7),
            (owner["transfers"][-1], "verified", False),
            (owner["transfers"][-1], "receipts", 0),
            (owner, "transfers", owner["transfers"][:-1]),
            (row, "translation_off", False),
            (row["calibration"], "stop_confirmed", False),
            (self.record["erasure"], "status", 0),
        ):
            with (
                self.subTest(field=name),
                patch.dict(fields, {name: bad}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.record)
