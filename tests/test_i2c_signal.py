"""Check power and interrupt observations separately from EFI inventory."""

import json
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench.dev_cycle import refresh
from bench.hid import linux_signal

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "bench/results/portable-boot/trace-v2"


def read(name):
    return json.loads((HERE / (name + ".json")).read_bytes())


class Signal(unittest.TestCase):
    def test_indicator_and_power_can_disagree(self):
        with (
            patch.object(
                linux_signal,
                "locate",
                return_value=(
                    {"interrupts": [{"hardware_irq": 4}]},
                    Path("irq"),
                    "pad",
                    Path("pci"),
                ),
            ),
            patch.object(linux_signal, "text", side_effect=["pad", "4"]),
            patch.object(
                linux_signal,
                "sample",
                side_effect=[
                    (4, "D3hot", "suspended"),
                    (7, "D3hot", "resuming"),
                    (9, "D0", "active"),
                    (9, "D3hot", "suspended"),
                ],
            ),
            patch.object(linux_signal.time, "sleep"),
        ):
            stops = iter([False, False, False, True])
            row = linux_signal.measure(lambda _: next(stops))["sample"]
        self.assertEqual(row["interrupts"], 5)
        self.assertEqual(
            row["irq_change_intervals_by_end_state"], {"D3hot": 1, "D0": 1}
        )
        self.assertEqual(row["controller_pci_samples"], {"D3hot": 2, "D0": 1})

    def test_counter_reset(self):
        with (
            patch.object(
                linux_signal,
                "locate",
                return_value=({}, Path("irq"), "pad", Path("pci")),
            ),
            patch.object(
                linux_signal,
                "sample",
                side_effect=[(3, "D0", "active"), (1, "D0", "active")],
            ),
            patch.object(linux_signal.time, "sleep"),
            self.assertRaisesRegex(ValueError, "reset"),
        ):
            linux_signal.measure(lambda _: False)

    def test_observed_signal(self):
        quiet, motion = read("quiet"), read("motion")
        self.assertEqual(quiet["source"], motion["source"])
        source = quiet["source"].copy()
        gpio = source.pop("gpio")
        self.assertEqual(gpio["id"], "INTC1083")
        self.assertEqual(gpio["path"], r"\_SB_.GPI0")
        previous = ROOT / "bench/results/hid-transfer/i2c-v2/linux.json"
        self.assertEqual([source], json.loads(previous.read_bytes()))
        self.assertEqual(quiet["sample"]["interrupts"], 0)
        row = motion["sample"]
        self.assertEqual(row["interrupts"], 622)
        self.assertEqual(row["start"], "D3hot")
        self.assertEqual(row["end"], "D3hot")
        self.assertEqual(
            row["irq_change_intervals_by_end_state"], {"D3hot": 1, "D0": 119}
        )
        for r in (quiet["sample"], row):
            self.assertEqual(
                sum(r["controller_pci_samples"].values()),
                sum(r["controller_runtime_samples"].values()),
            )
            for state, count in r["irq_change_intervals_by_end_state"].items():
                self.assertLessEqual(count, r["controller_pci_samples"][state])

    def test_development_entry_and_i2c_views(self):
        candidate, readback, trace, tablet = map(
            read, ("candidate", "readback", "runs", "tablet")
        )
        refresh.reviewed(candidate, readback["entry"])
        self.assertEqual(readback["source"], "readback")
        self.assertEqual(candidate["runs"], readback["runs"])
        self.assertEqual(trace["entry"], readback["entry"]["sha256"])
        self.assertEqual(tablet["entry"], trace["entry"])
        self.assertEqual([r["accelerator"] for r in tablet["runs"]], ["kvm", "tcg"])
        for key, file in (
            ("inventory_picture", "inventory.png"),
            ("picture", "held.png"),
        ):
            self.assertEqual(sha256((HERE / file).read_bytes()).hexdigest(), trace[key])
        self.assertEqual([r["accelerator"] for r in trace["inventory"]], ["kvm", "tcg"])
        for r in trace["inventory"]:
            self.assertEqual(r["address"], 44)
            self.assertEqual(r["ownership"], "BOUND")
            self.assertEqual(r["pci_power"], ["D3hot", "D0"])
            self.assertEqual(r["writes_or_discards"], 0)
        self.assertEqual(len(trace["runs"]), 4)
        for r in trace["runs"]:
            self.assertTrue(r["no_endpoints"] and r["hold_clear_return"])
            self.assertEqual(r["draft"], "t")
            self.assertEqual(r["writes_or_discards"], 0)
