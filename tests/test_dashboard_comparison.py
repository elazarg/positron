"""Check exactly what the guest, inventory and Wi-Fi trials say changed."""

import json
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bench import (
    dashboard_preload,
    touch_ports,
    wifi_cache,
    wifi_guard,
    wifi_load,
    wifi_plan,
    wifi_units,
    wifi_wake,
    wifi_yield,
)
from bench import predator_inventory as inventory
from bench import wifi_board as board
from tools import touch_observer, usb_programs

BEFORE = (1, 3, 0, 2, 0, 1)
FRAME = (2, 3, 0, 2, 0, 1)
PRESERVED = "view_selection_and_mouse_preserved"


class Comparison(unittest.TestCase):
    def test_each_public_field_has_one_meaning(self):
        fields = ("frames", "edits", "performance", "pin", "held", "mouse_phase")
        for i, field in enumerate(fields):
            with self.subTest(field=field):
                after = list(BEFORE)
                after[i] += 1
                result = inventory.dashboard_report(BEFORE, after)
                self.assertEqual(result["dashboard_changes"], [field])
                self.assertEqual(result[PRESERVED], i < 2)
                self.assertEqual(result["dashboard_counters_match"], i >= 2)
                samples = result["dashboard_samples"]
                self.assertEqual(samples["before"][field], BEFORE[i])
                self.assertEqual(samples["after"][field], after[i])

    def test_loader_discounts_only_edits_with_receipts(self):
        station = {
            "live_edit": {"effect": "applied"},
            "deliveries": [{"live_edit": {"effect": "monitor_only"}}],
        }
        result = wifi_load.dashboard_report(BEFORE, (2, 5, 1, 2, 0, 1), station)
        self.assertEqual(result["dashboard_samples"]["applied_edits"], 1)
        self.assertEqual(result["dashboard_changes"], ["frames", "edits", "performance"])
        self.assertFalse(result[PRESERVED])
        self.assertFalse(result["dashboard_counters_match"])

    def test_incomplete_samples_cannot_pass(self):
        for before, after in ((BEFORE[:-1], FRAME), (BEFORE, FRAME + (0,)), ((), ())):
            with self.assertRaises(ValueError):
                inventory.dashboard_report(before, after)

    def test_only_three_of_five_historical_mismatches_identify_a_field(self):
        def read(stem):
            path = touch_observer.MANIFEST.with_name(f"wifi-{stem}.json")
            return json.loads(path.read_bytes())

        station = read("station-usb-physical")["runs"]
        for row, fields in (
            (read("boot-physical")["runs"][6], None),
            (read("command-physical")["controls"][0], None),
            (station[5], ["performance"]),
            (station[6], ["performance", "pin"]),
            (read("service-attempts")["boots"][0]["runs"][2]["calibration"], ["pin"]),
        ):
            self.assertFalse(row[PRESERVED])
            self.assertEqual(row.get("dashboard_changes"), fields)


