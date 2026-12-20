"""Compare the dashboard's recorded mouse failure with PORTSC on the same boot."""

import json
import struct
import unittest

from bench import touch_ports
from tools import touch_observer


class Ports(unittest.TestCase):
    def test_numbers_and_fields_include_disabled_ports(self):
        values = struct.pack("<4I", 0, 0xAE1, 0, 0x603)
        low, full = touch_ports.connected(values)
        self.assertEqual(
            low,
            {
                "port": 2,
                "enabled": False,
                "resetting": False,
                "link": 7,
                "powered": True,
                "speed": "low",
            },
        )
        self.assertEqual(
            (full["port"], full["speed"], full["enabled"]), (4, "full", True)
        )
        for invalid in (b"", bytes(3), bytes(132), b"\xff" * 4):
            with self.assertRaises(ValueError):
                touch_ports.connected(invalid)

    def test_original_receiver_missed_connected_low_speed_device(self):
        path = touch_observer.MANIFEST.with_name("mouse-ports.json")
        entries = json.loads(path.read_bytes())
        self.assertEqual([r["platform"] for r in entries], ["kvm", "tcg", "physical"])
        for row in entries:
            self.assertEqual(row["build"]["header_sha256"], touch_ports.HEADER)
            self.assertEqual(row["build"]["receiver"], touch_observer.PRELOAD_SOURCE)
            self.assertTrue(
                row["restored"] and row["view_selection_and_mouse_preserved"]
            )
            self.assertEqual(row["retries"], 0)
        physical = entries[-1]
        self.assertEqual(
            [(p["port"], p["speed"], p["enabled"]) for p in physical["connected"]],
            [(5, "low", False), (7, "full", False), (14, "full", True)],
        )
        self.assertEqual(physical["mouse"]["port"], 7)
        self.assertEqual(physical["mouse"]["phase"], 4)
        self.assertIsNone(physical["mouse"]["device"])
