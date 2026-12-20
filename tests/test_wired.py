"""Execute the dashboard's literal boot-mouse bytes on a synthetic receiver."""

import json
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from bench import touch_wired
from tools import mouse_bytes, touch_observer


class WiredTests(unittest.TestCase):
    def test_real_port_and_guests(self):
        path = touch_observer.MANIFEST.with_name("mouse-logitech.json")
        records = json.loads(path.read_bytes())
        self.assertEqual(
            [r["before"]["platform"] for r in records], ["kvm", "tcg", "physical"]
        )
        for row in records:
            self.assertEqual(
                row["build"]["mouse_sha256"],
                sha256(mouse_bytes.mouse_bytes(logitech=True)).hexdigest(),
            )
            self.assertEqual(row["build"]["header_sha256"], touch_wired.HEADER)
            self.assertTrue(row["restored"])
            self.assertEqual((row["reports"], row["retries"]), (0, 0))
        for guest in records[:2]:
            self.assertEqual((guest["phase"], guest["after_release"]), (3, 3))
            self.assertTrue(guest["screen_checked"])
        physical = records[-1]
        self.assertEqual(physical["before"]["mouse"]["phase"], 4)
        self.assertEqual(
            (
                physical["phase"],
                physical["port"],
                physical["device"],
                physical["after_release"],
            ),
            (2, 5, "046D:C077", 0),
        )

    @unittest.skipUnless(
        sys.platform == "linux"
        and platform.machine() == "x86_64"
        and shutil.which("cc"),
        "needs Linux x86-64 and cc",
    )
    def test_disabled_mouse_alongside_full_speed_accessory(self):
        native = Path(__file__).resolve().parent / "native"
        with tempfile.TemporaryDirectory() as d:
            raw = mouse_bytes.mouse_bytes(logitech=True)
            self.assertEqual(
                sha256(raw).hexdigest(),
                "bc434440695fda46b7b28fb4596998ffa09d65212609a431d6f0a3fb88dea0ce",
            )
            (Path(d) / "mouse.bin").write_bytes(raw)
            subprocess.run(
                [
                    "cc",
                    "-O2",
                    "-Wall",
                    "-Werror",
                    "-no-pie",
                    "-Wl,--section-start=.receiver=0x1000000,--section-start=.station_state=0x1010000",
                    native / "wired.c",
                    native / "wired.S",
                    "-o",
                    "test",
                ],
                cwd=d,
                check=True,
            )
            subprocess.run(["./test"], cwd=d, check=True, timeout=5)
