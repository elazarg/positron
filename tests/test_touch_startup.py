"""The Predator boot release, its readback and offline dashboard behavior."""

import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from tools import build_x86, kloc, touch_observer, touch_startup

EVIDENCE = touch_observer.MANIFEST.parent / "dashboard-boot.json"


class DashboardBootTests(unittest.TestCase):
    def test_layout_has_no_stale_snapshot_or_speculative_pad(self):
        for pad in (True, False):
            layout = touch_startup.scene(pad)
            graphics, _, total = struct.unpack_from("<3H", layout)
            self.assertLess(graphics, total)
            self.assertEqual(total, len(layout) - 6)
            self.assertLessEqual(total, 5504)
            self.assertIn(b"AWAITING REPORT", layout)
            self.assertIn(b"MAP / LOCAL BOOT", layout)
            self.assertNotIn(b" UTC", layout)
            self.assertEqual(b"TOUCHPAD IDENTIFIED" in layout, pad)
            self.assertEqual(b"NO TOUCHPAD REPORT" in layout, not pad)

    def test_startup_budget_and_identity(self):
        build = json.loads(EVIDENCE.read_text())["build"]
        counts = kloc.count_tree(str(build_x86.SOURCE))
        self.assertEqual(touch_startup.line_count(counts), build["lines"])
        self.assertLessEqual(build["lines"], kloc.BUDGETS["stage2"])
        inputs = build["inputs"]
        for unit in touch_startup.STARTUP:
            self.assertEqual(
                inputs[unit], sha256((build_x86.SOURCE / unit).read_bytes()).hexdigest()
            )
        for name in ("layout", "with_pad"):
            self.assertEqual(
                inputs[name],
                sha256(touch_startup.scene(name == "with_pad")).hexdigest(),
            )
        self.assertEqual(build_x86.source_id(inputs), touch_observer.BOOT_SOURCE)

    def test_both_guests_exercised_the_readback(self):
        record = json.loads(EVIDENCE.read_text())
        build, stick = record["build"], record["stick"]
        original = json.loads(touch_observer.MANIFEST.read_text())["media"][
            "efi_sha256"
        ]
        self.assertTrue(
            stick["read_only_remount"] and stick["owner_public_key_matched"]
        )
        self.assertEqual(stick["backup_sha256"], original)
        self.assertEqual(stick["efi_sha256"], build["efi_sha256"])
        guests = record["guests"]
        self.assertEqual([r["accelerator"] for r in guests], ["kvm", "tcg"])
        self.assertEqual(len({r["offline_panel_sha256"] for r in guests}), 1)
        for row in guests:
            self.assertEqual(row["efi_sha256"], stick["efi_sha256"])
            self.assertEqual(row["digest"], touch_observer.GEN13_SHA)
            self.assertEqual(
                (row["generation"], row["trial"], row["staged"], row["frames"]),
                (13, 0, 0, 1),
            )
            self.assertEqual(row["other_public_key_generation"], 1)
            for field in (
                "offline_tab_round_trip",
                "local_pad_round_trip",
                "f2_pairing",
                "wifi_pin",
                "wifi_edit_survived_reconnect",
            ):
                self.assertTrue(row[field])

    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_pad_initialization_and_keyboard_fallback(self):
        native = build_x86.ROOT / "tests/native"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            shutil.copy(build_x86.SOURCE / "touch/startup.c", work)
            shutil.copy(native / "touch_startup.c", work / "session.c")
            exe = work / "startup"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-I",
                    work,
                    "-I",
                    build_x86.SOURCE,
                    native / "touch_boot.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            subprocess.run([exe], check=True)