class DashboardTrials(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        monitor = SimpleNamespace(execute=Mock(return_value="0x0"))
        self.op = SimpleNamespace(
            retries=0,
            transport=SimpleNamespace(
                reconnect=AsyncMock(), radio=SimpleNamespace(monitor=monitor)
            ),
        )
        self.prior = {"receiver": touch_observer.PRELOAD_SOURCE}
        self.enterContext(patch.object(board, "ready", return_value=self.prior))
        self.enterContext(patch.object(board, "template", return_value=(b"", {})))
        self.enterContext(patch.object(board, "signed", return_value=b""))
        self.trial = self.enterContext(patch.object(board, "trial"))
        self.state = self.enterContext(patch.object(board, "state"))
        self.state.side_effect = [BEFORE, FRAME]

    def assert_only_frame(self, report):
        self.assertTrue(report["restored"])
        self.assertTrue(report[PRESERVED])
        self.assertFalse(report["dashboard_counters_match"])
        self.assertEqual(report["dashboard_changes"], ["frames"])

    async def test_surveys_and_radio_trials_share_one_comparison(self):
        device = {"id": "1234:5678", "buses": [1]}
        placement = {
            "functions": {"00:1c.0": device},
            "units": [{"registers_read": True, "translation": False, "functions": [1]}],
            "reserved_regions": [], "unplaced": [], "conflicting": [],
        }
        self.enterContext(
            patch.object(wifi_units, "emulated", return_value={"00:1c.0": device["id"]})
        )
        self.enterContext(patch.object(wifi_wake, "prepare"))
        self.enterContext(patch.object(wifi_wake, "status", return_value=3 << 30))
        self.enterContext(
            patch.object(wifi_cache, "transfer", return_value={"whole_verified": True})
        )
        self.enterContext(patch.object(wifi_plan.x86_radio, "checked_input"))
        self.enterContext(patch.object(wifi_plan, "expected", return_value=bytes(32)))
        for module, data in (
            (board, struct.pack("<26I", 2, *([0] * 25))),
            (wifi_guard, {"board": 2}),
            (wifi_plan, struct.pack("<4I32s", 1, 138, 548520, 11, bytes(32))),
            (wifi_units, placement),
            (wifi_wake, {"stage": 0}),
            (wifi_yield, None),
        ):
            with self.subTest(module=module.__name__):
                self.state.side_effect = [BEFORE, FRAME]
                self.trial.return_value = data, {}
                self.assert_only_frame(await module.observe(None, self.op, None, "tcg"))

    async def test_inventory_preserves_selection_when_only_a_frame_advances(self):
        prior = {
            "generation": 12, "digest": touch_observer.GEN12_SHA,
            "enabled": 1, "trial": 0, "staged": 0,
        }
        digest = bytes(range(32))
        trial = {"generation": 13, "digest": digest.hex(), "trial": 1}
        header = struct.pack("<8I", 1, 1, 0, 4096, 1, 12, 1, 0)
        record = inventory.FUNCTION.pack(0xA3, 6, 0, 0xA3708086, 0x02800010, 0x15521A56)

        async def request(*args, offset=None):
            return SimpleNamespace(data={24: header, 25: record}.get(offset, b""))

        self.op.state = object()
        self.op.request = request
        with (
            patch.object(inventory.touch, "identify", return_value=touch_observer.SOURCE),
            patch.object(inventory.touch, "revision", side_effect=[prior, trial, prior]),
            patch.object(inventory.touch, "stage"),
            patch.object(inventory.render, "keyboard", return_value="dashboard"),
            patch.object(inventory, "state", side_effect=[BEFORE, FRAME]),
        ):
            self.assert_only_frame(await inventory.observe(self.op, bytes(24) + digest))

    async def test_touch_ports_preserves_selection_when_only_a_frame_advances(self):
        self.trial.return_value = (bytes(4), {})
        with (
            patch.object(inventory, "state", side_effect=[BEFORE, FRAME]),
            patch.object(touch_ports.mouse, "inspect", return_value={}),
        ):
            self.assert_only_frame(await touch_ports.observe(None, self.op, None, "tcg"))

    async def test_cold_cache_verdict_is_independent_of_a_new_frame(self):
        self.trial.return_value = bytes(40), {
            "bytes": 1234, "upload_bytes": usb_programs.HEADER, "trial_s": 0.1,
        }
        with (
            patch.object(wifi_cache.x86_radio, "checked_input"),
            patch.object(wifi_cache, "releases", return_value=({}, b"", [], None)),
            patch.object(dashboard_preload, "controls", return_value={}),
            patch.object(dashboard_preload, "station", return_value={}),
        ):
            args = (None, self.op, None, dashboard_preload.boot.THINKPAD, "tcg")
            result = await dashboard_preload.verify_profile(*args)
            self.assert_only_frame(result["cache"])
            self.state.side_effect = [BEFORE, (1, 3, 0, 7, 0, 1)]
            with self.assertRaisesRegex(ValueError, "Dashboard.*pin"):
                await dashboard_preload.verify_profile(*args)
            self.state.side_effect = [BEFORE, FRAME]
            with self.assertRaisesRegex(ValueError, "Wrong cold firmware cache"):
                await dashboard_preload.verify_profile(
                    None, self.op, None, dashboard_preload.boot.PREDATOR, "tcg"
                )
