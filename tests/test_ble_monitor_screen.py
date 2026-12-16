"""Check access labels, absent PCI functions and the VM display contract."""

import unittest

from harness import ble_monitor_screen as monitor
from harness.x86_ble import OPS


class MonitorScreenTests(unittest.TestCase):
    def test_map_distinguishes_peripheral_identity_from_control(self):
        rows = monitor.rows(0xA36D8086, 0xA3708086)
        self.assertEqual(rows[0][:3], ("USB HOST", "8086:A36D", "RADIO ONLY"))
        self.assertEqual(rows[6][:3], ("WI-FI", "8086:A370", "ID ONLY"))
        access = {name: action for name, _, action, _ in rows}
        self.assertEqual(access["KEYBOARD"], "LOCAL INPUT")
        self.assertEqual(access["DISK"], "NO ACCESS")
        self.assertEqual(access["VM RAM"], "READ / WRITE")
        self.assertEqual(access["CANVAS"], "DRAW")
        self.assertEqual(access["LOADER"], "USB UPDATE")

    def test_missing_and_unrecognized_devices(self):
        for missing in (0, 0xFFFFFFFF, 0x1234FFFF):
            rows = monitor.rows(missing, missing)
            for index in (0, 6):
                self.assertEqual(rows[index][1:3], ("NO ID", "UNKNOWN"))
        rows = monitor.rows(0x1234ABCD, 0x5678ABCD)
        self.assertEqual(rows[0][:3], ("PCI 14.0", "ABCD:1234", "UNKNOWN"))
        self.assertEqual(rows[6][:3], ("PCI 14.3", "ABCD:5678", "ID ONLY"))
        for bad in (-1, 1 << 32):
            with self.assertRaises(ValueError):
                monitor.screen(0xA36D8086, bad)

    def test_display_program_stays_small_and_leaves_the_pad_alone(self):
        for usb, wifi in ((0xA36D8086, 0xA3708086), (0x7E7D8086, 0x7E408086),
                          (0x000D1B36, 0xFFFFFFFF), (0, 0)):
            with self.subTest(usb=usb, wifi=wifi):
                code, data = monitor.screen(usb, wifi)
                self.assertIsInstance(code, bytes)
                self.assertIsInstance(data, bytes)
                self.assertLessEqual(len(code) + len(data), 3072)
                instructions = {OPS[op] for op in code[::4]}
                self.assertIn("plot", instructions)
                self.assertTrue(instructions.isdisjoint({"key", "putc", "store", "pci"}))
                self.assertEqual(OPS[code[-4]], "halt")
