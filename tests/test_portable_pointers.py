"""Check the archived pointer comparisons independently of the VM runner."""

import json
import unittest
from hashlib import sha256
from itertools import product

from tools import build_x86, kloc

RESULTS = build_x86.ROOT / "bench/results/portable-boot"
TRIAL = RESULTS / "pointers-v1"


class PointerEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((TRIAL / "runs.json").read_text())

    def test_inputs(self):
        kit = json.loads((RESULTS / "v0.13.6/clang21.json").read_text())
        self.assertEqual(self.record["portable"], kit["efi_sha256"])
        self.assertEqual(self.record["image"], kit["media"]["image_sha256"])
        self.assertNotEqual(self.record["without_driver"], self.record["image"])
        fixture = self.record["fixture"]
        self.assertLessEqual(fixture["lines"], kloc.BUDGETS["stage1"])
        self.assertNotEqual(fixture["efi"], self.record["portable"])
        source = build_x86.ROOT / "bench/portable_boot/absolute.c"
        self.assertEqual(fixture["source"], sha256(source.read_bytes()).hexdigest())
        photo = (TRIAL / "origin.png").read_bytes()
        self.assertEqual(self.record["origin"], sha256(photo).hexdigest())

    def test_observations(self):
        taps = {"absolute": [1024, 768], "absolute-scaled": [1280, 720]}
        clicked = {"usb-mouse", "hub-mouse", "nec-mouse"}
        quiet = {
            "none",
            "ps2",
            "usb-tablet",
            "virtio-mouse",
            "virtio-tablet",
            "without-driver",
        }
        rows = self.record["runs"]
        self.assertCountEqual(
            [(r["accelerator"], r["profile"]) for r in rows],
            product(("kvm", "tcg"), taps.keys() | clicked | quiet),
        )
        for r in rows:
            name = r["profile"]
            with self.subTest(profile=name, accelerator=r["accelerator"]):
                self.assertEqual(r["disk_writes_or_discards"], 0)
                self.assertEqual(r["draft"], "sunrise")
                self.assertEqual(r["board"][0], "pc" if name == "nec-mouse" else "q35")
                self.assertEqual(
                    r["initial"],
                    "USB BOOT MOUSE" if name in clicked else "INPUT SERVICE",
                )
                if name in taps:
                    self.assertEqual(r["screen"], taps[name])
                    self.assertEqual(r["same_position"], "PROCESSOR")
                    self.assertEqual(r["zero_release"], "origin without click")
                    self.assertEqual(r["refresh"], "hidden")
                else:
                    self.assertEqual(bool(r["device"]), name != "none")
                    self.assertIs(r["click"], name in clicked)
                    self.assertEqual(
                        r["after"],
                        "INPUT RECEIVED" if name in clicked else "INPUT SERVICE",
                    )
