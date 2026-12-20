"""Cross-check guest OVMF boot selections from disposable pflash bytes."""

import struct
import unittest
from unittest.mock import Mock

from bench.boot_cycle import ovmf, stall


def variable(name, data, state=0x3F, vendor=ovmf.GLOBAL):
    name = (name + "\0").encode("utf-16le")
    entry = ovmf.HEADER.pack(0x55AA, state, 0, 7, len(name), len(data), vendor)
    entry += name + data
    return entry + b"\xff" * (-len(entry) % 4)


def snapshot(*items, path=ovmf.USB_PATH, order=b"\2\0"):
    prefix = bytearray(72)
    prefix[40:44] = b"_FVH"
    struct.pack_into("<H", prefix, 48, len(prefix))
    option = struct.pack("<IH", 1, len(path)) + "example\0".encode("utf-16le") + path
    data = variable("BootOrder", order) + variable("Boot0002", option) + b"".join(items)
    store = ovmf.STORE + struct.pack("<IBB6x", 28 + len(data) + 64, 0x5A, 0xFE)
    return bytes(prefix) + store + data + b"\xff" * 64


class BootVariables(unittest.TestCase):
    def test_halt_needs_a_program_counter_and_halted_cpu(self):
        monitor = Mock()
        for report in ("RIP=123 HLT=0", "HLT=1"):
            monitor.execute.return_value = report
            with self.assertRaises(TimeoutError):
                stall.halted_pc(monitor)
        monitor.execute.side_effect = ["RIP=123 HLT=0", "RIP=124 HLT=1"]
        self.assertEqual(stall.halted_pc(monitor, timeout=2), "124")

    def test_active_deleted_and_other_vendor_selections(self):
        pending = variable("BootNext", b"\2\0")
        old = variable("BootNext", b"\3\0", state=0x3C)
        other = variable("BootNext", b"\1\0", vendor=bytes(16))
        before = {"usb": 2, "order": [2], "next": None}
        self.assertEqual(ovmf.selection(snapshot(old, other)), before)
        self.assertEqual(
            ovmf.selection(snapshot(old, other, pending)), before | {"next": 2}
        )

    def test_refuse_uncertain_or_incomplete_captures(self):
        pending = variable("BootNext", b"\2\0")
        for malformed in (
            snapshot(pending, pending),
            snapshot(variable("BootNext", b"\2\0", state=0x3E)),
            snapshot(variable("BootNext", b"\2")),
            snapshot(order=b"\2\0\2\0"),
            snapshot(order=b"\2\0\3\0"),
            snapshot(path=ovmf.USB_PATH[:-6] + b"\1\0" + ovmf.USB_PATH[-4:]),
            snapshot(pending)[:-1],
            snapshot()[:-1] + b"x",
            bytes(128),
        ):
            with self.assertRaises(ValueError):
                ovmf.selection(malformed)
