"""Checks for the independently loaded I2C pointer and its platform fixtures."""

import json
import tempfile
import unittest
from pathlib import Path

from bench.hid import linux_route, pad, route
from tools import kloc

HERE = pad.ROOT / "bench/results/hid-transfer"
RESULTS = HERE / "i2c-v2"


class Route(unittest.TestCase):
    def test_irq_names_are_matched_exactly(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, actions in enumerate(
                ("pad:001", "pad:00x", "other, pad:00", "pad:00")
            ):
                irq = root / str(index)
                irq.mkdir()
                (irq / "actions").write_text(actions + "\n")
                if index != 3:  # incomplete entry
                    (irq / "chip_name").write_text("gpio\n")
                    (irq / "hwirq").write_text("52\n")
                    (irq / "type").write_text("level\n")
            self.assertEqual(
                linux_route.interrupt_sources("pad:00", root),
                [
                    {
                        "chip": "gpio",
                        "hardware_irq": 52,
                        "trigger": "level",
                        "shared": True,
                    }
                ],
            )

    def test_route_for_observed_descriptor(self):
        (device,) = json.loads((RESULTS / "linux.json").read_text())
        old = json.loads((HERE / "i2c-v1/linux.json").read_text())
        self.assertEqual(device["descriptor"], old["devices"][0]["descriptor"])
        self.assertIn("PNP0C50", device["compatible"])
        self.assertEqual(device["device"].rsplit(".", 1)[0], device["controller"])
        (source,) = device["interrupts"]
        self.assertEqual(
            source,
            {
                "chip": "intel-gpio",
                "hardware_irq": 171,
                "trigger": "level",
                "shared": False,
            },
        )

    def test_driver_is_separate_from_platform(self):
        result = json.loads((RESULTS / "runs.json").read_text())
        driver = route.sources()
        self.assertFalse(any("bench/" in k for k in driver))
        self.assertIn("gate/x86/i2c_pad/binding.c", driver)
        self.assertEqual(
            result["driver"]["source"], route.record(driver, b"")["source"]
        )
        self.assertEqual(result["driver"]["lines"], pad.size(driver))
        self.assertLessEqual(result["driver"]["bytes"], 65536)
        for name in pad.PROFILES:
            files = route.sources(name)
            self.assertIn("bench/hid/packets.h", files)
            self.assertFalse(any("/i2c_pad/" in k and k.endswith(".c") for k in files))
            self.assertEqual(files["bench/hid/packets.h"], pad.header(name))

    def test_six_guest_results_match_direct_attachment(self):
        result = json.loads((RESULTS / "runs.json").read_text())
        baseline = json.loads((HERE / "i2c-v1/runs.json").read_text())
        self.assertEqual(set(result["platforms"]), set(pad.PROFILES))
        for name, item in result["platforms"].items():
            self.assertEqual(
                item["transactions_including_retry"], baseline[name]["transactions"] + 1
            )
            self.assertEqual(item["runs"], baseline[name]["runs"])
            self.assertLessEqual(item["lines"], kloc.BUDGETS["stage1"])
