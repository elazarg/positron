"""ThinkPad group lifetime, protected client and Predator station checks."""

import json
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from bench import wifi_beacon as beacon
from bench import wifi_direct as direct
from bench import wifi_join as join
from bench import wifi_load as load
from bench import wifi_pair as pair
from bench import wifi_probe
from tools import live_x86, touch_observer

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

    def test_end_pairing_even_on_owner_error(self):
        args = SimpleNamespace(session=True, forget=False)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(direct, "NET", Path(tmp)),
            patch.object(
                pair, "run", AsyncMock(side_effect=["invitation", None])
            ) as run,
            patch.object(pair, "own", side_effect=ValueError("group failed")) as owner,
        ):
            with self.assertRaisesRegex(ValueError, "group failed"):
                pair.main(args)
            self.assertTrue(args.forget)
            owner.assert_called_once_with("invitation")
            self.assertEqual(run.await_count, 2)
            args.forget = False
            (Path(tmp) / direct.GROUP).mkdir()
            with self.assertRaisesRegex(ValueError, "already running"):
                pair.main(args)
            self.assertEqual(run.await_count, 2)

    def test_paired_ticket_is_separate_from_client_invitation(self):
        ticket = "abcdef01 " + "ac" * 32 + "\n"
        cfg = direct.configuration(ticket, paired=True)
        self.assertIn("psk=" + "ac" * 32 + "\n", cfg)
        with self.assertRaises(ValueError):
            direct.configuration(ticket)
        for bad in (
            None,
            "",
            ticket[:-1],
            ticket + "x",
            ticket.replace("c", "z"),
            ticket[:41] + "\n",
        ):
            with self.assertRaisesRegex(ValueError, "Invalid paired group"):
                direct.configuration(bad, paired=True)

    def test_pairing_template(self):
        header = live_x86.HEADER
        body = b"test" + pair.MARKER
        raw = header.pack(b"TEST", 61, len(body), 0, 0, sha256(body).digest()) + body
        with self.assertRaises(ValueError):
            pair.bind(raw, bytes(56))
        with patch.object(pair, "TEMPLATE", sha256(raw[: header.size]).hexdigest()):
            bound = pair.bind(raw, bytes(56))
            self.assertEqual(bound[-56:], bytes(56))
            self.assertEqual(
                header.unpack_from(bound)[-1], sha256(bound[header.size :]).digest()
            )
            for invalid, offer in ((raw[:-1], bytes(56)), (raw, bytes(55))):
                with self.assertRaises(ValueError):
                    pair.bind(invalid, offer)

    @patch.object(direct, "run")
    def test_only_authorize_current_station(self, run):
        run.return_value = (
            "Station 02:00:00:00:00:01 (on pos-direct)\n  authorized: no\n"
            "Station 02:00:00:00:00:02 (on pos-direct)\n  authorized: yes\n"
        )
        self.assertFalse(join.authorized(bytes(6)))
        self.assertFalse(join.authorized(bytes.fromhex("020000000001")))
        self.assertTrue(join.authorized(bytes.fromhex("020000000002")))
        run.assert_called_with(direct.IW, "dev", direct.GROUP, "station", "dump")
        run.side_effect = PermissionError()
        self.assertIsNone(join.authorized(bytes(6)))

    def test_only_report_known_events_and_authorization(self):
        with tempfile.TemporaryFile() as log:
            log.write(b"AP-ENABLED\nprivate values\nAP-STA-CONNECTED private\n")
            log.flush()
            self.assertEqual(direct.events(log), ["AP-ENABLED", "AP-STA-CONNECTED"])
        self.assertFalse(direct.authorized("authenticated: yes\n authorized: no"))
        self.assertTrue(direct.authorized("Station\n  authorized:\tyes\n"))
        self.assertFalse(direct.authorized("unauthorized: yes"))
        sample = (
            "Station private\n authenticated: yes\n associated: yes\n authorized: no\n"
        )
        self.assertEqual(
            direct.port_counts(sample * 2 + "unauthorized: yes"),
            {"authenticated": 2, "associated": 2, "authorized": 0},
        )

    @patch.object(direct, "run")
    def test_local_group_invitation(self, run):
        info = INFO + "    ifindex 8\n"
        allowed = "* 2412 MHz [1] (20 dBm)"
        region = "country IL: DFS-ETSI"
        run.side_effect = [info, allowed, region]
        peer = join.group()
        self.assertEqual(
            peer, (bytes.fromhex("020000112233"), b"DIRECT-12345678-POSITRON", 8)
        )
        for field, old, new in (
            (0, "P2P-GO", "managed"),
            (0, "2412", "5180"),
            (0, "20 MHz", "40 MHz"),
            (0, "POSITRON", "other"),
            (0, "02:", "01:"),
            (0, "ifindex", "unknown"),
            (1, "dBm)", "dBm) (no IR)"),
            (2, "IL", "00"),
        ):
            fields = [info, allowed, region]
            fields[field] = fields[field].replace(old, new)
            run.side_effect = fields
            with self.assertRaises(ValueError):
                join.group()

        header = live_x86.HEADER
        code = b"test" + join.MARKER
        raw = (
            header.pack(b"TEST", join.VERSION, len(code), 0, 0, sha256(code).digest())
            + code
        )
        with self.assertRaises(ValueError):
            join.bind(raw, peer, "associate")
        digest = sha256(raw[: header.size]).hexdigest()
        with patch.multiple(join, TEMPLATE=digest, WPA_TEMPLATE=digest):
            with self.assertRaises(ValueError):
                join.bind(raw[:-1], peer, "associate")
            for mode in join.MODES:
                guest, address = join.bind(raw, None, mode)
                self.assertIsNone(address)
                self.assertEqual(guest[-40:], bytes(40))
                bound, address = join.bind(raw, peer, mode)
                self.assertEqual(bound[-30:-24], address)
                self.assertEqual(
                    bound[-40:-30],
                    bytes([1, mode == "associate-control", 0, 0]) + peer[0],
                )
                self.assertEqual(bound[-30], 2)
                self.assertEqual(bound[-24:], peer[1])
                self.assertEqual(
                    header.unpack_from(bound)[-1], sha256(bound[header.size :]).digest()
                )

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
    def test_session_spans_ten_minutes_and_ends_with_operator(
        self, _, events, run, uplink, ours
    ):
        proc = Mock()
        proc.poll.return_value = None
        for stop in ("stop\n", ""):
            run.side_effect = [INFO, "associated: no", INFO, "associated: yes"]
            record = {"samples": 0}
            with (
                patch.object(direct.time, "monotonic", side_effect=[0, 0, 601]),
                patch.object(
                    direct.select, "select", side_effect=[([], [], []), ([1], [], [])]
                ),
                patch.object(direct.sys, "stdin") as stream,
            ):
                stream.readline.return_value = stop
                direct.serve(
                    "8", uplink.return_value, proc, None, record, False, session=True
                )
                stream.readline.assert_called_once()
            self.assertEqual(record["active_ms"], 601000)
            self.assertEqual(
                [p["counts"]["associated"] for p in record["ports"]], [0, 1]
            )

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
            version = report["build"]["trial"]
            failed = version in failures or (version, row["mode"]) in failures
            self.assertEqual(state, "failed" if failed else "passed")
            self.assertEqual(row["card"]["state"], state.upper())
            if row["mode"] == "associate" and (version < 58 or version == 59):
                # Earlier runs used a generic failure card.
                title, evidence = "Association test", "Offline"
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

    def test_enrollment_and_interrupted_calibration(self):
        root = wifi_probe.RESULTS / "x86-touch"
        guest = json.loads((root / "wifi-boot-guests.json").read_text())
        self.assertEqual([r["platform"] for r in guest["enrollment"]], ["kvm", "tcg"])
        self.assertEqual([r["platform"] for r in guest["forget"]], ["kvm", "tcg"])
        for row in guest["enrollment"] + guest["forget"]:
            self.assertEqual(row["status"], 0)
            self.assertTrue(row["restored"] and row["screen_checked"])
            self.assertEqual(row["build"]["template_header_sha256"], pair.TEMPLATE)
        for row in guest["runs"]:
            if row["mode"] == "authorize":
                # The original receiver rehearsal predates RSNXE support.
                self.assertEqual(row["station_build"]["trial"], 64)
                self.assertEqual(
                    row["station_build"]["template_header_sha256"],
                    "2235e8f8b72c703e3fb2f2b3c3689cc8685824bc102dc343d0632042eb8934db",
                )
                self.assertEqual(
                    row["calibration_build"]["header_sha256"], load.LOCAL_STOP_SHA
                )

        data = json.loads((root / "wifi-wpa-physical.json").read_text())
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        enrollment = data["enrollment"]
        self.assertTrue(enrollment["restored"])
        self.assertEqual((enrollment["status"], enrollment["retries"]), (1, 0))
        self.assertEqual(enrollment["build"]["template_header_sha256"], pair.TEMPLATE)
        owner = data["owner"]
        self.assertTrue(
            owner["clean"] and owner["uplink_continuous"] and owner["uplink_after"]
        )
        self.assertEqual(owner["ports"], [{"ms": 0, "counts": direct.port_counts("")}])
        trial = data["attempt"]
        self.assertTrue(
            trial["unfinished"] and trial["command_passed"] and trial["handoff"]
        )
        self.assertEqual(
            (trial["requested"], trial["mode"]), ("authorize", "calibrate")
        )
        self.assertEqual([r["stage"] for r in trial["init"]["steps"]], [2, 3, 4, 5])
        self.assertNotIn("stop", trial["init"])
        self.assertFalse(
            trial["runtime_started"]
            or trial["stop_confirmed"]
            or trial["translation_off_confirmed"]
        )
        self.assertEqual(trial["card"]["state"], "RUNNING")
        cleanup = data["cleanup"]
        self.assertTrue(
            cleanup["local_interface_removed"] and cleanup["owner_directory_removed"]
        )
        self.assertFalse(cleanup["forget_confirmed"])

    def test_predator_and_owner_authorization(self):
        data = json.loads(
            (
                wifi_probe.RESULTS / "x86-touch/wifi-authorization-physical.json"
            ).read_text()
        )
        self.check_radio_runs(data, failures={64, 65})
        self.assertEqual(data["enrollment"]["status"], 1)
        self.assertEqual(data["erasure"]["status"], 2)
        for result in (data["enrollment"], data["erasure"]):
            self.assertTrue(result["restored"])
            self.assertEqual(result["build"]["template_header_sha256"], pair.TEMPLATE)
        self.assertEqual(
            data["reconnected"]["version"]["digest"], touch_observer.GEN13_SHA
        )
        self.assertEqual(data["reconnected"]["version"]["generation"], 13)
        owner = data["owner"]
        self.assertTrue(
            owner["clean"] and owner["uplink_after"] and owner["uplink_continuous"]
        )
        self.assertEqual(owner["ready_mhz"], 2412)
        self.assertIn("AP-STA-CONNECTED", owner["events"])
        self.assertEqual(
            [p["counts"]["authorized"] for p in owner["ports"]], [0, 0, 0, 0, 0, 1, 2]
        )
        self.assertTrue(data["cleanup"]["interface_removed"])
        self.assertTrue(data["cleanup"]["temporary_directory_removed"])
        runs = data["runs"]
        self.assertEqual(
            [r["load"]["build"]["trial"] for r in runs], [60, 64, 65, 66, 66]
        )
        for row in runs:
            init = row["calibration"]["init"]
            self.assertEqual(
                (init["version"], init["last_page"], init["stopped"]), (63, 28, 1)
            )
            self.assertEqual(
                (init["records"], init["stored"], init["faults"]), (11, 24748, 0)
            )
            item = row["load"]["join"]
            self.assertEqual(join.passed(item, row["mode"]), item["passed"])
            if "wpa" in item:
                self.assertEqual(item["wpa"]["cleared"], 1)
                self.assertTrue(item["wpa"]["mic"] and item["wpa"]["wrapped"])
        self.assertEqual(runs[0]["load"]["join"]["tx"], 0)
        for row, error in zip(runs[1:3], (7, 15), strict=True):
            item = row["load"]["join"]
            self.assertEqual((item["error"], item["wpa"]["error"]), (18, error))
            self.assertFalse(
                item["authorized"] or item["wpa"]["third"] or item["wpa"]["fourth"]
            )
        for row in runs[3:]:
            item = row["load"]["join"]
            self.assertTrue(item["passed"] and item["authorized"])
            self.assertEqual(
                row["load"]["build"]["template_header_sha256"], join.WPA_TEMPLATE
            )
        self.assertEqual(
            {(g["platform"], g["station_build"]["trial"]) for g in data["guests"]},
            {(a, v) for a in ("kvm", "tcg") for v in (65, 66)},
        )
        for g in data["guests"]:
            self.assertTrue(
                g["screen_checked"] and g["restored"] and g["first_restored"]
            )
            self.assertTrue(g["translation_off"] and g["first_translation_off"])
            self.assertFalse(g["alive"] or g["retries"])
            if g["station_build"]["trial"] == join.WPA_VERSION:
                self.assertEqual(
                    g["station_build"]["template_header_sha256"], join.WPA_TEMPLATE
                )

    def test_wpa_requires_both_peers(self):
        path = wifi_probe.RESULTS / "x86-touch/wifi-authorization-physical.json"
        station = json.loads(path.read_text())["runs"][-1]["load"]["join"]
        radio = station["wpa"]
        flags = (
            "ready",
            "data_seen",
            "first",
            "second",
            "third",
            "fourth",
            "mic",
            "wrapped",
            "pair_status",
            "group_status",
            "cleared",
        )
        self.assertTrue(join.passed(station, "authorize"))
        for field in flags + ("reply_bytes", "error", "wait"):
            self.assertFalse(
                join.passed(
                    station | {"wpa": radio | {field: int(not radio[field])}},
                    "authorize",
                ),
                field,
            )
        for field in (
            "eapol",
            "authorized",
            "same_group",
            "tx_done",
            "rd",
            "wr",
            "aid",
        ):
            self.assertFalse(join.passed(station | {field: 0}, "authorize"), field)
        self.assertFalse(join.passed(station | {"authorized": None}, "authorize"))
        self.assertEqual(
            join.outcome(station | {"passed": False}, "authorize")[0], "unknown"
        )
        self.assertEqual(
            join.outcome(station | {"passed": True}, "authorize")[1:3],
            ("WPA2 authorized", "Trial ended. Offline"),
        )

    def test_association_evidence(self):
        data = json.loads(
            (
                wifi_probe.RESULTS / "x86-touch/wifi-association-physical.json"
            ).read_text()
        )
        self.check_radio_runs(
            data,
            failures={51, 58, (59, "associate")}
            | {(n, "associate") for n in range(52, 58)},
        )
        self.assertEqual(len(data["owners"]), 2)
        for owner in data["owners"]:
            self.assertTrue(
                owner["clean"] and owner["uplink_continuous"] and owner["uplink_after"]
            )
            self.assertEqual(owner["events"], ["AP-ENABLED"])
            self.assertEqual(
                owner["ports"][0], {"ms": 0, "counts": direct.port_counts("")}
            )
            self.assertEqual(owner["ports"][-1]["counts"], direct.port_counts(""))
        short, session = data["owners"]
        self.assertEqual(len(short["ports"]), 1)
        self.assertGreater(session["active_ms"], 600000)
        self.assertEqual(
            [p["counts"] for p in session["ports"][1::2]],
            [{"authenticated": 1, "associated": 1, "authorized": 0}] * 2,
        )
        rows = data["runs"]
        self.assertEqual(
            [r["load"]["build"]["trial"] for r in rows],
            [51, 52, 52, 53, 53, 54, 55, 55, 56, 57, 58, 59, 59, 60, 60],
        )
        self.assertEqual(rows[0]["load"]["join"]["replies"], 8)
        for row in rows[1:]:
            result = row["load"]["join"]
            self.assertTrue(result["same_group"])
            self.assertEqual(
                (result["replies"], result["matched"], result["started"]), (9, 1, 1)
            )
            if row["mode"] == "associate-control":
                self.assertEqual((result["tx"], result["rd"], result["wr"]), (0, 0, 0))
                if row["load"]["build"]["trial"] == 58:
                    self.assertEqual(
                        (result["idle_us"], result["lmac"], result["scratch"]),
                        (199562, 0x34, 0),
                    )
                    self.assertFalse(result["passed"])
                else:
                    self.assertTrue(result["passed"])
                continue
            if row["load"]["build"]["trial"] == join.VERSION:
                self.assertTrue(result["passed"] and join.passed(result, row["mode"]))
                self.assertEqual(
                    (result["tx_done"], result["assoc"], result["aid"]), (2, 1, 1)
                )
                self.assertEqual(result["eapol"], 0)
                continue
            if row["load"]["build"]["trial"] == 59:
                self.assertFalse(result["passed"])
                self.assertEqual(
                    (result["tx_done"], result["tx_status"], result["scratch"]),
                    (1, 0x83, 2),
                )
                self.assertEqual(
                    (result["rd"], result["wr"], result["lmac"]), (1, 1, 0)
                )
                continue
            self.assertFalse(join.passed(result, row["mode"]) or result["passed"])
            self.assertEqual((result["tx"], result["rd"], result["wr"]), (1, 0, 1))
            self.assertEqual(
                (result["auth"], result["assoc"], result["tx_done"]), (0, 0, 0)
            )
            self.assertEqual((result["lmac"], result["umac"]), (0x34, 0x20000070))
            self.assertTrue(result["cause"] & (1 << 25))
            self.assertEqual(result["faults"], 0)
            if "at_us" in result:
                self.assertEqual((result["scratch"], result["dma_error"]), (1, 0))
                self.assertLess(abs(200000 - result["at_us"]), 5000)
        for row in rows[-2:]:
            self.assertEqual(
                row["load"]["build"]["template_header_sha256"], join.TEMPLATE
            )
        control = rows[11]["load"]["join"]
        self.assertTrue(join.passed(control, "associate-control"))
        self.assertFalse(
            join.passed(control | {"idle_us": 249999}, "associate-control")
        )
        # Start from the idle control and change one field at a time.
        ok = control | {
            "stage": 5,
            "control": 0,
            "tx": 2,
            "tx_done": 2,
            "rd": 2,
            "wr": 2,
            "tx_length": 44,
            "tx_status": 1,
            "auth": 1,
            "assoc": 1,
            "aid": 1,
            "idle_us": 0,
        }
        self.assertTrue(join.passed(ok, "associate"))
        for field in (
            "tx_done",
            "matched",
            "same_group",
            "power",
            "started",
            "assoc",
            "auth",
            "aid",
            "tx_length",
            "tx_status",
        ):
            self.assertFalse(join.passed(ok | {field: 0}, "associate"))
        for field in (
            "faults",
            "dma_error",
            "ended",
            "lmac",
            "umac",
            "error",
            "control",
        ):
            self.assertFalse(join.passed(ok | {field: 1}, "associate"))
        self.assertFalse(join.passed(ok | {"aid": 2008}, "associate"))
