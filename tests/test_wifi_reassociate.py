"""Offline station selection and interrupted association with synthetic state."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from bench import wifi_join as join
from bench import wifi_load as load
from bench import wifi_programs, wifi_receipts, wifi_service_rates
from tools import live_x86, touch_observer


def stopped(mode="authorize"):
    version, digest = join.program(mode)
    station = {
        "error": 18,
        "stage": 6,
        "event": 1,
        "power": 1,
        "started": 1,
        "matched": 1,
        "seen": 1,
        "rx": 1,
        "sent": 9,
        "replies": 9,
        "added": 1,
        "updated": 1,
        "queue": 0x05080000,
        "config": 11,
        "lmac": 0,
        "umac": 0,
        "faults": 0,
        "cause": 0,
        "ended": 0,
        "tx": 3,
        "assoc": 1,
        "same_group": True,
        "authorized": False,
        "wpa": {
            "error": 16,
            "first": 1,
            "second": 1,
            "third": 0,
            "fourth": 0,
            "cleared": 1,
            "mic": 0,
            "wrapped": 0,
            "pair_status": 0,
            "group_status": 0,
        },
    }
    if mode in join.SERVICES:
        station["service"] = {"completed": 0, "commands": 0, "cleared": 1}
    if mode in join.APPLICATION:
        station["message"] = {"sent": 0}
    return {
        "mode": mode,
        "platform": "physical",
        "alive": True,
        "stop_confirmed": True,
        "restored": True,
        "translation_off": True,
        "load": {
            "build": {"trial": version, "template_header_sha256": digest},
            "join": station,
            "paging": {"passed": True},
        },
    }


def calibration():
    return {
        "stop_confirmed": True,
        "restored": True,
        "translation_off": True,
        "init": {
            "passed": True,
            "stop": {
                "chains": 0x33,
                "records": 11,
                "stored": 24748,
                "papd": 1,
                "tx_power": 255,
            },
        },
    }


class Interrupted(unittest.IsolatedAsyncioTestCase):
    def test_only_an_early_changed_exchange_qualifies(self):
        for mode in join.PAIRED:
            early = stopped(mode)
            self.assertTrue(join.can_reassociate(early, mode))
            row = early["load"]["join"]
            row["stage"], row["tx"], row["wpa"]["second"] = 5, 2, 0
            self.assertTrue(join.can_reassociate(early, mode))
            self.assertEqual(join.outcome(row, mode)[:2], ("failed", "Offer changed"))
            self.assertFalse(join.can_reassociate(early, "associate"))
        self.assertFalse(wifi_service_rates.clean_cycle({"previous_association": {}}))

    def test_no_reissue_after_activation_uncertainty_or_incomplete_cleanup(self):
        early = stopped("library")
        for name, value in (
            ("platform", "kvm"),
            ("stop_confirmed", False),
            ("alive", False),
            ("translation_off", False),
            ("restored", False),
            ("unfinished", "unknown"),
            ("previous_association", {}),
            ("load.paging.passed", False),
            ("load.build.trial", 76),
            ("load.build.template_header_sha256", "unknown"),
            ("load.join.ended", 1),
            ("load.join.cause", 1 << 25),
            ("load.join.error", 12),
            ("load.join.stage", 7),
            ("load.join.assoc", 0),
            ("load.join.tx", 4),
            ("load.join.same_group", False),
            ("load.join.authorized", None),
            ("load.join.authorized", True),
            ("load.join.wpa.first", 0),
            ("load.join.wpa.error", 5),
            ("load.join.wpa.cleared", 0),
            ("load.join.wpa.mic", 1),
            ("load.join.wpa.third", 1),
            ("load.join.wpa.pair_status", 1),
            ("load.join.wpa.group_status", 1),
            ("load.join.faults", 1),
            ("load.join.deliveries", [1]),
            ("load.join.service.cleared", 0),
            ("load.join.service.commands", 1),
            ("load.join.message.sent", 72),
        ):
            item = deepcopy(early)
            keys = name.split(".")
            parent = item
            for key in keys[:-1]:
                parent = parent[key]
            parent[keys[-1]] = value
            with self.subTest(name=name, value=value):
                self.assertFalse(join.can_reassociate(item, "library"))
                parent.pop(keys[-1])
                if name not in (
                    "unfinished",
                    "previous_association",
                    "load.join.deliveries",
                ):
                    self.assertFalse(join.can_reassociate(item, "library"))

    async def test_fresh_calibration_once_even_if_group_restarts_twice(self):
        first, second = stopped(), stopped()
        with (
            patch.object(join, "group", return_value=object()) as group,
            patch.object(
                load, "cycle", side_effect=[calibration(), first, calibration(), second]
            ) as run,
            patch.object(wifi_receipts, "observed") as observed,
        ):
            result = await load.observe(None, None, None, "physical", mode="authorize")
        self.assertEqual(
            [call.args[5] for call in run.await_args_list],
            ["calibrate", "authorize", "calibrate", "authorize"],
        )
        for index in (1, 3):
            self.assertIs(
                run.await_args_list[index].kwargs["group"], group.return_value
            )
        observed.assert_called_once_with("reassociate")
        self.assertEqual(
            result["previous_association"], first | {"calibration": calibration()}
        )
        self.assertNotIn("previous_association", result["previous_association"])
        self.assertFalse(join.can_reassociate(result, "authorize"))

    async def test_group_change_or_interrupted_shutdown_preserves_prior_result(self):
        with (
            patch.object(join, "group", side_effect=[object(), object()]),
            patch.object(load, "attempt", return_value=stopped()) as run,
        ):
            result = await load.observe(None, None, None, "physical", mode="authorize")
        self.assertEqual(result["restart_skipped"], "group changed")
        run.assert_awaited_once()
        for fault in (
            load.Unfinished("stopped", {"unknown": True}),
            OSError("offline"),
        ):
            with (
                patch.object(join, "group", return_value=object()),
                patch.object(load, "attempt", side_effect=[stopped(), fault]),
                self.assertRaises(load.Unfinished) as error,
            ):
                await load.observe(None, None, None, "physical", mode="authorize")
            self.assertEqual(error.exception.partial["previous_association"], stopped())

    async def test_failed_authorization_and_lost_report_do_not_trigger_restart(self):
        row = stopped()
        row["load"]["join"]["wpa"]["error"] = 5
        with (
            patch.object(join, "group", return_value=object()),
            patch.object(load, "attempt", return_value=row) as run,
        ):
            self.assertIs(
                await load.observe(None, None, None, "physical", mode="authorize"), row
            )
            run.assert_awaited_once()
        with (
            patch.object(join, "group", return_value=object()),
            patch.object(
                load, "attempt", side_effect=load.Unfinished("lost", {})
            ) as run,
            self.assertRaises(load.Unfinished),
        ):
            await load.observe(None, None, None, "physical", mode="authorize")
        run.assert_awaited_once()

    async def test_a_fresh_success_retains_both_attempts_and_the_journal_marker(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "job"
            args = load.modes.parser("test").parse_args(
                ["--journal", str(path), "--authorize"]
            )
            prior = stopped()
            finished = {"mode": "authorize", "verified": True}
            with (
                patch.object(join, "group", return_value=object()),
                patch.object(load, "attempt", side_effect=[prior, finished]),
                wifi_receipts.recording(args),
            ):
                result = await load.observe(
                    None, None, None, "physical", mode="authorize"
                )
            self.assertEqual(result, finished | {"previous_association": prior})
            log = wifi_receipts.inspect(path)
            self.assertEqual(log["driver"], "returned")
            self.assertEqual(
                log["records"][1], {"name": "reassociate", "kind": "observed", "n": 2}
            )

    def test_current_templates_and_historical_programs_are_distinct(self):
        prior = {
            "receiver": touch_observer.PRELOAD_SOURCE,
            "generation": 13,
            "digest": touch_observer.GEN13_SHA,
        }
        with tempfile.TemporaryDirectory() as tmp:
            for mode in join.PAIRED:
                old = wifi_programs.loader(mode, catalog=True)
                current = wifi_programs.loader(mode)
                self.assertNotEqual(old.expected, current.expected)
                self.assertNotEqual(old.version, current.version)
                raw, _ = old.build(Path(tmp), prior)
                with self.assertRaises(ValueError):
                    join.bind(raw, None, mode)
                raw, _ = current.build(Path(tmp), prior)
                self.assertLessEqual(len(raw) - live_x86.HEADER.size, live_x86.BANK)
                inactive, address = join.bind(raw, None, mode)
                self.assertIsNone(address)
                self.assertNotIn(join.MARKER, inactive)


class Guests(unittest.TestCase):
    def test_no_radio_never_starts_an_association(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "bench/results/x86-touch/association-v2"
        )
        for accel in ("kvm", "tcg"):
            for mode, size in (("authorize", 21304), ("library", 29496)):
                row = json.loads((source / f"{mode}-{accel}.json").read_bytes())
                self.assertEqual((row["platform"], row["mode"]), (accel, mode))
                self.assertIs(row["screen_checked"], True)
                self.assertNotIn("previous_association", row)
                app = row["load"]
                header = app["build"]
                self.assertEqual(
                    (header["trial"], header["template_header_sha256"]),
                    join.program(mode),
                )
                self.assertEqual(
                    (app["bytes"], app["upload_bytes"], app["staging"]),
                    (size, size, "full"),
                )
                for cycle in (row["calibration"], row):
                    self.assertFalse(cycle["alive"])
                    self.assertEqual(cycle["retries"], 0)
                    self.assertNotIn("join", cycle["load"])
                    self.assertEqual(cycle["load"]["loaded"]["stage"], 0)
                    self.assertTrue(cycle["restored"] and cycle["translation_off"])
                    self.assertIs(cycle["shutdown"]["radio"]["translation"], False)
                    self.assertEqual(cycle["dashboard_changes"], [])
                    self.assertEqual(
                        cycle["dashboard_samples"]["before"],
                        cycle["dashboard_samples"]["after"],
                    )
