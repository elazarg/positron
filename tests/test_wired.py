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
        for any_port, expected in (
            (False, "bc434440695fda46b7b28fb4596998ffa09d65212609a431d6f0a3fb88dea0ce"),
            (True, "1c914642ed38308c928e3bd0627d8df902d66a9bde6e8959a45220f965cb7574"),
        ):
            with self.subTest(any_port=any_port):
                raw = mouse_bytes.mouse_bytes(logitech=True, any_port=any_port)
                self.assertEqual(sha256(raw).hexdigest(), expected)
                self.execute(native, raw, ["--sockets"] if any_port else [])

    @staticmethod
    def execute(native, raw, args):
        with tempfile.TemporaryDirectory() as d:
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
            subprocess.run(["./test", *args], cwd=d, check=True, timeout=5)
