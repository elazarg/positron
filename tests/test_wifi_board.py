"""Offline regression checks for the Wi-Fi bring-up trials."""

import json
import os
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import wifi_alive, wifi_beacon, wifi_probe
from bench import wifi_board as board
from bench import wifi_cache as cache
from bench import wifi_dma as dma
from bench import wifi_group as group
from bench import wifi_guard as guard
from bench import wifi_inspect as inspect
from bench import wifi_load as load
from bench import wifi_modes as modes
from bench import wifi_plan as plan
from bench import wifi_programs as programs
from bench import wifi_reports as reports
from bench import wifi_units as units
from bench import wifi_wake as wake
from bench import wifi_yield as retire
from harness import x86_ble as ble
from harness.cockpit import render
from tools import build_x86, touch_observer, x86_radio

# Physical evidence and its paired guest runs were taken at b21f36b.
WAKE_21 = "a5c397c98ab2ce89588a72a548c4acffd56582176b491918777f6b4d5461e323"
YIELD_22 = "08e82c7f99d1333ff3a2266441920af7c2ebfe0bbcbd238a062a562b35598f73"
LOAD_24 = "5bf1d92e9c5562657dabc77dd6c9c53451dbe88b923f72b11b3ca0f664a7f170"


class Wifi(unittest.TestCase):
    def test_update_size_is_not_an_action_size(self):
        key = bytes(16)
        self.assertEqual(len(ble.encode(key, 1, ble.PAD_UPDATE, data=bytes(512))), 535)
        for op, n in ((12, 129), (13, 513)):
            with self.assertRaises(ValueError):
                ble.encode(key, 1, op, data=bytes(n))

    def test_size_exception_is_limited_to_wifi(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            code = tmp / "large.c"
            code.write_text("int item;\n" * 401)
            with self.assertRaisesRegex(ValueError, "Oversize dashboard trial"):
                board.compile_trial(tmp, code, 14, dashboard_generation=13)
            with self.assertRaisesRegex(ValueError, "Wrong receiver"):
                board.compile_trial(
                    tmp, code, 14, dashboard_generation=13, wifi_receiver="unknown"
                )
            with self.assertRaisesRegex(ValueError, "Wrong boot dashboard"):
                board.compile_trial(
                    tmp,
                    code,
                    14,
                    dashboard_generation=12,
                    wifi_receiver=touch_observer.BOOT_SOURCE,
                )

    def test_unsigned_input_rejected_before_build(self):
        with self.assertRaisesRegex(ValueError, "Unexpected firmware"):
            cache.releases(None, None, bytes(cache.SIZE))

    @unittest.skipUnless(
        platform.machine() == "x86_64" and shutil.which("cc"), "needs x86-64 cc"
    )
    def test_native_checks(self):
        with tempfile.TemporaryDirectory() as d:
            for source in (
                "wifi_board.c",
                "wifi_cache.c",
                "wifi_retire.c",
                "wifi_units.c",
                "wifi_yield.c",
                "wifi_load.c",
                "wifi_command.c",
                "wifi_runtime.c",
                "wifi_paging.c",
                "wifi_phy.c",
                "wifi_profile.c",
                "wifi_beacon.c",
                "wifi_direct.c",
                "wifi_station.c",
                "wifi_aux.c",
                "wifi_join.c",
                "wifi_pair.c",
                "wifi_wpa.c",
                "wifi_message.c",
                "wifi_transfer.c",
                "wifi_transfer_24.c",
                "wifi_window.c",
                "wifi_linked.c",
                "wifi_service.c",
                "wifi_init.c",
                "wifi_local_stop.c",
                "wifi_inspect.c",
                "wifi_off.c",
            ):
                exe = Path(d) / "test"
                subprocess.run(
                    [
                        "cc",
                        "-O2",
                        "-I",
                        build_x86.SOURCE,
                        Path(__file__).with_name("native") / source,
                        "-o",
                        exe,
                    ],
                    check=True,
                )
                subprocess.run([exe], check=True, timeout=5)

    def test_group_identity_and_frequency(self):
        name = "p2p-" + group.STATION + "-0"
        raw = f"""phy#0
 Interface {name}
  ifindex 4
  type P2P-GO
  channel 1 (2412 MHz), width: 20 MHz
 Unnamed/non-netdev interface
  type P2P-device
 Interface {group.STATION}
  ifindex 2
  type managed
  channel 36 (5180 MHz)
"""
        groups = group.groups(raw)
        self.assertEqual(groups, {name: (4, 2412)})
        self.assertEqual(group.owner(groups, set()), (name, 4))
        for other, existing in (
            (groups, {name}),
            ({"p2p-foreign-0": (4, None)}, set()),
            ({**groups, "extra": (5, None)}, set()),
        ):
            self.assertIsNone(group.owner(other, existing))
        self.assertEqual(
            group.groups(raw.replace("channel 1 (2412 MHz)", ""))[name], (4, None)
        )

    def test_cleanup_excludes_replaced_or_live_interfaces(self):
        name = "p2p-" + group.STATION + "-0"
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(group, "NET", Path(d)),
            patch.object(group.time, "sleep"),
            patch.object(group, "cli") as cli,
            patch.object(group, "run") as run,
        ):
            dev = Path(d) / name
            dev.mkdir()
            (dev / "operstate").write_text("down")
            (dev / "ifindex").write_text("4")
            for current in ((5, None), (4, 2412), (4, None)):
                with patch.object(group, "snapshot", return_value={name: current}):
                    self.assertFalse(group.cleanup("test", (name, 4), set()))
                if current[0] != 4:
                    cli.assert_not_called()
                if current != (4, None):
                    run.assert_not_called()
            run.assert_called_once_with(group.IW, "dev", name, "del")

    def test_physical_resume(self):
        def read(name):
            return json.loads(
                (touch_observer.MANIFEST.parent / f"wifi-{name}.json").read_bytes()
            )

        seen = read("board-physical")["survey"]
        self.assertTrue(seen["sampled"] and seen["translation"] == 1)
        self.assertEqual(seen["wifi"], seen["usb"])
        self.assertGreaterEqual(seen["staging_bytes"], cache.SIZE)
        first = read("cache-first")
        rest = read("cache-physical")
        verify = read("cache-verify")
        self.assertEqual(first["matches"], rest["initial_matches"])
        self.assertEqual(first["sent"] + rest["sent"], list(range(cache.PARTS)))
        self.assertTrue(rest["whole_verified"] and verify["whole_verified"])
        self.assertFalse(verify["sent"])
        for row in (first, rest, verify):
            self.assertEqual(row["build"]["header_sha256"], cache.HEADER_SHA)
            self.assertEqual(row["sha256"], cache.wifi_probe.PREDATOR[1])
            self.assertTrue(row["restored"] and not row["nic_access"])

    def test_physical_unit_survey(self):
        def read(name):
            return json.loads(
                (touch_observer.MANIFEST.parent / f"{name}.json").read_bytes()
            )

        report = read("wifi-units-physical")
        self.assertEqual(report["platform"], "physical")
        self.assertEqual(report["build"]["header_sha256"], units.HEADER_SHA)
        self.assertEqual(report["build"], read("wifi-units-kvm")["build"])
        self.assertTrue(report["matches_inventory"] and report["all_placed"])
        survey = report["survey"]
        inventory = read("inventory-physical")["inventory"]
        self.assertEqual(survey["buses"], inventory["buses"])
        self.assertEqual(survey["functions"].keys(), inventory["functions"].keys())
        graphics, shared = survey["units"]
        self.assertEqual(graphics["functions"], ["00:02.0"])
        self.assertTrue(shared["include_all"])
        self.assertCountEqual(
            shared["functions"], inventory["functions"].keys() - {"00:02.0"}
        )
        for address, prior in inventory["functions"].items():
            row = survey["functions"][address]
            self.assertEqual((row["id"], row["class"]), (prior["id"], prior["class"]))
            self.assertEqual(row["unit"], 1 if address == "00:02.0" else 2)
        self.assertFalse(survey["unplaced"] or survey["conflicting"])
        self.assertFalse(survey["unknown_scopes"] or survey["unresolved_unit_scopes"])
        self.assertEqual(
            [
                (r["pages"], r["functions"], r["unresolved"])
                for r in survey["reserved_regions"]
            ],
            [(32, ["00:14.0"], 0), (18432, ["00:02.0"], 0)],
        )
        for unit in (graphics, shared):
            self.assertTrue(unit["registers_read"] and unit["queued_invalidation"])
            self.assertTrue(unit["drain_reads"] and unit["drain_writes"])
            self.assertFalse(unit["translation"] or unit["queued_invalidation_enabled"])
            self.assertEqual(unit["register_invalidation_offset"], 0x500)
        self.assertFalse(graphics["page_selective"])
        self.assertTrue(shared["page_selective"])

        self.assertTrue(
            report["restored"] and report["view_selection_and_mouse_preserved"]
        )
        self.assertEqual(report["retries"], 0)
        self.assertEqual(
            read("wifi-units-reconnect"),
            dict(
                read("physical12")["revision"],
                source=report["build"]["receiver"],
                retries=0,
            ),
        )

    def test_physical_translation(self):
        def read(name):
            return json.loads(
                (touch_observer.MANIFEST.parent / f"{name}.json").read_bytes()
            )

        shared = read("wifi-units-physical")["survey"]["units"][1]
        cycle, kept = read("wifi-guard-physical"), read("wifi-guard-keep")
        for report in (cycle, kept):
            self.assertEqual(report["platform"], "physical")
            self.assertEqual(report["build"]["header_sha256"], guard.HEADER_SHA)
            self.assertEqual(report["build"], read("wifi-guard-kvm")["build"])
            unit = report["unit"]
            self.assertEqual((unit["board"], unit["version"]), (1, 16))
            self.assertEqual(
                (unit["cap"], unit["ecap"]), (shared["cap"], shared["ecap"])
            )
            self.assertEqual((unit["fault"], unit["faults"]), (0, 0))
            self.assertEqual((unit["control"], unit["protect"]), ("80000000", "0" * 8))
            self.assertEqual(report["reads_while_translating"], guard.WATCH + 1)
            self.assertTrue(
                report["restored"] and report["view_selection_and_mouse_preserved"]
            )
            self.assertEqual(report["retries"], 0)
        # The first run found everything off and put translation back.
        unit = cycle["unit"]
        self.assertEqual((unit["stage"], unit["enabled"], unit["off"]), (6, 0, 1))
        self.assertEqual(unit["status"], "0" * 8)
        self.assertFalse(cycle["left_enabled"])
        # The second found only the first run's root pointer and left it on.
        unit = kept["unit"]
        self.assertEqual((unit["stage"], unit["enabled"], unit["off"]), (5, 1, 0))
        self.assertEqual(unit["status"], "40000000")
        self.assertTrue(kept["left_enabled"])
        self.assertEqual(
            read("wifi-guard-reconnect"),
            dict(
                read("physical12")["revision"],
                source=kept["build"]["receiver"],
                retries=0,
            ),
        )

    def test_physical_retirement(self):
        def read(name):
            return json.loads(
                (touch_observer.MANIFEST.parent / f"{name}.json").read_bytes()
            )

        def common(report, header, guest):
            self.assertEqual(report["platform"], "physical")
            self.assertEqual(report["build"]["header_sha256"], header)
            self.assertEqual(report["build"], read(guest)["build"])
            self.assertLessEqual(report["build"]["handoff_lines"], 4000)
            self.assertTrue(
                report["restored"] and report["view_selection_and_mouse_preserved"]
            )
            self.assertEqual(report["retries"], 0)

        for name in ("wifi-wake-physical", "wifi-wake-repeat"):
            report = read(name)
            common(report, WAKE_21, "wifi-wake-kvm")
            radio = report["radio"]
            self.assertTrue(report["confined"] and wake.confined(radio))
            self.assertTrue(radio["translation"])
            # Only the refused read left the radio unable to confirm a stop.
            self.assertEqual(radio["stop_confirmed"], [True, False, True])
            for done in (radio["first"], radio["again"]):
                self.assertLess(done["micros"], 1000)
                self.assertEqual((done["dma"], done["fault_status"]), ("00000001", 0))
            self.assertGreaterEqual(radio["refused"]["micros"], 100000)
        expected = retire.KEPT | {"busy": 1, "stopped": 1, "stale": 1}
        for name in ("wifi-yield-physical", "wifi-yield-repeat"):
            report = read(name)
            common(report, YIELD_22, "wifi-yield-kvm")
            steps = report["steps"]
            self.assertEqual(steps["reserved"], retire.RESERVED)
            self.assertEqual(steps["kept"], expected)
            self.assertEqual(steps["reused"], expected | {"stage": 3, "late": 0})
        for name in ("wifi-wake-off", "wifi-wake-off-repeat"):
            report = read(name)
            common(report, WAKE_21, "wifi-wake-kvm")
            radio = report["radio"]
            # The retired record is no longer the radio's. Only the switch ran.
            self.assertEqual((radio["stage"], radio["off"]), (1, "yes"))
            self.assertTrue(report["turned_off"] and not radio["translation"])
        # The second cycle began from a unit with no fault left behind.
        again = read("wifi-guard-repeat")
        self.assertEqual(again["build"], read("wifi-guard-kvm")["build"])
        unit = again["unit"]
        self.assertEqual(
            (unit["stage"], unit["status"], unit["fault"], unit["faults"]),
            (5, "40000000", 0, 0),
        )
        self.assertTrue(again["left_enabled"] and again["retries"] == 0)
        self.assertEqual(
            read("wifi-yield-reconnect"),
            dict(
                read("physical12")["revision"],
                source=again["build"]["receiver"],
                retries=0,
            ),
        )

    def test_physical_alive(self):
        def read(name):
            return json.loads(
                (touch_observer.MANIFEST.parent / f"wifi-load-{name}.json").read_bytes()
            )

        def common(report, guest):
            self.assertEqual(report["platform"], "physical")
            for part, header in (("ring", programs.RING_SHA), ("load", LOAD_24)):
                build = report[part]["build"]
                self.assertEqual(build["header_sha256"], header)
                self.assertEqual(build, read(guest)[part]["build"])
                self.assertLessEqual(build["handoff_lines"], 4000)
            self.assertTrue(
                report["restored"]
                and report["translation_off"]
                and report["view_selection_and_mouse_preserved"]
            )
            self.assertEqual(report["retries"], 0)
            radio = report["ring"]["radio"]
            self.assertEqual(
                (radio["stage"], radio["step"], radio["enabled"], radio["faults"]),
                (4, 0, 1, 0),
            )
            self.assertEqual((radio["dma"], radio["active"]), ("87940000", "00010001"))
            loaded = report["load"]["loaded"]
            self.assertEqual((loaded["stage"], loaded["section"]), (4, load.SECTIONS))
            # The unit refused the radio nothing in either outcome.
            self.assertEqual(report["load"]["seen"]["fault_status"], 0)
            return report["load"]

        for name in ("physical", "repeat"):
            report = read(name)
            run = common(report, "kvm")
            self.assertTrue(report["alive"])
            self.assertNotIn("stopped", report)
            self.assertNotIn("error", run)
            seen, said = run["seen"], dict(run["seen"]["message"])
            self.assertEqual((run["polls"], seen["closed"]), (1, 2))
            self.assertEqual(reports.message(bytes.fromhex(said.pop("hex"))), said)
            self.assertEqual(
                (said["kind"], said["status"], said["bytes"], said["firmware"]),
                ("alive", "cafe", 76, "46.7e3e4b69"),
            )
            # The message and the firmware file name the same two tables.
            self.assertEqual(said, said | reports.TABLES)
            self.assertEqual(
                run["second"],
                {"bytes": 28, "command": 177, "group": 0, "sequence": "c001"},
            )
        report = read("bare")
        run = common(report, "bare-kvm")
        self.assertTrue(report["stopped"] and not report["alive"])
        self.assertEqual((run["polls"], run["seen"]["closed"]), (load.POLLS, 0))
        self.assertNotIn("message", run["seen"])
        error = run["error"]
        self.assertEqual(
            {name: error[name]["error_id"] for name in reports.STOPPED}, reports.STOPPED
        )
        # Both processors ran this firmware and took the buffers offered.
        self.assertEqual(
            (error["umac"]["umac_major"], error["umac"]["umac_minor"]),
            ("0000002e", "7e3e4b69"),
        )
        self.assertEqual(
            (error["ring"]["free_read"], error["ring"]["used_write"]),
            ("00000008", "00000000"),
        )
        self.assertEqual(int(error["scheduler"], 16) & (1 << 18 | 1), 0)
        for accel in ("kvm", "tcg"):
            for name in (accel, f"bare-{accel}"):
                row = read(name)
                # A guest has no radio. Neither program does anything.
                self.assertEqual(row["ring"]["radio"]["stage"], 0)
                self.assertEqual(row["load"]["loaded"]["stage"], 0)
                self.assertEqual(set(row["load"]) & {"seen", "error", "second"}, set())
                self.assertFalse(row["alive"] or row.get("stopped", False))
                self.assertTrue(
                    row["restored"] and row["translation_off"] and row["screen_checked"]
                )
                self.assertEqual(row["retries"], 0)
        self.assertEqual(
            read("reconnect"),
            dict(
                json.loads(
                    (touch_observer.MANIFEST.parent / "physical12.json").read_bytes()
                )["revision"],
                source=report["ring"]["build"]["receiver"],
                retries=0,
            ),
        )

    def test_runtime_table_stops_before_paging(self):
        text = Path(load.__file__).with_name("wifi_runtime.h").read_text()
        body = text.split("section[8][3]={", 1)[1].split("};", 1)[0]
        rows = [
            tuple(int(word, 0) for word in row.split(","))
            for row in body.replace("\n", "").replace(" ", "").strip("{}").split("},{")
        ]
        try:
            image = x86_radio.checked_input(
                Path(os.environ.get("POSITRON_WIFI_FIRMWARE", "/lib/firmware")),
                *wifi_probe.PREDATOR,
            )
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("Pinned firmware not installed")
        pos, records, cpus = 88, [], []
        while pos < len(image):
            kind, size, address = struct.unpack_from("<III", image, pos)
            if kind == 19:
                if address == 0xAAAABBBB:
                    break
                if address == 0xFFFFCCCC:
                    cpus.append(len(records))
                else:
                    records.append((pos + 12, address, size - 4))
            pos += 8 + ((size + 3) & ~3)
        self.assertEqual(
            struct.unpack_from("<5I", image, 88), (22, 12, 0, 0x0F0615DB, 0x0F02958B)
        )
        self.assertEqual((pos, cpus, len(records)), (1115296, [4], 8))
        self.assertEqual(rows, records)
        self.assertEqual(struct.unpack_from("<III", image, 128), (55, 32, 0x813A30))
        self.assertEqual(struct.unpack_from("<III", image, 953400), (54, 8, 0x8800C4))

        self.assertEqual(struct.unpack_from("<III", image, 1115284), (32, 4, 59 * 4096))
        self.assertEqual(struct.unpack_from("<III", image, 1115312), (19, 668, 0))
        self.assertEqual(
            struct.unpack_from("<III", image, 1115988), (19, 241668, 0x1000000)
        )
        # The profile command uses multi-source MCC, MPLUT and response v3.
        pos, bits, versions, channels = 88, {}, {}, set()
        while pos < len(image):
            kind, size = struct.unpack_from("<II", image, pos)
            if kind in (29, 30):
                self.assertEqual(size, 8)
                index, flags = struct.unpack_from("<II", image, pos + 8)
                bits[kind] = bits.get(kind, 0) | flags << (32 * index)
            elif kind == 31:
                channels.add(struct.unpack_from("<I", image, pos + 8)[0])
            elif kind == 48:
                for op, group_id, cmd, reply in struct.iter_unpack(
                    "<4B", image[pos + 8 : pos + 8 + size]
                ):
                    versions[group_id, op] = cmd, reply
            pos += 8 + ((size + 3) & ~3)
        self.assertTrue(bits[29] & (1 << 9))
        self.assertTrue(bits[30] & (1 << 1))
        self.assertTrue(bits[30] & (1 << 67))
        self.assertFalse(bits[30] & (1 << 89))
        self.assertEqual(channels, {52})
        self.assertEqual(versions[1, 0xC][0], 2)
        self.assertEqual(versions[1, 0xD][0], 8)
        self.assertTrue(bits[29] & (1 << 42))
        self.assertFalse(bits[29] & (1 << 58))

    def test_beacon_requires_current_link(self):
        link = b"Connected to 02:ff:00:01:23:45 (on wlp0s20f3)\n\tfreq: 5180.0\n"
        with patch.object(subprocess, "run") as run:
            run.return_value.stdout = link
            self.assertEqual(wifi_beacon.current(), bytes.fromhex("02ff00012345"))
            self.assertEqual(run.call_args.args[0], ["iw", "dev", "wlp0s20f3", "link"])
            for invalid in (
                b"Not connected.\n",
                link.replace(b"5180", b"5200"),
                link.replace(b"02:ff", b"03:ff"),
                link * 2,
            ):
                run.return_value.stdout = invalid
                with self.assertRaises(ValueError) as error:
                    wifi_beacon.current()
                self.assertNotIn(":ff:", str(error.exception))
            run.side_effect = OSError("private link status")
            with self.assertRaisesRegex(ValueError, "Cannot check"):
                wifi_beacon.current()

    def test_beacon_needs_completion_and_match(self):
        row = {
            "stage": 3,
            "complete": 1,
            "matched": 1,
            "interval": 100,
            "faults": 0,
            "error": 0,
            "cause": 0,
            "same_router": True,
            "ack": 1,
            "delivery": 15,
        }
        self.assertTrue(wifi_beacon.passed(row, "beacon"))
        self.assertFalse(wifi_beacon.passed(row, "beacon-control"))
        empty = row | {"matched": 0, "interval": 0}
        self.assertFalse(wifi_beacon.passed(empty, "beacon"))
        self.assertTrue(wifi_beacon.passed(empty, "beacon-control"))
        for key, value in (
            ("stage", 2),
            ("complete", 2),
            ("same_router", False),
            ("ack", 0),
            ("delivery", 0),
            ("delivery", 7),
            ("cause", 1 << 25),
            ("cause", 1 << 29),
            ("faults", 1),
            ("error", 7),
        ):
            self.assertFalse(wifi_beacon.passed(row | {key: value}, "beacon"))
            self.assertFalse(wifi_beacon.passed(empty | {key: value}, "beacon-control"))

    def test_beacon_release_only_embeds_comparison(self):
        header = wifi_beacon.live_x86.HEADER
        peer = bytes.fromhex("02ff00012345")
        salt = bytes(range(16))
        code = b"before" + wifi_beacon.MARKER + b"after"
        h = header.pack(b"POSLIVE1", 45, len(code), 0, 0, sha256(code).digest())
        with (
            patch.object(wifi_beacon, "TEMPLATE", sha256(h).hexdigest()),
            patch.object(os, "urandom", return_value=salt),
        ):
            for mode, expected in (("beacon", peer), ("beacon-control", bytes(6))):
                raw = wifi_beacon.bind(h + code, peer, mode)
                body = raw[header.size :]
                self.assertNotIn(peer, raw)
                self.assertEqual(
                    body, b"before" + salt + sha256(salt + expected).digest() + b"after"
                )
                self.assertEqual(header.unpack_from(raw)[-1], sha256(body).digest())
                self.assertEqual(raw[:24], h[:24])
            with self.assertRaisesRegex(ValueError, "layout"):
                wifi_beacon.bind(h + code[:-1], peer, "beacon")
            with self.assertRaisesRegex(ValueError, "Unknown"):
                wifi_beacon.bind(bytes(len(h)) + code, peer, "beacon")

    # Both archives precede the application message trial.
    original_modes = (
        "no-kick",
        "command",
        "settings",
        "calibrate",
        "runtime",
        "paging",
        "phy",
        "profile",
        "station",
        "aux",
        "direct-control",
        "direct",
        "associate-control",
        "associate",
        "authorize",
        "beacon-control",
        "beacon",
    )

    def test_usb_guest_rehearsals(self):
        data = json.loads(
            (wifi_probe.RESULTS / "x86-touch/wifi-boot-guests.json").read_text()
        )
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        for guest in data["cache"]:
            self.assertEqual(guest["matches"], 2)
            self.assertTrue(guest["screen_checked"] and guest["restored"])
            self.assertGreater(guest["build"]["handoff_lines"], 4000)
        self.assertEqual(
            {(row["platform"], row["mode"]) for row in data["runs"]},
            {
                (platform, mode)
                for platform in ("kvm", "tcg")
                for mode in self.original_modes
            },
        )
        self.assertEqual(data["local_stop"]["header_sha256"], programs.LOCAL_STOP_SHA)
        self.assertEqual(data["local_stop"]["trial"], 63)
        for row in data["runs"]:
            if row["mode"] in (*programs.RUNTIME, "calibrate"):
                self.assertEqual(row["calibration_trial"], data["local_stop"]["trial"])
            self.assertTrue(
                row["translation_off"] and row["restored"] and row["screen_checked"]
            )
            self.assertEqual(
                (row["probe_stage"], row["loader_stage"], row["progress_edits"]),
                (0, 0, 2),
            )
            self.assertFalse(row["alive"] or row.get("init_passed"))
            if row["mode"] in programs.RUNTIME:
                self.assertTrue(row["first_translation_off"] and row["first_restored"])

    def test_dashboard_pairing_guest_trials(self):
        path = wifi_probe.RESULTS / "x86-touch/wifi-pairing-guests.json"
        data = json.loads(path.read_text())
        self.assertEqual(data["receiver"], touch_observer.PAIRED_SOURCE)
        self.assertEqual(data["dashboard_sha256"], touch_observer.GEN13_SHA)
        self.assertEqual([a["platform"] for a in data["accelerators"]], ["kvm", "tcg"])
        for guest in data["accelerators"]:
            self.assertTrue(
                guest["all_restored"]
                and guest["all_radio_cycles_off"]
                and guest["all_screens_checked"]
            )
            self.assertFalse(
                guest["enrollment_status"]
                or guest["erase_status"]
                or guest["retries"]
                or guest["alive_count"]
            )
            self.assertEqual(guest["cache_blocks"], 2)
            expected = self.original_modes
            self.assertCountEqual([r["mode"] for r in guest["runs"]], expected)
            for row in guest["runs"]:
                self.assertEqual(row["progress_edits"], 2)
                self.assertEqual(row["cycles"], 1 + (row["mode"] in programs.RUNTIME))
                if row["mode"] in (*programs.RUNTIME, "calibrate"):
                    self.assertEqual(row["init"], 63)

    def test_local_stop_on_restarted_predator(self):
        path = wifi_probe.RESULTS / "x86-touch/wifi-restart-physical.json"
        data = json.loads(path.read_text())
        self.assertFalse(data["power_off_verified"])
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        self.assertEqual(data["dashboard_sha256"], touch_observer.GEN13_SHA)
        self.assertEqual(data["board"]["survey"]["translation"], 1)
        self.assertEqual(data["forget"]["status"], 2)
        for name, sent in (("cache", 47), ("checked-cache", 0)):
            item = data[name]
            self.assertEqual(item["sha256"], wifi_probe.PREDATOR[1])
            self.assertTrue(item["whole_verified"] and item["restored"])
            self.assertEqual(item["sent_count"], sent)
            self.assertEqual(item["initial_matches"] + sent, item["matches"])
            self.assertEqual(item["matches"], 47)
        runs = data["runs"]
        self.assertEqual(
            [r["mode"] for r in runs], ["no-kick", "command", "settings", "calibrate"]
        )
        for row in runs:
            self.assertTrue(
                row["alive"]
                and row["stop_confirmed"]
                and row["translation_off"]
                and row["restored"]
                and row["view_selection_and_mouse_preserved"]
            )
            self.assertEqual((row["retries"], row["off"]), (0, "yes"))
            self.assertEqual(
                [card["state"] for card in row["cards"]], ["RUNNING", "PASSED"]
            )
            command = row["load"]["command"]
            self.assertTrue(command["passed"])
            if row["mode"] == "no-kick":
                self.assertEqual(command["sent"], 0)
                self.assertGreaterEqual(command["elapsed_us"], 200000)
            else:
                self.assertEqual(command["nvm_version"], "00001135")
        settings, calibration = (r["init"] for r in runs[2:])
        self.assertEqual(settings["build"]["trial"], 39)
        self.assertEqual(settings["steps"][-1]["stopped"], 0)
        self.assertEqual(settings["stop"]["stopped"], 1)
        self.assertEqual(calibration["build"]["header_sha256"], programs.LOCAL_STOP_SHA)
        self.assertEqual(calibration["build"]["trial"], 63)
        self.assertTrue(calibration["passed"])
        steps = calibration["steps"]
        self.assertEqual([r["stage"] for r in steps], [2, 3, 4, 5, 6])
        self.assertEqual([r["stopped"] for r in steps], [0, 0, 0, 0, 1])
        self.assertFalse(any(r["error"] or r["faults"] for r in steps))
        stop = calibration["stop"]
        self.assertEqual(steps[-1], {k: stop[k] for k in steps[-1]})
        self.assertEqual((stop["records"], stop["stored"]), (11, 24748))

    def test_physical_usb_cycles(self):
        path = wifi_probe.RESULTS / "x86-touch/wifi-boot-physical.json"
        data = json.loads(path.read_text())
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        for label in ("cache", "cache_after_ring", "final_cache"):
            self.assertTrue(data[label]["whole_verified"])
            self.assertEqual(data[label]["sha256"], wifi_probe.PREDATOR[1])
        self.assertEqual(data["final_cache"]["sent"], [])
        runs = data["runs"]
        cycles = runs + [r["calibration"] for r in runs if "calibration" in r]
        self.assertEqual((len(runs), len(cycles)), (13, 19))
        for row in cycles:
            self.assertTrue(
                row["stop_confirmed"] and row["translation_off"] and row["restored"]
            )
            self.assertEqual(row["retries"], 0)
            self.assertTrue(
                reports.alive(row["load"]["seen"], row["mode"] in programs.RUNTIME)
            )
            self.assertEqual(row["shutdown"]["off"], "yes")
        self.assertEqual(
            sum(not r["view_selection_and_mouse_preserved"] for r in cycles), 1
        )
        self.assertEqual(runs[3]["init"]["stop"]["error"], 6)
        corrected = [
            r for r in cycles if r.get("builds", {}).get("init", {}).get("trial") == 39
        ]
        self.assertEqual(len(corrected), 4)
        self.assertEqual({row["init"]["stop"]["packed"] for row in corrected}, {0, 1})
        for row in corrected:
            stop = row["init"]["stop"]
            self.assertTrue(row["init"]["passed"])
            self.assertEqual(
                (stop["records"], stop["stored"], stop["tx_power"], stop["papd"]),
                (11, 24748, 255, 1),
            )
        for row in runs[-2:]:
            self.assertEqual(row["mode"], "phy")
            self.assertEqual(row["builds"]["load"]["header_sha256"], programs.PHY_SHA)
            self.assertEqual(
                row["calibration"]["builds"]["init"]["header_sha256"], programs.INIT_SHA
            )
            self.assertTrue(reports.page_ack(row["load"]["paging"]))
            self.assertTrue(reports.phy_ack(row["load"]["phy"]))
            self.assertEqual(row["card"]["now"], "PHY CONFIGURED")
            self.assertEqual(row["progress_edits"], 2)

    def test_current_profile_on_usb_boot(self):
        path = wifi_probe.RESULTS / "x86-touch/wifi-profile-physical.json"
        data = json.loads(path.read_text())
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        self.assertEqual(len(data["runs"]), 2)
        for row in data["runs"]:
            self.assertEqual(row["mode"], "profile")
            self.assertEqual(
                row["builds"]["load"]["header_sha256"], programs.PROFILE_SHA
            )
            self.assertTrue(row["calibration"]["init"]["passed"])
            for cycle in (row["calibration"], row):
                self.assertTrue(cycle["stop_confirmed"] and cycle["translation_off"])
                self.assertTrue(
                    cycle["restored"] and cycle["view_selection_and_mouse_preserved"]
                )
                self.assertEqual(cycle["retries"], 0)
                self.assertTrue(int(cycle["load"]["seen"]["gp"], 16) & (1 << 27))
            self.assertTrue(reports.page_ack(row["load"]["paging"]))
            self.assertTrue(reports.phy_ack(row["load"]["phy"]))
            flags = row["load"]["profile"]
            self.assertTrue(reports.profile_ack(flags))
            self.assertEqual((flags["country"], flags["source"]), (0x3030, 7))
            self.assertEqual((flags["valid_24"], flags["channel_36"]), (0x1FFF, 0xF61))
            self.assertEqual(row["progress_edits"], 2)
            state, title, evidence, _ = modes.outcome(row, False)
            self.assertEqual(state, "passed")
            self.assertEqual(row["card"]["now"], title.upper())
            self.assertEqual(row["card"]["evidence"], evidence.upper())
            for key, value in (
                ("length", 219),
                ("count", 0),
                ("faults", 1),
                ("status", 2),
                ("replies", 1),
                ("error", 6),
            ):
                self.assertFalse(reports.profile_ack(flags | {key: value}))
        cache = data["final_cache"]
        self.assertTrue(cache["whole_verified"] and cache["restored"])
        self.assertEqual((cache["matches"], cache["sent"]), (47, []))

    def test_passive_beacon_evidence(self):
        path = wifi_probe.RESULTS / "x86-touch/wifi-beacon-physical.json"
        data = json.loads(path.read_text())
        runs = data["runs"]
        self.assertEqual(data["receiver"], touch_observer.BOOT_SOURCE)
        self.assertEqual(
            [r["load"]["build"]["trial"] for r in runs], [42, 43, 44, 44, 45, 45, 45]
        )
        for row in runs:
            for cycle in (row["calibration"], row):
                self.assertTrue(cycle["alive"] and cycle["stop_confirmed"])
                self.assertTrue(cycle["translation_off"] and cycle["restored"])
                self.assertTrue(cycle["view_selection_and_mouse_preserved"])
                self.assertEqual((cycle["retries"], cycle["off"]), (0, "yes"))
            self.assertTrue(row["calibration"]["init"]["passed"])
            self.assertTrue(reports.page_ack(row["load"]["paging"]))
            self.assertTrue(reports.phy_ack(row["load"]["phy"]))
            self.assertTrue(reports.profile_ack(row["load"]["profile"]))
            self.assertEqual(row["load"]["profile"]["channel_36"], 0xF61)
            self.assertEqual(row["progress_edits"], 2)
        beacons = [r["load"]["beacon"] for r in runs]
        for row in beacons[:2]:
            self.assertTrue(row["cause"] & (1 << 25))
            self.assertEqual((row["error"], row["complete"]), (5, 0))
        self.assertEqual(beacons[1]["lmac_error"], 0x278A)
        self.assertEqual([r["matched"] for r in beacons[2:]], [0, 0, 2, 0, 2])
        for row in runs[-3:]:
            report = row["load"]["beacon"]
            self.assertEqual(
                row["load"]["build"]["template_header_sha256"], wifi_beacon.TEMPLATE
            )
            self.assertTrue(wifi_beacon.passed(report, row["mode"]))
            self.assertTrue(report["passed"])
            self.assertEqual(report["interval"], 100 if row["mode"] == "beacon" else 0)
            state, title, evidence, _ = modes.outcome(row, False)
            self.assertEqual(state, "passed")
            self.assertEqual(row["card"]["now"], title.upper())
            self.assertEqual(row["card"]["evidence"], evidence.upper())
        cache = data["final_cache"]
        self.assertTrue(cache["whole_verified"] and cache["restored"])
        self.assertEqual(
            (cache["matches"], cache["sent"], cache["retries"]), (47, [], 0)
        )

    def test_load_table_matches_firmware(self):
        text = Path(load.__file__).with_suffix(".c").read_text()
        body = text.split("section[9][3]={", 1)[1].split("};", 1)[0]
        rows = [
            tuple(int(word, 0) for word in row.split(","))
            for row in body.replace("\n", "").replace(" ", "").strip("{}").split("},{")
        ]
        digest = text.split("expected[32]={", 1)[1].split("};", 1)[0]
        name, pinned = wifi_probe.PREDATOR
        self.assertEqual(bytes(int(b, 0) for b in digest.split(",")).hex(), pinned)
        self.assertEqual(len(rows), load.SECTIONS)
        size = int(text.split("IMAGE=", 1)[1].split(" ", 1)[0])
        end = 88
        for offset, _, count in rows:
            # Records in file order, whole words, inside the verified image.
            self.assertGreaterEqual(offset, end + 12)
            self.assertEqual(count % 4, 0)
            end = offset + count
        self.assertLessEqual(end, size)
        try:
            image = x86_radio.checked_input(
                Path(os.environ.get("POSITRON_WIFI_FIRMWARE", "/lib/firmware")),
                name,
                pinned,
            )
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("Pinned firmware not installed")
        self.assertEqual(len(image), size)
        # Match the PHY channel field, station command and binding layout.
        caps = set()
        api = set()
        versions = {}
        pos = 88
        while pos < len(image):
            kind, size = struct.unpack_from("<II", image, pos)
            pos += 8
            if kind in (29, 30):
                group, mask = struct.unpack_from("<II", image, pos)
                flags = api if kind == 29 else caps
                flags.update(32 * group + i for i in range(32) if mask & (1 << i))
            if kind == 48:
                for op, group, version, _ in struct.iter_unpack(
                    "<4B", image[pos : pos + size]
                ):
                    versions[group, op] = version
            pos += (size + 3) & ~3
        self.assertIn(48, caps)
        self.assertNotIn(39, caps)
        self.assertEqual([versions[1, op] for op in (8, 0x28, 0x2B)], [2, 4, 1])
        self.assertIn(12, caps)
        self.assertIn(30, api)
        self.assertEqual([versions[1, op] for op in (0x18, 0x19, 0x1D)], [10, 2, 1])
        # wifi_init.c uses the chain mask and INIT triggers of this image.
        self.assertEqual(struct.unpack_from("<3I", image, 652), (23, 4, 0x330018))
        self.assertEqual(
            struct.unpack_from("<5I", image, 559804), (22, 12, 1, 0x1F8E51DB, 1)
        )
        actual = [
            (image.index(data, offset), dst, len(data))
            for (dst, data), (offset, _, _) in zip(
                wifi_alive.expected(image), rows, strict=True
            )
        ]
        self.assertEqual(actual, rows)
        for (_, data), (offset, _, count) in zip(
            wifi_alive.expected(image), rows, strict=True
        ):
            self.assertEqual(image[offset : offset + count], data)

    def test_startup_trace(self):
        base = touch_observer.MANIFEST.parent
        actual = json.loads((base / "wifi-plan-physical.json").read_bytes())
        guest = json.loads((base / "wifi-plan-kvm.json").read_bytes())
        self.assertEqual(guest["build"], actual["build"])
        self.assertEqual(actual["build"]["header_sha256"], plan.HEADER_SHA)
        self.assertLessEqual(actual["build"]["handoff_lines"], 4000)
        self.assertEqual(guest["trace_sha256"], actual["trace_sha256"])
        self.assertFalse(actual["simulated_pci"])
        self.assertTrue(actual["synthetic_completions"] and not actual["nic_writes"])
        self.assertEqual(
            (actual["transfers"], actual["payload_bytes"], actual["status"]),
            (138, 548520, 11),
        )

    def test_acknowledged_firmware_stop(self):
        path = touch_observer.MANIFEST.parent / "wifi-stop-physical.json"
        result = json.loads(path.read_bytes())
        self.assertTrue(result["cache"]["whole_verified"])
        self.assertEqual(len(result["runs"]), 2)
        for run in result["runs"]:
            self.assertEqual(run["load"]["build"]["header_sha256"], programs.LOAD_SHA)
            self.assertTrue(run["stop_confirmed"] and run["alive"])
            self.assertTrue(run["translation_off"] and run["restored"])
            self.assertTrue(run["view_selection_and_mouse_preserved"])
            self.assertEqual(run["load"]["seen"]["fault_status"], 0)
            self.assertEqual(run["load"]["polls"], 1)
            self.assertEqual(run["retries"], 0)
            self.assertEqual(run["progress"][-1]["wifi_card"]["state"], "PASSED")
        after = result["reconnect"]
        self.assertEqual(after["digest"], touch_observer.GEN13_SHA)
        self.assertFalse(after["trial"] or after["staged"])

    def test_first_command(self):
        path = touch_observer.MANIFEST.parent / "wifi-command-physical.json"
        result = json.loads(path.read_bytes())

        def cycle(run, mode):
            self.assertEqual((run["platform"], run["mode"]), ("physical", mode))
            for part, header in (
                ("ring", programs.QUEUE_SHA),
                ("load", programs.COMMAND_SHA),
                ("shutdown", wake.OFF_SHA),
            ):
                self.assertEqual(run[part]["build"]["header_sha256"], header)
                self.assertLessEqual(run[part]["build"]["handoff_lines"], 4000)
            self.assertTrue(run["stop_confirmed"] and run["alive"])
            self.assertTrue(run["translation_off"] and run["restored"])
            self.assertEqual((run["retries"], run["load"]["polls"]), (0, 1))
            self.assertEqual(run["load"]["seen"]["fault_status"], 0)
            self.assertEqual(run["shutdown"]["radio"]["stage"], 4)
            self.assertEqual(run["progress"][-1]["wifi_card"]["state"], "PASSED")
            sent = run["load"]["command"]
            self.assertTrue(sent["passed"] and not sent["faults"])
            self.assertNotIn("fault", sent)
            return sent

        # The first control ran while the dashboard's own state changed.
        kept = [r["view_selection_and_mouse_preserved"] for r in result["controls"]]
        self.assertEqual(kept, [False, True])
        for run in result["controls"]:
            sent = cycle(run, "no-kick")
            self.assertEqual((sent["sent"], sent["after"], sent["stage"]), (0, 2, 3))
            self.assertGreaterEqual(sent["elapsed_us"], 200000)
            self.assertEqual((sent["read"], sent["write"]), ("00000000",) * 2)
            self.assertNotIn("reply", sent)
        for run in result["commands"]:
            self.assertTrue(run["view_selection_and_mouse_preserved"])
            sent = cycle(run, "command")
            self.assertEqual((sent["sent"], sent["after"], sent["id"]), (1, 3, 3))
            self.assertLess(sent["elapsed_us"], 1000)
            self.assertEqual((sent["read"], sent["write"]), ("00000001",) * 2)
            self.assertEqual(sent["nvm_version"], "00001135")
            self.assertEqual(
                sent["reply"],
                {
                    "bytes": 20,
                    "command": 0x88,
                    "group": 1,
                    "sequence": "0000",
                    "offset": 0,
                    "size": 4,
                    "section": 1,
                    "status": 0,
                },
            )
        # Each command left one changed word in the page the radio may write.
        for look in result["command_page"]:
            seen = look["inspection"]
            self.assertEqual(look["build"]["header_sha256"], inspect.HEADER_SHA)
            self.assertEqual(
                (seen["changed"], seen["first"], seen["faults"]), (1, 12, 0)
            )
            page = bytes.fromhex(look["command_page"]["hex"])
            self.assertEqual(page[:12], inspect.REQUEST[:12])
            self.assertEqual(page[12:16], b"\x01\x00\x04\x00")
            self.assertFalse(any(page[16:]))
        for name in ("reconnect",):
            after = result[name]
            self.assertEqual(after["digest"], touch_observer.GEN13_SHA)
            self.assertFalse(after["trial"] or after["staged"] or after["retries"])

    def test_command_dashboard_after_reconnect(self):
        path = touch_observer.MANIFEST.parent / "wifi-command-physical.json"
        runs = json.loads(path.read_bytes())
        last = runs["commands"][-1]["progress"][-1]
        summary = runs["summary"]
        self.assertEqual(summary["dashboard_sha256"], touch_observer.GEN13_SHA)
        self.assertEqual(summary["effect"], "applied")
        self.assertEqual(summary["frames"], last["frames"])
        self.assertEqual(summary["edits"], last["edits"] + 1)
        self.assertTrue(summary["reconnected"])
        self.assertEqual(summary["total_retries"], 0)
        self.assertEqual(summary["wifi_card"], last["wifi_card"])
        packet = render.update(beliefs=summary["beliefs"])
        self.assertEqual(len(packet), summary["bytes"])
        self.assertLessEqual(len(packet), 128)
        self.assertIn(b"WI-FI OFFLINE", packet)
        self.assertIn(b"DMA STOP CONFIRMED", packet)

    def test_readonly_command_interruption(self):
        base = touch_observer.MANIFEST.parent
        early = json.loads((base / "wifi-command-readonly.json").read_bytes())
        control = early["control"]
        self.assertEqual(control["mode"], "no-kick")
        self.assertTrue(control["alive"] and control["stop_confirmed"])
        self.assertTrue(control["translation_off"] and control["restored"])
        self.assertEqual(control["retries"], 0)
        sent = control["load"]["command"]
        self.assertTrue(sent["passed"])
        self.assertEqual((sent["sent"], sent["after"], sent["faults"]), (0, 2, 0))
        self.assertGreaterEqual(sent["elapsed_us"], 200000)
        for part, digest in (
            (
                "ring",
                "4525c038eb2a588090c1550dccc6ed4f3463f6dfc6136ed660132343a9f9990c",
            ),
            (
                "load",
                "db68ea1f5bd614db13ec4d7d678f2a9292bccb90c7662c6e52d1631af6512ac7",
            ),
            ("shutdown", wake.OFF_SHA),
        ):
            self.assertEqual(control[part]["build"]["header_sha256"], digest)
        failed = early["interrupted"]
        self.assertEqual(failed["stdout_bytes"], 0)
        self.assertIn("Unverified shutdown", failed["error"])
        events = control["progress"] + failed["progress"]
        self.assertEqual(
            [r["wifi_card"]["state"] for r in events],
            ["RUNNING", "PASSED", "RUNNING", "UNKNOWN"],
        )
        self.assertEqual([r["edits"] for r in events], [9, 10, 11, 12])
        # Two builds read the retained record before the acknowledgement.
        later = json.loads((base / "wifi-command-physical.json").read_bytes())
        first = early["initial_inspection"]
        second = later["refused"]["inspection"]
        self.assertNotEqual(first["build"]["header_sha256"], inspect.HEADER_SHA)
        seen = first["inspection"]
        self.assertEqual(set(seen), set(inspect.FIELDS) | {"response"})
        self.assertEqual(seen, {k: second["inspection"][k] for k in seen})

    def test_refused_write_back(self):
        path = touch_observer.MANIFEST.parent / "wifi-command-physical.json"
        refused = json.loads(path.read_bytes())["refused"]
        look, cleared = refused["inspection"], refused["acknowledge"]
        seen = look["inspection"]
        for step in (look, cleared):
            self.assertEqual(step["build"]["header_sha256"], inspect.HEADER_SHA)
            self.assertLessEqual(step["build"]["handoff_lines"], 4000)
            self.assertEqual(step["retries"], 0)
            self.assertEqual(step["inspection"], seen)
        # The earlier build mapped the command page read-only.
        self.assertTrue(inspect.refused_write(seen))
        self.assertEqual(seen["writable"], "00000000011111")
        self.assertEqual((seen["page"], seen["state"]), (seen["cmd"], 4))
        self.assertEqual(
            look["fault"],
            {
                "pending": True,
                "access": "write",
                "reason": 5,
                "requester": "00a3",
                "at_command_page": True,
            },
        )
        # The reply had arrived and the refused write changed nothing.
        self.assertEqual((seen["closed"], seen["id"]), (3, 3))
        self.assertEqual(seen["response"][4], "00001135")
        self.assertEqual(
            (seen["changed"], look["command_page"]["request_intact"]), (0, True)
        )
        self.assertNotIn("acknowledged", look)
        self.assertEqual(cleared["acknowledged"], {"cleared": 1, "faults": 0})
        off = refused["shutdown"]
        self.assertEqual(off["build"]["header_sha256"], wake.OFF_SHA)
        self.assertTrue(off["turned_off"] and not off["radio"]["translation"])
        self.assertEqual((off["radio"]["stage"], off["retries"]), (4, 0))
        self.assertEqual(refused["reconnect"]["digest"], touch_observer.GEN13_SHA)

    def test_command_guests(self):
        path = touch_observer.MANIFEST.parent / "wifi-command-guests.json"
        rows = json.loads(path.read_bytes())
        trials = ("no-kick", "command", "inspect", "acknowledge")
        self.assertCountEqual(
            [(r["accel"], r["trial"]) for r in rows],
            [(a, t) for a in ("kvm", "tcg") for t in trials],
        )
        for row in rows:
            self.assertTrue(row["screen_checked"] and not row["retries"])
            if row["trial"] in ("inspect", "acknowledge"):
                self.assertEqual(row["build"]["header_sha256"], inspect.HEADER_SHA)
                seen = row["inspection"]
                # A guest is another board. Nothing is read or cleared.
                self.assertEqual((seen.pop("board"), seen.pop("status")), (2, "0"))
                self.assertFalse(any(int(w, 16) for w in seen.pop("response")))
                self.assertFalse(any(int(str(v), 16) for v in seen.values()))
                self.assertFalse(row["acknowledged"])
                continue
            for part, header in (
                ("ring", programs.QUEUE_SHA),
                ("load", programs.COMMAND_SHA),
                ("shutdown", wake.OFF_SHA),
            ):
                self.assertEqual(row[part]["header_sha256"], header)
                self.assertLessEqual(row[part]["handoff_lines"], 4000)
            self.assertTrue(row["translation_off"] and row["restored"])
            self.assertFalse(row["alive"] or row["stage"])

    def test_shutdown_guests(self):
        path = touch_observer.MANIFEST.parent / "wifi-stop-guests.json"
        rows = json.loads(path.read_bytes())
        headers = {
            "wake": wake.HEADER_SHA,
            "wake-off": wake.OFF_SHA,
            "yield": retire.HEADER_SHA,
            "load": programs.LOAD_SHA,
            "load-bare": programs.LOAD_SHA,
        }
        self.assertCountEqual(
            [(r["accel"], r["trial"]) for r in rows],
            [(a, t) for a in ("kvm", "tcg") for t in headers],
        )
        for row in rows:
            trial = row["trial"]
            self.assertEqual(row["header_sha256"], headers[trial])
            self.assertLessEqual(row["handoff_lines"], 4000)
            self.assertTrue(row["restored"] and row["screen_checked"])
            if trial.startswith("load"):
                self.assertTrue(row["translation_off"])
                self.assertFalse(row["alive"] or row["stage"])
            elif trial == "yield":
                self.assertIsNone(row["steps"])
            else:
                self.assertEqual(row["translation"], trial == "wake")

    def test_guest_evidence(self):
        for accel in ("kvm", "tcg"):
            for kind, header in (
                ("board", board.HEADER_SHA),
                ("dma", dma.HEADER_SHA),
                ("cache", cache.HEADER_SHA),
                ("units", units.HEADER_SHA),
                ("guard", guard.HEADER_SHA),
                ("wake", WAKE_21),
                ("wake-off", WAKE_21),
                ("yield", YIELD_22),
            ):
                path = touch_observer.MANIFEST.parent / f"wifi-{kind}-{accel}.json"
                row = json.loads(path.read_bytes())
                self.assertEqual(row["build"]["header_sha256"], header)
                self.assertLessEqual(row["build"]["handoff_lines"], 4000)
                self.assertTrue(row["restored"] and row["screen_checked"])
                if kind == "dma":
                    self.assertTrue(
                        row["usb_reconnected"] and row["write_after_rollback"]
                    )
                    self.assertEqual(row["edu"]["reason"], 5)
                    self.assertEqual(row["edu"]["source"], 0xA3)
                    self.assertEqual(row["edu"]["guard"], 1)
                    self.assertEqual(row["edu"]["far"], 1)
                    after = row["retire"]
                    self.assertEqual(after["build"]["header_sha256"], dma.RETIRE_SHA)
                    self.assertLessEqual(after["build"]["handoff_lines"], 4000)
                    self.assertEqual(after["steps"], dma.KEPT)
                    self.assertTrue(
                        after["write_into_reserved_page"]
                        and after["new_owner_data_kept"]
                        and after["usb_reconnected"]
                        and after["translation_after_reconnect"]
                    )
                elif kind in ("wake", "wake-off"):
                    radio = row["radio"]
                    off = kind == "wake-off"
                    # A guest has no radio. The program only adopts the record.
                    self.assertEqual(radio["stage"], 2)
                    self.assertEqual(radio["off"], "yes" if off else "no")
                    self.assertEqual(radio["translation"], not off)
                    self.assertEqual(row.get("turned_off", False), off)
                    self.assertFalse(row.get("confined", False))
                elif kind == "yield":
                    self.assertIsNone(row["steps"])
                elif kind == "guard":
                    unit = row["unit"]
                    self.assertTrue(row["usb_reconnected"])
                    self.assertEqual(
                        (unit["board"], unit["stage"], unit["enabled"], unit["off"]),
                        (2, 6, 0, 1),
                    )
                    self.assertEqual((unit["fault"], unit["faults"]), (0, 0))
                elif kind == "cache":
                    self.assertEqual(row["whole_verified"], accel == "kvm")
                elif kind == "units":
                    survey = row["survey"]
                    self.assertTrue(row["matches_inventory"] and row["all_placed"])
                    self.assertEqual(len(survey["units"]), 1)
                    self.assertEqual(
                        survey["units"][0]["functions"], sorted(survey["functions"])
                    )
                    self.assertIn("buses", survey["functions"]["00:1c.0"])
                    self.assertEqual(survey["functions"]["01:00.0"]["unit"], 1)
                    self.assertFalse(survey["units"][0]["translation"])


