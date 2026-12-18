"""ThinkPad group lifetime, protected client and passive Predator checks."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from bench import wifi_beacon as beacon
from bench import wifi_direct as direct
from bench import wifi_load as load
from bench import wifi_probe
from tools import touch_observer

INFO = """Interface pos-direct
    addr 02:00:00:11:22:33
    ssid DIRECT-12345678-POSITRON
    type P2P-GO
    channel 1 (2412 MHz), width: 20 MHz
"""


class Group(unittest.TestCase):
    def test_only_channel_one_when_permitted(self):
        line = "  * 2412.0 MHz [1] (20.0 dBm)"
        self.assertTrue(direct.allowed(line))
        for flags in (" (disabled)", " (no IR)", " (radar detection)"):
            self.assertFalse(direct.allowed(line + flags))
        self.assertFalse(direct.allowed(line.replace("2412", "2437")))

    @patch.object(direct, "run")
    def test_preflight_requires_uplink_and_rejects_existing_group(self, run):
        with patch.object(direct, "uplink", return_value=None):
            with self.assertRaisesRegex(ValueError, "uplink"):
                direct.preflight()
            run.assert_not_called()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(direct, "NET", Path(tmp)),
        ):
            sta = Path(tmp) / direct.STATION
            (sta / "device").mkdir(parents=True)
            (sta / "device/vendor").write_text("0x8086")
            (sta / "device/device").write_text("0x7e40")
            (sta / "phy80211").symlink_to(Path(tmp) / "phy0")
            with patch.object(direct, "uplink", return_value=("5", "2")):
                run.return_value = INFO
                with self.assertRaisesRegex(ValueError, "Existing"):
                    direct.preflight()
                run.side_effect = ["type managed", "* 2412 MHz [1] (20 dBm)"]
                self.assertEqual(direct.preflight(), ("5", "2"))

    @patch.object(direct, "run")
    def test_prepare_repairs_new_station_only_after_release(self, run):
        with patch.object(direct, "ours", return_value=True):
            run.side_effect = [direct.GROUP, "", "yes"]
            with self.assertRaisesRegex(ValueError, "still managed"):
                direct.prepare("11", {})
            run.reset_mock()
            run.side_effect = [
                direct.GROUP,
                "",
                "no",
                "type managed",
                "",
                "",
                "type AP",
                "",
            ]
            record = {}
            direct.prepare("11", record)
            self.assertTrue(record["was_station"])
            self.assertEqual(
                run.call_args_list[1],
                call(direct.NM, "device", "set", direct.GROUP, "managed", "no"),
            )
            self.assertEqual(
                run.call_args_list[5],
                call(direct.IW, "dev", direct.GROUP, "set", "type", "__ap"),
            )

    @patch.object(direct, "run")
    def test_leave_replacement_alone(self, run):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(direct, "NET", Path(tmp)),
        ):
            for name in (direct.STATION, direct.GROUP):
                dev = Path(tmp) / name
                dev.mkdir()
                (dev / "phy80211").symlink_to(Path(tmp) / "phy0")
            (dev / "ifindex").write_text("8")
            self.assertTrue(direct.ours("8"))
            self.assertFalse(direct.remove("7"))
            with self.assertRaisesRegex(ValueError, "Lost"):
                direct.prepare("7", {})
            run.assert_not_called()
            direct.remove("8")
            run.assert_called_once_with(direct.IW, "dev", direct.GROUP, "del")

    def test_configuration_and_ticket(self):
        cfg = direct.configuration()
        self.assertRegex(cfg, r"psk=[0-9a-f]{64}\n")
        self.assertIn("mode=3", cfg)
        self.assertIn("frequency=2412", cfg)
        self.assertIn("key_mgmt=WPA-PSK", cfg)
        self.assertIn("pairwise=CCMP", cfg)
        self.assertNotEqual(cfg, direct.configuration())
        ticket = "abcdef01 " + "A_" * 16 + "\n"
        cfg = direct.configuration(ticket)
        self.assertIn('ssid="DIRECT-abcdef01-POSITRON"', cfg)
        self.assertIn('psk="' + "A_" * 16 + '"', cfg)
        for bad in (
            "",
            ticket + "x",
            ticket[:-2],
            ticket.replace("A", '"'),
            ticket.replace("_", "\n"),
        ):
            with self.assertRaises(ValueError):
                direct.configuration(bad)

    def test_only_report_known_events_and_authorization(self):
        with tempfile.TemporaryFile() as log:
            log.write(b"AP-ENABLED\nprivate values\nAP-STA-CONNECTED private\n")
            log.flush()
            self.assertEqual(direct.events(log), ["AP-ENABLED", "AP-STA-CONNECTED"])
        self.assertFalse(direct.authorized("authenticated: yes\n authorized: no"))
        self.assertTrue(direct.authorized("Station\n  authorized:\tyes\n"))
        self.assertFalse(direct.authorized("unauthorized: yes"))

    @patch.object(direct, "ours", return_value=True)
    @patch.object(direct, "uplink")
    @patch.object(direct, "run")
    def test_abort_on_uplink_change_or_wrong_channel(self, run, uplink, _):
        proc = Mock()
        proc.poll.return_value = None
        record = {}
        uplink.return_value = ("1", "6")
        with self.assertRaisesRegex(ValueError, "Uplink"):
            direct.serve("8", ("1", "5"), proc, None, record, False)
        self.assertFalse(record["uplink_continuous"])
        run.return_value = INFO.replace("2412", "2437")
        with (
            patch.object(direct.time, "monotonic", side_effect=[0, 9]),
            patch.object(direct, "events", return_value=["AP-ENABLED"]),
            self.assertRaisesRegex(ValueError, "channel 1"),
        ):
            direct.serve("8", uplink.return_value, proc, None, {}, False)

    @patch.object(direct, "ours", return_value=True)
    @patch.object(direct, "uplink", return_value=("1", "6"))
    @patch.object(direct, "run")
    @patch.object(direct, "events", return_value=["AP-ENABLED"])
    @patch("builtins.print")
    def test_client_needs_authorization(self, _, events, run, uplink, ours):
        proc = Mock()
        proc.poll.return_value = None

        def serve(port):
            run.side_effect = [INFO, "authorized: no", INFO, port]
            record = {"samples": 0}
            with (
                patch.object(direct.time, "monotonic", side_effect=[0, 0, 12]),
                patch.object(
                    direct.select, "select", side_effect=[([], [], []), ([1], [], [])]
                ),
                patch.object(direct.sys, "stdin") as stream,
            ):
                stream.readline.return_value = ""
                direct.serve("8", uplink.return_value, proc, None, record, False, True)
            return record

        with self.assertRaisesRegex(ValueError, "without a client"):
            serve("authenticated: yes")
        self.assertEqual(serve("authorized: yes")["join_ms"], 12000)
        events.return_value.append("AP-DISABLED")
        with self.assertRaisesRegex(ValueError, "disabled"):
            serve("authorized: yes")

    @patch.object(subprocess, "run")
    def test_direct_peer_is_the_local_group_only(self, run):
        run.return_value.stdout = INFO.encode()
        self.assertEqual(beacon.peer_address("direct"), bytes.fromhex("020000112233"))
        self.assertEqual(
            run.call_args.args[0], [direct.IW, "dev", "pos-direct", "info"]
        )
        for old, new in (
            ("P2P-GO", "managed"),
            ("2412", "5180"),
            ("POSITRON", "other"),
            ("02:", "03:"),
        ):
            run.return_value.stdout = INFO.replace(old, new).encode()
            with self.assertRaises(ValueError):
                beacon.peer_address("direct-control")

    def check_radio_runs(self, data, *, failures=()):
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        for row in data["runs"]:
            self.assertEqual(row["progress_edits"], 2)
            for cycle in (row["calibration"], row):
                self.assertTrue(cycle["alive"] and cycle["stop_confirmed"])
                self.assertTrue(cycle["translation_off"] and cycle["restored"])
                self.assertTrue(cycle["view_selection_and_mouse_preserved"])
                self.assertEqual((cycle["retries"], cycle["off"]), (0, "yes"))
            self.assertTrue(row["calibration"]["init"]["passed"])
            report = row["load"]
            self.assertTrue(load.page_ack(report["paging"]))
            self.assertTrue(load.phy_ack(report["phy"]))
            self.assertTrue(load.profile_ack(report["profile"]))
            self.assertEqual(report["profile"]["channel_1"], 0x34B)
            state, title, evidence, _ = load.outcome(row, False)
            self.assertEqual(
                state, "failed" if report["build"]["trial"] in failures else "passed"
            )
            self.assertEqual(row["card"]["state"], state.upper())
            self.assertEqual(row["card"]["now"], title.upper())
            self.assertEqual(row["card"]["evidence"], evidence.upper())
        cache = data["final_cache"]
        self.assertTrue(cache["whole_verified"] and cache["restored"])
        self.assertEqual(
            (cache["matches"], cache["sent"], cache["retries"]), (47, [], 0)
        )

    def test_direct_evidence(self):
        data = json.loads(
            (wifi_probe.RESULTS / "x86-touch/wifi-direct-physical.json").read_text()
        )
        self.check_radio_runs(data)
        owner = data["owner"]
        self.assertEqual((owner["ready_mhz"], owner["uplink_mhz"]), (2412, 5180))
        self.assertEqual(owner["first_attempt"]["active_ms"], 0)
        self.assertTrue(owner["predator"]["was_station"])
        self.assertGreater(owner["predator"]["active_ms"], 300000)
        client = owner["client"]
        self.assertTrue(client["authorized"])
        self.assertIn("AP-STA-CONNECTED", client["events"])
        self.assertLess(client["join_ms"], client["active_ms"])
        for tag in ("first_attempt", "predator", "client"):
            rec = owner[tag]
            self.assertTrue(
                rec["clean"] and rec["uplink_continuous"] and rec["uplink_after"]
            )
        rows = data["runs"]
        self.assertEqual(
            [r["mode"] for r in rows], ["direct", "direct-control", "direct"]
        )
        self.assertEqual([r["load"]["beacon"]["matched"] for r in rows], [1, 0, 3])
        for row in rows:
            report = row["load"]
            self.assertEqual(
                report["build"]["template_header_sha256"], beacon.DIRECT_TEMPLATE
            )
            self.assertTrue(beacon.passed(report["beacon"], row["mode"]))
            self.assertFalse(
                beacon.passed(report["beacon"] | {"same_group": False}, row["mode"])
            )

    def test_station_evidence(self):
        data = json.loads(
            (wifi_probe.RESULTS / "x86-touch/wifi-station-physical.json").read_text()
        )
        self.check_radio_runs(data)
        self.assertEqual(len(data["runs"]), 2)
        for row in data["runs"]:
            self.assertEqual(row["mode"], "station")
            report = row["load"]
            self.assertEqual(report["build"]["header_sha256"], load.STATION_SHA)
            result = report["station"]
            self.assertTrue(load.station_ack(result) and result["passed"])
            for field in ("sent", "replies", "stage", "bound", "unbound"):
                self.assertFalse(load.station_ack(result | {field: 0}))
            for field in ("error", "faults", "cause", "lmac_error", "umac_error"):
                self.assertFalse(load.station_ack(result | {field: 1 << 25}))

    def test_empty_queue_evidence(self):
        data = json.loads(
            (wifi_probe.RESULTS / "x86-touch/wifi-aux-physical.json").read_text()
        )
        self.check_radio_runs(data, failures=(48, 49))
        runs = data["runs"]
        self.assertEqual([r["load"]["build"]["trial"] for r in runs], [48, 49, 50, 50])
        bad, strict = [r["load"]["aux"] for r in runs[:2]]
        self.assertEqual((bad["sent"], bad["replies"], bad["error"]), (4, 3, 5))
        self.assertTrue(bad["cause"] & (1 << 25))
        self.assertEqual((bad["lmac_error"], bad["umac_error"]), (0x219F, 0x20000070))
        self.assertEqual(
            (strict["sent"], strict["replies"], strict["error"]), (5, 4, 9)
        )
        self.assertEqual(strict["disable_echo"], 0x01080100)
        self.assertFalse(strict["cause"] & 0x22000000)
        for row in runs[2:]:
            self.assertEqual(row["mode"], "aux")
            report = row["load"]
            self.assertEqual(report["build"]["header_sha256"], load.AUX_SHA)
            result = report["aux"]
            self.assertTrue(load.aux_ack(result) and result["passed"])
            for field in (
                "sent",
                "replies",
                "stage",
                "added",
                "enabled",
                "enable_echo",
                "disable_echo",
                "remove_bytes",
            ):
                self.assertFalse(load.aux_ack(result | {field: 0}))
            for field in ("initial", "disabled", "read", "write"):
                self.assertFalse(load.aux_ack(result | {field: 8}))
            for field in ("error", "faults", "cause", "lmac_error", "umac_error"):
                self.assertFalse(load.aux_ack(result | {field: 1 << 25}))
