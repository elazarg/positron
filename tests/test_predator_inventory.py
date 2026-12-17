"""Checks for the temporary PCI and firmware inventory."""

import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import predator_inventory as inv
from tools import build_x86, touch_observer


class Inventory(unittest.TestCase):
    def test_published_trials(self):
        base = touch_observer.MANIFEST.parent
        physical = json.loads((base / "inventory-physical.json").read_bytes())
        for engine in ("kvm", "tcg", "physical"):
            row = json.loads((base / f"inventory-{engine}.json").read_bytes())
            self.assertEqual(row["platform"], engine)
            self.assertEqual(row["build"], physical["build"])
            self.assertEqual(row["build"]["header_sha256"], inv.HEADER_SHA)
            self.assertEqual(row["build"]["dashboard_sha256"], touch_observer.GEN12_SHA)
            self.assertLessEqual(row["build"]["handoff_lines"], 4000)
            self.assertTrue(
                row["restored"] and row["view_selection_and_mouse_preserved"]
            )
            self.assertEqual(row["screen_checked"], engine != "physical")
            self.assertEqual(row["inventory"]["clipped"], 0)
        data = physical["inventory"]
        self.assertEqual(len(data["functions"]), 23)
        self.assertEqual(data["functions"]["00:14.3"]["subsystem"], "1A56:1552")
        self.assertEqual(data["functions"]["01:00.0"]["id"], "10DE:2191")
        self.assertEqual(data["functions"]["06:00.0"]["id"], "1969:E0B1")
        self.assertIn("_BST", data["acpi"]["literal_hints"])
        self.assertIn("DMAR", data["acpi"]["tables"])

    def test_public_schema(self):
        header = struct.pack("<8I", 1, 1, 0, 4096, 1, 12, 1, 0)
        row = inv.FUNCTION.pack(0xA3, 6, 0, 0xA3708086, 0x02800010, 0x15521A56)
        result = inv.decode(header, row)
        self.assertEqual(result["acpi"]["literal_hints"], ["_BST", "_PSR"])
        self.assertEqual(result["functions"]["00:14.3"]["id"], "8086:A370")
        for bad, records in (
            (header[:-1], row),
            (header, row[:-1]),
            (header, row + row),
            (bytes([2]) + header[1:], row + row),
            (header, row[:2] + b"\xff" + row[3:]),
        ):
            with self.assertRaises(ValueError):
                inv.decode(bad, records)

    @unittest.skipUnless(
        platform.machine() == "x86_64" and shutil.which("cc"), "needs x86-64 cc"
    )
    def test_native_bounds_and_bridges(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "inventory"
            subprocess.run(
                [
                    "cc",
                    "-O2",
                    "-I",
                    build_x86.SOURCE,
                    Path(__file__).with_name("native") / "predator_inventory.c",
                    "-o",
                    binary,
                ],
                check=True,
            )
            subprocess.run([binary], check=True, timeout=5)


class Cancellation(unittest.IsolatedAsyncioTestCase):
    async def test_short_report_aborts_without_confirmation(self):
        digest = bytes(range(32))
        old = {
            "generation": 12,
            "digest": touch_observer.GEN12_SHA,
            "trial": 0,
            "staged": 0,
            "enabled": 1,
        }
        trial = {"generation": 13, "digest": digest.hex(), "trial": 1}
        op = SimpleNamespace(
            request=AsyncMock(return_value=SimpleNamespace(data=b"")), state=object()
        )
        with (
            patch.object(inv.touch, "identify", return_value=touch_observer.SOURCE),
            patch.object(inv.touch, "revision", side_effect=[old, trial]),
            patch.object(inv.touch, "stage"),
            patch.object(inv, "state", return_value=(1, 0, 0, 0, 0, 2)),
            patch.object(inv.render, "keyboard", return_value="dashboard"),
            self.assertRaisesRegex(ValueError, "function count"),
        ):
            await inv.observe(op, bytes(24) + digest)
        self.assertEqual(
            [c.args for c in op.request.await_args_list if c.args],
            [(13, 65535), (13, 65533)],
        )