class Receiver(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_dashboard_profiles(self):
        op = SimpleNamespace(transport=SimpleNamespace(can_stream=True))
        for receiver, generation in (
            (touch_observer.SOURCE, 12),
            (touch_observer.SOURCE, 13),
            *((receiver, 13) for receiver in touch_observer.BOOT_RECEIVERS),
        ):
            row = {
                "generation": generation,
                "enabled": 1,
                "staged": 0,
                "trial": 0,
                "digest": touch_observer.dashboard_digest(receiver, generation),
            }
            with (
                patch.object(board.touch, "identify", return_value=receiver),
                patch.object(board.touch, "revision", return_value=row),
            ):
                self.assertEqual(await board.ready(op), row | {"receiver": receiver})
                self.assertTrue(op.transport.stream)
        for receiver, changes in (
            ("unknown", {}),
            (touch_observer.DESKTOP_SOURCE, {"digest": touch_observer.GEN13_SHA}),
            (touch_observer.PRELOAD_SOURCE, {"digest": touch_observer.DESKTOP_SHA}),
            (
                touch_observer.BOOT_SOURCE,
                {"generation": 12, "digest": touch_observer.GEN12_SHA},
            ),
            (
                touch_observer.PAIRED_SOURCE,
                {"generation": 12, "digest": touch_observer.GEN12_SHA},
            ),
            (
                touch_observer.PRELOAD_SOURCE,
                {"generation": 12, "digest": touch_observer.GEN12_SHA},
            ),
            (touch_observer.BOOT_SOURCE, {"digest": "0" * 64}),
            (touch_observer.BOOT_SOURCE, {"enabled": 0}),
            (touch_observer.BOOT_SOURCE, {"trial": 1}),
            (touch_observer.BOOT_SOURCE, {"staged": 1}),
        ):
            with (
                patch.object(board.touch, "identify", return_value=receiver),
                patch.object(board.touch, "revision", return_value=row | changes),
                self.assertRaises(ValueError),
            ):
                await board.ready(op)


class Guard(unittest.IsolatedAsyncioTestCase):
    def report(self, **changes):
        fields = dict.fromkeys(guard.FIELDS, 0) | {"stage": 5, "enabled": 1} | changes
        return guard.REPORT.pack(*fields.values())

    async def run_watch(self, pages, keep):
        async def request(offset):
            return SimpleNamespace(data=pages[offset].pop(0))

        with patch.object(guard.asyncio, "sleep", AsyncMock()):
            return await guard.watch(SimpleNamespace(request=request), keep)

    async def test_watch(self):
        live = [self.report() for _ in range(guard.WATCH + 1)]
        self.assertEqual((await self.run_watch({24: list(live)}, True))["stage"], 5)
        off = self.report(stage=6, enabled=0, off=1)
        seen = await self.run_watch({24: list(live), 25: [off]}, False)
        self.assertEqual((seen["stage"], seen["off"]), (6, 1))

    async def test_watch_rejects(self):
        good = self.report()
        for message, pages, keep in (
            ("did not start", {24: [self.report(stage=4, enabled=0)]}, True),
            ("did not start", {24: [self.report(faults=1)]}, True),
            ("changed while", {24: [good, good, self.report(faults=2)]}, True),
            ("changed while", {24: [good, self.report(enabled=0)]}, True),
            (
                "did not stop",
                {24: [good] * (guard.WATCH + 1), 25: [self.report(stage=6)]},
                False,
            ),
        ):
            with self.assertRaisesRegex(ValueError, message):
                await self.run_watch(pages, keep)


class Load(unittest.IsolatedAsyncioTestCase):
    def packet(self, status=0xCAFE, flags=0, command=1, body=72, sequence=0xC000):
        words = [46, 0x7E3E4B69, 0x900, 0, 0x0046F3E0, 0, 0, 0, 0, 0x00817080]
        words += [0, 0, 0, 25, 0x008800C4, 0xC04487B8, 0]
        head = struct.pack(
            "<IBBH2H", 0x20000000 | body, command, 0, sequence, status, flags
        )
        return head + struct.pack("<17I", *words)

    def report(self, stage=4, closed=0, packet=None, **changes):
        fields = dict.fromkeys(reports.LOAD, 0) | {"stage": stage, "closed": closed}
        fields |= {"section": 9 if stage > 3 else 0} | changes
        return struct.pack("<12I", *fields.values()) + (packet or bytes(80))

    def test_paging_reply_needs_matching_command_and_cache(self):
        row = {
            "stage": 4,
            "mapped": 1,
            "flags": 0x303,
            "before": 1,
            "after": 2,
            "length": 4,
            "header": 0x14F,
            "faults": 0,
            "restored": 1,
        }
        self.assertTrue(reports.page_ack(row))
        for k, v in {
            "stage": 3,
            "mapped": 0,
            "flags": 0,
            "before": 2,
            "after": 1,
            "header": 0x1004F,
            "length": 0,
            "faults": 1,
            "restored": 0,
        }.items():
            self.assertFalse(reports.page_ack(row | {k: v}), k)

    async def test_missing_owner_blocks_authorization_before_calibration(self):
        with (
            patch.object(
                load.join, "group", side_effect=ValueError("owner unavailable")
            ),
            patch.object(load, "cycle") as cycle,
            self.assertRaisesRegex(ValueError, "owner unavailable"),
        ):
            await load.observe(None, None, None, "physical", mode="authorize")
        cycle.assert_not_awaited()

    async def test_runtime_needs_a_fresh_calibration(self):
        good = {
            "init": {"passed": True},
            "stop_confirmed": True,
            "translation_off": True,
            "restored": True,
        }
        for changes in (
            {"init": {"passed": False}},
            {"stop_confirmed": False},
            {"translation_off": False},
            {"restored": False},
            {},
        ):
            with patch.object(
                load, "cycle", side_effect=[good | changes, {"alive": True}]
            ) as run:
                result = await load.observe(
                    None, None, None, "physical", mode="runtime"
                )
                if changes:
                    self.assertTrue(result["runtime_skipped"])
                    self.assertEqual(run.await_count, 1)
                else:
                    self.assertEqual(result["calibration"], good)
                    self.assertEqual(
                        [call.args[-1] for call in run.await_args_list],
                        ["calibrate", "runtime"],
                    )

    async def test_runtime_distinguishes_init_and_stops_without_a_command(self):
        init = self.packet()
        packet = bytearray(init)
        struct.pack_into("<I", packet, 28, 0x813A30)
        seen = self.report(closed=2, packet=packet, section=8)
        self.assertFalse(reports.alive(reports.load(seen)))
        self.assertFalse(
            reports.alive(
                reports.load(self.report(closed=2, packet=init, section=8)), True
            )
        )
        self.assertTrue(reports.alive(reports.load(seen), True))
        for changes in ({"section": 7}, {"stage": 3}, {"fault_status": 2}):
            self.assertFalse(reports.alive(reports.load(seen) | changes, True))
        pages = {
            24: self.report(2),
            25: self.report(section=8),
            26: seen,
            29: bytes(128),
            27: self.report(5),
        }

        async def request(offset):
            return SimpleNamespace(data=pages.pop(offset))

        with patch.object(load.asyncio, "sleep", AsyncMock()):
            await load.feed(SimpleNamespace(request=request), True, "runtime")
        self.assertFalse(pages)

    def test_message(self):
        said = reports.message(self.packet())
        self.assertEqual(
            (said["kind"], said["bytes"], said["status"]), ("alive", 76, "cafe")
        )
        self.assertEqual(said["firmware"], "46.7e3e4b69")
        self.assertEqual(said, said | reports.TABLES | {"scheduler_base": "00817080"})
        for kind, changes in (
            ("rf kill", {"flags": 1}),
            ("firmware error", {"status": 0xCAFF}),
            ("malformed", {"body": 68}),
            ("malformed", {"sequence": 0x4000}),
            ("other", {"command": 177}),
        ):
            said = reports.message(self.packet(**changes))
            self.assertEqual(said["kind"], kind)
            self.assertEqual("firmware" in said, kind == "rf kill")

    def test_decode(self):
        quiet = reports.load(self.report())
        self.assertNotIn("message", quiet)
        self.assertNotIn("fault", quiet)
        # Only the count's twelve bits are the radio's.
        seen = reports.load(self.report(closed=0xF002, packet=self.packet()))
        self.assertEqual((seen["closed"], seen["message"]["kind"]), (2, "alive"))
        self.assertEqual(seen["message"]["hex"], self.packet().hex())
        refused = reports.load(
            self.report(fault_status=3, fault=0x020500A3, page=0x12345)
        )
        self.assertEqual(
            refused["fault"],
            {"requester": "00a3", "reason": 5, "access": "write", "page": "12345"},
        )
        words = list(range(0x100, 0x120))
        error = reports.why(struct.pack("<32I", *words))
        self.assertEqual(error["lmac"]["error_id"], "00000101")
        self.assertEqual(error["umac"]["error_id"], "0000010d")
        self.assertEqual(error["umac"]["umac_major"], "00000115")
        self.assertEqual(error["ring"]["free_read"], "00000118")
        self.assertEqual(
            (error["umac_pc"], error["scheduler"]), ("0000011c", "0000011f")
        )

    async def feed(self, pages, physical=True):
        asked = []

        async def request(offset):
            asked.append(offset)
            return SimpleNamespace(data=pages[offset].pop(0))

        with patch.object(load.asyncio, "sleep", AsyncMock()):
            try:
                return await load.feed(
                    SimpleNamespace(request=request), physical
                ), asked
            except ValueError as error:
                return error, asked

    async def test_feed(self):
        ready, loaded, reset = self.report(2), self.report(4), [self.report(5)]
        alive = self.report(closed=2, packet=self.packet())
        second = self.packet(command=177, body=24, sequence=0xC001)
        result, asked = await self.feed(
            {24: [ready], 25: [loaded], 26: [loaded, alive], 29: [second], 27: reset[:]}
        )
        self.assertEqual(asked, [24, 25, 26, 26, 29, 27])
        self.assertEqual((result["polls"], result["second"]["command"]), (2, 177))
        self.assertEqual(result["seen"]["message"]["kind"], "alive")
        self.assertEqual(result["trail"], [[1, "00000000"]])
        # Silence is followed by the radio's error tables, then the reset.
        result, asked = await self.feed(
            {
                24: [ready],
                25: [loaded],
                26: [loaded] * load.POLLS,
                28: [bytes(128)],
                27: reset[:],
            }
        )
        self.assertEqual(asked[-2:], [28, 27])
        self.assertEqual((result["polls"], len(asked)), (load.POLLS, load.POLLS + 4))
        self.assertEqual(result["error"]["lmac"]["error_id"], "00000000")
        # A load that stopped part of the way is not polled.
        result, asked = await self.feed(
            {24: [ready], 25: [self.report(3, section=4, offset=8192)], 27: reset[:]}
        )
        self.assertEqual(asked, [24, 25, 27])
        self.assertEqual((result["loaded"]["section"], result["polls"]), (4, 0))
        result, asked = await self.feed({24: [self.report(0)]}, physical=False)
        self.assertEqual((asked, result["loaded"]["stage"]), ([24], 0))

    async def test_feed_always_resets(self):
        for message, pages in (
            (
                "stop timed out",
                {24: [self.report(2)], 25: [self.report(3)], 27: [self.report(6)]},
            ),
            (
                "not reset",
                {24: [self.report(2)], 25: [self.report(3)], 27: [self.report(0)]},
            ),
            ("not ready", {24: [self.report(1)], 27: [self.report(5)]}),
            ("not ready", {24: [self.report(0)], 27: [self.report(0)]}),
            (
                "not reset",
                {24: [self.report(2)], 25: [self.report(3)], 27: [self.report(3)]},
            ),
        ):
            error, asked = await self.feed(pages)
            self.assertRegex(str(error), message)
            self.assertEqual(asked[-1], 27)
        error, asked = await self.feed({24: [self.report(2)]}, physical=False)
        self.assertRegex(str(error), "without a radio")
        self.assertEqual(asked, [24])

    async def test_prepare(self):
        def ring(**changes):
            fields = dict.fromkeys(reports.RING, 0) | changes
            return struct.pack("<9I", *fields.values())

        async def run(pages, physical, bare):
            asked = []

            async def request(offset):
                asked.append(offset)
                return SimpleNamespace(data=pages[offset].pop(0))

            op = SimpleNamespace(request=request)
            return await load.prepare(op, physical, bare), asked

        done = ring(stage=4, enabled=1, dma=0x87940000)
        for bare in (False, True):
            seen, asked = await run(
                {24: [ring(stage=1)], 25 + bare: [done]}, True, bare
            )
            self.assertEqual((seen["stage"], seen["dma"]), (4, "87940000"))
            self.assertEqual(asked, [24, 25 + bare])
            seen, asked = await run({24: [ring()], 25 + bare: [ring()]}, False, bare)
            self.assertEqual((seen["stage"], asked), (0, [24, 25 + bare]))
        for message, pages, physical in (
            ("not adopted", {24: [ring()]}, True),
            (
                "No receive ring",
                {24: [ring(stage=1)], 25: [ring(stage=3, step=2)]},
                True,
            ),
            ("No receive ring", {24: [ring(stage=1)], 25: [ring(stage=4)]}, True),
            (
                "No receive ring",
                {24: [ring(stage=1)], 25: [ring(stage=4, enabled=1, faults=1)]},
                True,
            ),
            ("without a radio", {24: [ring(stage=1)]}, False),
            ("without a radio", {24: [ring()], 25: [ring(stage=1)]}, False),
        ):
            with self.assertRaisesRegex(ValueError, message):
                await run(pages, physical, False)


class Command(unittest.IsolatedAsyncioTestCase):
    REPLY = struct.pack("<IBBH4HI", 0x38000010, 0x88, 1, 0, 0, 4, 1, 0, 0x1135)

    def sent(self, reply=REPLY, **changes):
        fields = {"stage": 4, "before": 2, "baseline": 2, "after": 3, "id": 3}
        fields |= {"sent": 1, "elapsed_us": 69, "faults": 0, "sched": 0x817080}
        fields |= dict.fromkeys(("read", "write", "status", "gp", "cause", "dma"), 0)
        fields |= {"error": 0} | changes
        return struct.pack("<16I", *fields.values()) + reply

    def test_reply_must_match_the_request(self):
        row = reports.command_report(self.sent(), "command")
        self.assertTrue(row["passed"])
        self.assertEqual((row["nvm_version"], row["reply"]["size"]), ("00001135", 4))
        self.assertFalse(reports.command_report(self.sent(), "no-kick")["passed"])
        reply = bytearray(self.REPLY)
        for changes in (
            {"stage": 3},
            {"sent": 0},
            {"faults": 2},
            {"before": 3},
            {"baseline": 3},
            {"sched": 0x817084},
            {"id": 2},
            {"after": 4},
        ):
            row = reports.command_report(self.sent(**changes), "command")
            self.assertFalse(row["passed"], changes)
            self.assertNotIn("nvm_version", row)
        for at, value in (
            (0, 0x14),
            (4, 0x89),
            (6, 1),
            (8, 2),
            (10, 8),
            (12, 2),
            (14, 1),
        ):
            wrong = bytearray(reply)
            wrong[at] = value
            row = reports.command_report(self.sent(bytes(wrong)), "command")
            self.assertFalse(row["passed"], at)
        for version in (0, 0xFFFFFFFF):
            wrong = self.REPLY[:16] + struct.pack("<I", version)
            self.assertFalse(
                reports.command_report(self.sent(wrong), "command")["passed"]
            )

    def test_control_expects_silence(self):
        quiet = {"stage": 3, "sent": 0, "after": 2, "id": 0, "elapsed_us": 200000}
        row = reports.command_report(self.sent(bytes(20), **quiet), "no-kick")
        self.assertTrue(row["passed"])
        self.assertNotIn("reply", row)
        for changes in (
            {"elapsed_us": 199999},
            {"sent": 1},
            {"after": 3},
            {"faults": 1},
        ):
            row = reports.command_report(
                self.sent(bytes(20), **quiet | changes), "no-kick"
            )
            self.assertFalse(row["passed"], changes)

    async def test_handoff_only_for_the_recorded_version(self):
        helper = Load()
        for version in (0x1135, 0x1136):
            pages = {
                24: helper.report(2),
                25: helper.report(4),
                26: helper.report(closed=2, packet=helper.packet()),
                29: helper.packet(command=177, body=24, sequence=0xC001),
                30: self.sent(self.REPLY[:-4] + struct.pack("<I", version)),
                27: helper.report(5),
            }

            async def request(offset, pages=pages):
                return SimpleNamespace(data=pages.pop(offset))

            with patch.object(load.asyncio, "sleep", AsyncMock()):
                trial = await load.feed(
                    SimpleNamespace(request=request), True, "settings"
                )
            self.assertEqual(trial.get("handoff", False), version == 0x1135)
            self.assertEqual(27 in pages, version == 0x1135)

    async def test_init_protocol(self):
        for mode, failure, passed, last in (
            ("settings", "", True, 26),
            ("calibrate", "", True, 28),
            ("calibrate", "timeout", False, 25),
            ("calibrate", "missing", False, 28),
            ("calibrate", "stop", False, 28),
            ("calibrate", "lost_stop", False, 28),
            ("calibrate", "lost_report", False, 28),
            ("settings", "lost", False, 25),
        ):
            asked, trial = [], {}

            async def request(offset, asked=asked, failure=failure):
                asked.append(offset)
                fields = dict.fromkeys(reports.INIT_FIELDS, 0)
                fields.update(
                    stage=offset - 22, next=offset - 24, chains=0x33, regulatory=100
                )
                if (offset, failure) in (
                    (25, "lost"),
                    (28, "lost_report"),
                    (29, "lost_stop"),
                ):
                    raise EOFError("link lost")
                if offset == 25 and failure == "timeout":
                    fields.update(error=8, stopped=1)
                if offset == 28:
                    fields.update(
                        complete=1,
                        stored=100,
                        records=4,
                        sections=2 if failure == "missing" else 0x36,
                        stopped={"stop": 2, "lost_stop": 0}.get(failure, 1),
                    )
                if offset == 29:
                    fields.update(stopped=2 if failure == "stop" else 1)
                return SimpleNamespace(data=struct.pack("<22I", *fields.values()))

            action = load.finish_init(
                SimpleNamespace(request=request), True, mode, trial
            )
            if failure in ("stop", "lost", "lost_stop", "lost_report"):
                with self.assertRaises(ValueError if failure == "stop" else EOFError):
                    await action
            else:
                await action
            self.assertEqual(trial["passed"], passed)
            fallback = mode == "settings" or failure in ("lost_report", "lost_stop")
            self.assertEqual(
                asked, list(range(24, last + 1)) + ([29] if fallback else [])
            )

    async def test_local_calibration_stop(self):
        for status in (0, 1, 2):
            asked, trial = [], {}

            async def request(offset, status=status, asked=asked):
                asked.append(offset)
                fields = dict.fromkeys(reports.INIT_FIELDS, 0)
                fields.update(
                    stage=offset - 22, next=offset - 24, chains=0x33, regulatory=100
                )
                if offset == 28:
                    fields.update(
                        stopped=status, complete=1, stored=100, records=4, sections=0x36
                    )
                if offset == 29:
                    fields.update(stopped=1)
                return SimpleNamespace(data=struct.pack("<22I", *fields.values()))

            action = load.finish_init(
                SimpleNamespace(request=request),
                True,
                "calibrate",
                trial,
            )
            if status == 2:
                with self.assertRaisesRegex(ValueError, "stop unconfirmed"):
                    await action
            else:
                await action
            self.assertEqual(trial["passed"], status == 1)
            self.assertEqual(asked, list(range(24, 29 if status else 30)))

    async def test_failed_handoff_retries_only_the_stop(self):
        calls = []
        prior = {"generation": 13}
        op = SimpleNamespace(
            request=AsyncMock(
                return_value=SimpleNamespace(
                    data=struct.pack("<22I", *([0] * 14 + [1] + [0] * 7))
                )
            )
        )

        async def run_trial(op, release, prior, collect):
            calls.append(release)
            if release == "loader":
                await collect(op)
            if release == "init":
                if calls.count("init") == 1:
                    raise EOFError("staging interrupted")
                return await collect(op), {}
            return {}, {}

        async def handoff(op, physical, mode, partial):
            partial["handoff"] = True

        with (
            patch.object(board, "ready", return_value=prior),
            patch.object(
                board,
                "template",
                side_effect=[
                    ("ring", {}),
                    ("loader", {}),
                    ("init", {}),
                ],
            ),
            patch.object(wake, "program", return_value=("off", {})),
            patch.object(board, "signed", side_effect=lambda key, raw: raw),
            patch.object(board, "state", return_value={}),
            patch.object(wake, "prepare"),
            patch.object(board, "trial", run_trial),
            patch.object(load, "feed", handoff),
            self.assertRaisesRegex(load.Unfinished, "staging interrupted"),
        ):
            await load.observe(None, op, None, "physical", mode="calibrate")
        self.assertEqual(calls, ["ring", "loader", "init", "init", "off"])
        op.request.assert_awaited_once_with(offset=29)

    async def test_guest_continuation_never_reports_calibration(self):
        op = SimpleNamespace(
            request=AsyncMock(return_value=SimpleNamespace(data=bytes(88)))
        )
        trial = {}
        await load.finish_init(op, False, "calibrate", trial)
        self.assertFalse(trial["passed"])
        self.assertEqual(op.request.await_count, 6)

    async def test_fault_record_is_kept_with_the_reply(self):
        helper = Load()
        alive = helper.report(closed=2, packet=helper.packet())
        refused = helper.report(
            closed=3,
            packet=helper.packet(),
            fault_status=2,
            fault=0x020500A3,
            page=0x140215,
        )
        partial, asked = {}, []
        pages = {
            24: [helper.report(2)],
            25: [helper.report(4)],
            26: [alive, refused],
            29: [helper.packet(command=177, body=24, sequence=0xC001)],
            30: [self.sent(faults=2)],
            27: [helper.report(5)],
        }

        async def request(offset):
            asked.append(offset)
            return SimpleNamespace(data=pages[offset].pop(0))

        with patch.object(load.asyncio, "sleep", AsyncMock()):
            result = await load.feed(
                SimpleNamespace(request=request), True, "command", partial
            )
        self.assertIs(result, partial)
        self.assertEqual(asked, [24, 25, 26, 29, 30, 26, 27])
        sent = result["command"]
        self.assertFalse(sent["passed"])
        self.assertEqual(
            sent["fault"],
            {"requester": "00a3", "reason": 5, "access": "write", "page": "140215"},
        )

    async def test_partial_result_survives_a_failed_stop(self):
        helper = Load()
        partial = {}
        pages = {
            24: [helper.report(2)],
            25: [helper.report(4)],
            26: [helper.report(closed=2, packet=helper.packet())],
            29: [helper.packet(command=177, body=24, sequence=0xC001)],
            30: [self.sent()],
            27: [helper.report(6)],
        }

        async def request(offset):
            return SimpleNamespace(data=pages[offset].pop(0))

        with (
            patch.object(load.asyncio, "sleep", AsyncMock()),
            self.assertRaisesRegex(ValueError, "quarantined"),
        ):
            await load.feed(SimpleNamespace(request=request), True, "command", partial)
        self.assertEqual(partial["command"]["nvm_version"], "00001135")
        error = load.Unfinished("stopped", partial)
        self.assertIs(error.partial, partial)
        self.assertIsInstance(error, ValueError)

    async def test_reply_survives_lost_dashboard_readback(self):
        prior = {"generation": 13}
        command = reports.command_report(self.sent(), "command")

        async def collect_reply(op, physical, mode, partial):
            partial["command"] = command

        async def trial(op, release, prior, collect):
            if release == "loader":
                await collect(op)
            return {"off": "yes"}, {}

        for revision, view, restored in (
            (OSError("revision unavailable"), {}, False),
            ({"generation": 12}, {}, False),
            (prior, EOFError("view unavailable"), True),
        ):
            with self.subTest(revision=revision, view=view):
                with (
                    patch.object(board, "ready", side_effect=[prior, revision]),
                    patch.object(
                        board, "template", side_effect=[("ring", {}), ("loader", {})]
                    ),
                    patch.object(wake, "program", return_value=("switch", {})),
                    patch.object(board, "signed", side_effect=lambda key, raw: raw),
                    patch.object(board, "state", side_effect=[{}, view]),
                    patch.object(wake, "prepare"),
                    patch.object(board, "trial", trial),
                    patch.object(load, "feed", collect_reply),
                    self.assertRaises(load.Unfinished) as caught,
                ):
                    await load.observe(
                        None,
                        SimpleNamespace(retries=0),
                        None,
                        "physical",
                        mode="command",
                    )
                partial = caught.exception.partial
                self.assertEqual(partial["load"]["command"], command)
                self.assertTrue(
                    partial["stop_confirmed"] and partial["translation_off"]
                )
                self.assertEqual("restored" in partial, restored)
                self.assertNotIn("view_selection_and_mouse_preserved", partial)


class Inspect(unittest.IsolatedAsyncioTestCase):
    def report(self, **changes):
        fields = dict.fromkeys(inspect.FIELDS, 0) | {
            "board": 1,
            "status": 0xC0000000,
            "faults": 2,
            "root": 1,
            "state": 4,
            "mappings": 14,
            "page": 0x140215000,
            "record": 0x80000005000000A3,
            "cmd": 0x140215000,
            "tfd": 0x140216000,
            "kw": 0x140214000,
            "closed": 3,
            "id": 3,
        }
        more = {"writable": 0x1F, "cleared": 0, "changed": 0, "first": 0}
        fields, more = fields | changes, more | changes
        return inspect.REPORT.pack(
            *(fields[name] for name in inspect.FIELDS),
            0x38000010,
            0x188,
            0x40000,
            1,
            0x1135,
            *(more[name] for name in inspect.MORE),
        )

    def test_decode(self):
        seen = inspect.decode(self.report())
        self.assertTrue(inspect.refused_write(seen))
        self.assertEqual(seen["writable"], "00000000011111")
        self.assertEqual(seen["response"][4], "00001135")
        self.assertEqual(
            inspect.fault(seen),
            {
                "pending": True,
                "access": "write",
                "reason": 5,
                "requester": "00a3",
                "at_command_page": True,
            },
        )
        for changes in (
            {"faults": 3},
            {"faults": 0},
            {"state": 2},
            {"root": 0},
            {"mappings": 13},
            {"record": 0x80000005000000A0},
            {"record": 0xC0000005000000A3},
            {"record": 0x80000006000000A3},
            {"record": 0x00000005000000A3},
        ):
            self.assertFalse(
                inspect.refused_write(inspect.decode(self.report(**changes))), changes
            )

    async def run_collect(self, pages, physical=True, acknowledge=False):
        asked = []

        async def request(offset):
            asked.append(offset)
            return SimpleNamespace(data=pages[offset].pop(0))

        op = SimpleNamespace(request=request)
        return await inspect.collect(op, physical, acknowledge), asked

    async def test_collect(self):
        page = inspect.REQUEST + bytes(112)
        result, asked = await self.run_collect({24: [self.report()], 26: [page]})
        self.assertEqual(asked, [24, 26])
        self.assertTrue(result["command_page"]["request_intact"])
        self.assertNotIn("acknowledged", result)
        cleared = self.report(cleared=1, faults=0)
        result, asked = await self.run_collect(
            {24: [self.report()], 26: [page], 25: [cleared]}, acknowledge=True
        )
        self.assertEqual(asked, [24, 26, 25])
        self.assertEqual(result["acknowledged"], {"cleared": 1, "faults": 0})
        written = inspect.REQUEST[:12] + b"\x01\x00\x04\x00" + bytes(112)
        quiet = self.report(faults=0, record=0x5000000A3, changed=1, first=12)
        result, _ = await self.run_collect({24: [quiet], 26: [written]})
        self.assertFalse(result["command_page"]["request_intact"])
        self.assertNotIn("fault", result)

    async def test_collect_rejects(self):
        page = inspect.REQUEST + bytes(112)
        for message, pages, physical in (
            ("Wrong board", {24: [self.report(board=2)]}, True),
            ("Wrong board", {24: [self.report()]}, False),
            # Nothing is requested of the program unless the host agrees.
            ("may clear", {24: [self.report(faults=3)], 26: [page]}, True),
            ("may clear", {24: [self.report(state=2)], 26: [page]}, True),
            (
                "not cleared",
                {24: [self.report()], 26: [page], 25: [self.report()]},
                True,
            ),
            (
                "not cleared",
                {24: [self.report()], 26: [page], 25: [self.report(cleared=1)]},
                True,
            ),
            (
                "not cleared",
                {
                    24: [self.report()],
                    26: [page],
                    25: [self.report(cleared=1, faults=0, state=3)],
                },
                True,
            ),
        ):
            with self.assertRaisesRegex(ValueError, message):
                await self.run_collect(pages, physical, True)
        idle = inspect.REPORT.pack(2, *([0] * 21))
        result, asked = await self.run_collect({24: [idle], 25: [idle]}, False, True)
        self.assertEqual((asked, "acknowledged" in result), ([24, 25], False))
        changed = inspect.REPORT.pack(2, *([0] * 18), 1, 0, 0)
        with self.assertRaisesRegex(ValueError, "without a radio"):
            await self.run_collect({24: [idle], 25: [changed]}, False, True)


class Shutdown(unittest.IsolatedAsyncioTestCase):
    async def test_switch_requires_a_known_record(self):
        def response(stage, off=0, step=0):
            flags = 8 if off != 2 else 0
            return SimpleNamespace(
                data=struct.pack("<8I", stage, step, off, 0, 0, 0, 0, flags) + bytes(96)
            )

        for stage in (0, 1, 2, 5):
            op = SimpleNamespace(request=AsyncMock(return_value=response(stage)))
            with self.assertRaisesRegex(ValueError, "Unverified shutdown"):
                await wake.probe(op, True, True)
            op.request.assert_awaited_once_with(offset=24)
        for end in (response(4, 1), response(3, 2), response(4, 2, 1)):
            op = SimpleNamespace(request=AsyncMock(side_effect=[response(4), end]))
            with self.assertRaisesRegex(ValueError, "Shutdown unverified"):
                await wake.probe(op, True, True)
        for stage in (3, 4):
            op = SimpleNamespace(
                request=AsyncMock(side_effect=[response(stage), response(stage, 2)])
            )
            self.assertFalse((await wake.probe(op, True, True))["translation"])


class Wake(unittest.TestCase):
    READ = (1, 0x08000000, 1, 0x07FF0001, 30, 0x11111111, 0, 0)
    REFUSED = (0, 0, 0, 0x05FF0000, 100000, 0x2E9BD5D9, 3, 0x130600A3)

    def report(self, first=READ, refused=REFUSED, again=None, stage=5):
        again = again or self.READ[:5] + (0x33333333, 0, 0)
        head = (stage, 0, 0, 0x00C80000, 0x0804000D, 0xC0000000, 0x11, 0b1101)
        return wake.decode(struct.pack("<32I", *head, *first, *refused, *again))

    def test_decode(self):
        seen = self.report()
        self.assertTrue(wake.confined(seen))
        self.assertEqual(seen["stop_confirmed"], [True, False, True])
        self.assertTrue(seen["translation"] and seen["off"] == "no")
        self.assertEqual(seen["refused"]["fault"], wake.REFUSAL)
        self.assertNotIn("fault", seen["first"])
        self.assertNotIn("first", self.report(stage=4))

    def test_not_confined(self):
        def change(row, index, value):
            return row[:index] + (value,) + row[index + 1 :]

        read, refused = self.READ, self.REFUSED
        for seen in (
            self.report(stage=4),
            self.report(first=change(read, 0, 0)),
            self.report(first=change(read, 5, 0x11111110)),
            self.report(first=change(change(read, 6, 2), 7, 0x130600A3)),
            # The other page's contents reached the radio.
            self.report(refused=change(refused, 5, 0x22222222)),
            self.report(refused=change(refused, 0, 1)),
            self.report(refused=change(refused, 6, 0)),
            # Another requester, a write, another reason, another page.
            self.report(refused=change(refused, 7, 0x130600A0)),
            self.report(refused=change(refused, 7, 0x120600A3)),
            self.report(refused=change(refused, 7, 0x130500A3)),
            self.report(refused=change(refused, 7, 0x030600A3)),
            self.report(again=change(read, 5, 0x11111111)),
            self.report(again=change(change(read, 5, 0x33333333), 0, 0)),
        ):
            self.assertFalse(wake.confined(seen))


class Retire(unittest.IsolatedAsyncioTestCase):
    def pages(self, **changes):
        reused = retire.REUSED | {"busy": 1, "stopped": 1, "stale": 1}
        steps = {
            24: retire.ADOPTED,
            25: retire.RESERVED,
            26: reused,
            27: reused | {"stage": 4, "late": 2},
        }
        for name, value in changes.items():
            n, field = int(name[1:3]), name[4:]
            steps[n] = steps[n] | {field: value}
        return {n: retire.REPORT.pack(*row.values()) for n, row in steps.items()}

    async def run_steps(self, pages):
        async def request(offset):
            return SimpleNamespace(data=pages[offset])

        return await retire.retire(SimpleNamespace(request=request))

    async def test_steps(self):
        steps = await self.run_steps(self.pages())
        self.assertEqual(steps["reserved"], retire.RESERVED)
        self.assertEqual(steps["kept"]["late"], 2)
        # What the hardware decides is recorded either way.
        for changes in (
            {"p26_stale": 2, "p27_stale": 2},
            {"p26_busy": 0, "p27_busy": 0},
        ):
            await self.run_steps(self.pages(**changes))

    async def test_rejects(self):
        for changes in (
            {"p24_stage": 0},
            {"p24_enabled": 0},
            # The read had already ended, or the page was taken anyway.
            {"p25_timeout": 0},
            {"p25_busy": 0},
            {"p25_claimed": 1},
            {"p25_revoked": 2},
            {"p26_timeout": 1},
            {"p26_stopped": 0, "p27_stopped": 0},
            {"p26_revoked": 1},
            {"p26_revoked": 0},
            {"p26_fault": 0xA3 | 5 << 16},
            {"p26_fault": 0xA0 | 6 << 16},
            {"p26_claimed": 0},
            {"p26_stale": 0, "p27_stale": 0},
            {"p26_step": 3},
            {"p27_late": 1},
            {"p27_late": 0},
            {"p27_stage": 3},
            {"p27_enabled": 0},
            {"p27_stale": 2},
        ):
            with self.assertRaises(ValueError, msg=changes):
                await self.run_steps(self.pages(**changes))


class Trial(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_candidate_cancels(self):
        async def request(*args, **kwargs):
            if kwargs.get("offset") == 13:
                return SimpleNamespace(
                    data=struct.pack("<4I32s", 15, 1, 0, 1, bytes(32))
                )

        op = SimpleNamespace(request=AsyncMock(side_effect=request), state=object())
        with (
            patch.object(board.render, "keyboard", return_value="dashboard"),
            self.assertRaisesRegex(ValueError, "Unexpected trial"),
        ):
            await board.trial(op, bytes(520), {})
        self.assertEqual(
            [c.args[:2] for c in op.request.await_args_list if c.args],
            [(13, 0), (13, 512), (13, 65535), (13, 65533)],
        )


class Retirement(unittest.IsolatedAsyncioTestCase):
    PAGE = 0x1000

    async def run_guest(self, reports=None, effects=None):
        """A guest that behaves as recorded unless a step is overridden."""
        page = self.PAGE
        memory = {page + 8 * i: dma.VALUE for i in range(3)}
        reports = {25: dma.RESERVED, 26: dma.REUSED, 27: dma.KEPT} | (reports or {})
        effects = {
            25: {page + 24: dma.VALUE},
            26: {page + 8 * i: dma.owner(i) for i in range(512)},
            27: {0xFED90220: page, 0xFED90228: 2 << 62 | 5 << 32 | 0xA3},
        } | (effects or {})

        async def request(offset):
            memory.update(effects[offset])
            return SimpleNamespace(data=struct.pack("<14I", *reports[offset].values()))

        op = SimpleNamespace(request=request)
        with patch.object(dma.asyncio, "sleep", AsyncMock()):
            return await dma.retire(op, lambda a: memory.get(a, 0), page)

    async def test_recorded_sequence_passes(self):
        self.assertEqual(await self.run_guest(), dma.KEPT)

    async def test_rejected_sequences(self):
        page = self.PAGE
        taken = {page + 8 * i: dma.owner(i) for i in range(512)}
        fault = {0xFED90220: page, 0xFED90228: 2 << 62 | 5 << 32 | 0xA3}
        for message, change in (
            ("step 25", {"reports": {25: dma.RESERVED | {"refused": 0}}}),
            ("step 25", {"reports": {25: dma.RESERVED | {"timeout": 0}}}),
            ("No write into the reserved", {"effects": {25: {}}}),
            (
                "Reserved page was reused",
                {"effects": {25: taken | {page + 24: dma.VALUE}}},
            ),
            ("step 26", {"reports": {26: dma.REUSED | {"revoked": 1}}}),
            ("step 26", {"reports": {26: dma.REUSED | {"stale": 2}}}),
            ("New owner's data missing", {"effects": {26: {}}}),
            ("step 27", {"reports": {27: dma.KEPT | {"late": 1}}}),
            ("Late write reached", {"effects": {27: fault | {page: dma.VALUE}}}),
            ("No fault recorded", {"effects": {27: {}}}),
            ("No fault recorded", {"effects": {27: fault | {0xFED90220: page + 4096}}}),
            (
                "No fault recorded",
                {"effects": {27: fault | {0xFED90228: 2 << 62 | 0xA0}}},
            ),
        ):
            with (
                self.subTest(message=message, change=change),
                self.assertRaisesRegex(ValueError, message),
            ):
                await self.run_guest(**change)

    async def test_trial_reads_its_own_pages_before_cancelling(self):
        seen = []

        async def request(*args, **kwargs):
            seen.append(args[:2] or kwargs.get("offset"))
            if kwargs.get("offset") == 13:
                live = (13, 65535) in seen and (13, 65533) not in seen
                row = (15, 1, 0, 1) if live else (12, 0, 0, 1)
                return SimpleNamespace(data=struct.pack("<4I32s", *row, bytes(32)))

        async def collect(op):
            await op.request(offset=25)
            return "steps"

        op = SimpleNamespace(request=AsyncMock(side_effect=request), state=object())
        release = bytes(8) + (15).to_bytes(4, "little") + bytes(508)
        with patch.object(board.render, "keyboard", return_value="dashboard"):
            report, _ = await board.trial(
                op,
                release,
                {"generation": 12, "digest": bytes(32).hex()},
                collect=collect,
            )
        self.assertEqual(report, "steps")
        self.assertLess(seen.index(25), seen.index((13, 65533)))


class Units(unittest.TestCase):
    """The Predator's recorded functions under an invented two-unit table."""

    def survey(self, **change):
        path = touch_observer.MANIFEST.parent / "inventory-physical.json"
        listed = json.loads(path.read_bytes())["inventory"]["functions"]
        rows = []
        for key, f in listed.items():
            bus, slot, fn = int(key[:2], 16), int(key[3:5], 16), int(key[6])
            vendor, device = (int(x, 16) for x in f["id"].split(":"))
            low = int(f.get("secondary", "0"), 16)
            unit = 1 if key == "00:02.0" else 2
            mask = {"00:14.0": 1, "00:02.0": 2}.get(key, 0)
            unit, mask = change.get(key, (unit, mask))
            rows.append(
                units.FUNCTION.pack(
                    bus << 8 | slot << 3 | fn,
                    unit,
                    mask,
                    device << 16 | vendor,
                    int(f["class"], 16) << 8,
                    low,
                    low,
                )
            )
        summary = dict.fromkeys(units.SUMMARY, 0) | {
            "board": 1,
            "count": len(rows),
            "buses": 3,
            "tables": 1,
            "units": 2,
            "regions": 2,
            "other_scopes": 2,
        }
        summary |= change.get("summary", {})
        cap, ecap = 0x00D2008C40660462, 0x0000000000F050DA
        table = [
            units.UNIT.pack(0, 0, 0, 0, 0, 1, 0, 0),
            units.UNIT.pack(cap, ecap, 16, 0, 1, 0, 2, 1),
            bytes(32),
            bytes(32),
        ]
        regions = [units.REGION.pack(16, 1, 0), units.REGION.pack(2048, 1, 0)]
        regions += [bytes(8)] * 6
        return units.decode(
            struct.pack("<13I", *summary.values()),
            b"".join(rows),
            b"".join(change.get("table", table)),
            b"".join(change.get("regions", regions)),
        ), listed

    def test_every_recorded_function_is_placed(self):
        survey, listed = self.survey()
        self.assertEqual(set(survey["functions"]), set(listed))
        self.assertEqual(survey["units"][0]["functions"], ["00:02.0"])
        self.assertEqual(len(survey["units"][1]["functions"]), len(listed) - 1)
        self.assertFalse(survey["unplaced"] or survey["conflicting"])
        self.assertEqual(
            [r["functions"] for r in survey["reserved_regions"]],
            [["00:14.0"], ["00:02.0"]],
        )
        self.assertEqual(survey["functions"]["00:1d.0"]["buses"], "06-06")
        first, second = survey["units"]
        self.assertNotIn("cap", first)
        self.assertTrue(second["queued_invalidation"] and second["drain_writes"])
        self.assertEqual(second["register_invalidation_offset"], 0x500)
        self.assertEqual((second["domains"], second["fault_records"]), (256, 1))

    def test_unplaced_and_conflicting_functions_are_named(self):
        survey, _ = self.survey(
            **{
                "00:14.3": (units.NONE, 0),
                "06:00.0": (units.MANY, 0),
                "summary": {"unplaced": 1, "conflicts": 1},
            }
        )
        self.assertEqual(survey["unplaced"], ["00:14.3"])
        self.assertEqual(survey["conflicting"], ["06:00.0"])
        self.assertNotIn("unit", survey["functions"]["00:14.3"])

    def test_inconsistent_reports_are_rejected(self):
        for message, change in (
            ("Incomplete survey", {"summary": {"clipped": 4}}),
            ("Incomplete survey", {"summary": {"malformed": 1}}),
            ("Incomplete survey", {"summary": {"tables": 2}}),
            ("Invalid survey size", {"summary": {"count": 5}}),
            ("Invalid survey size", {"summary": {"units": 5}}),
            ("Invalid function record", {"00:14.3": (3, 0)}),
            ("Invalid function record", {"00:14.3": (2, 4)}),
            ("Placement counts disagree", {"00:14.3": (units.NONE, 0)}),
            ("Placement counts disagree", {"summary": {"conflicts": 1}}),
            ("Data beyond the last unit", {"summary": {"units": 1}, "00:14.3": (1, 0)}),
            ("Reserved region scopes disagree", {"00:14.0": (2, 0)}),
            ("Empty reserved region", {"regions": [bytes(8)] * 8}),
        ):
            with (
                self.subTest(message=message, change=change),
                self.assertRaisesRegex(ValueError, message),
            ):
                self.survey(**change)

    def test_qemu_listing_includes_functions_behind_bridges(self):
        def device(bus, slot, **more):
            return {
                "bus": bus,
                "slot": slot,
                "function": 0,
                "id": {"vendor": 0x1234, "device": 0x11E8},
                **more,
            }

        nested = {"bus": {"number": 1}, "devices": [device(1, 0)]}
        listing = [
            {"bus": 0, "devices": [device(0, 28, pci_bridge=nested), device(0, 1)]}
        ]
        self.assertEqual(
            set(units.emulated(listing)), {"00:1c.0", "00:01.0", "01:00.0"}
        )
