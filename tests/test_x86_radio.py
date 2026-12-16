"""Exercise the freestanding parser on synthetic inputs without executing port I/O."""
import ctypes
from hashlib import sha256
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bench import wifi_probe
from tools import build_x86, x86_radio


class Staging(unittest.TestCase):
    def test_offline_radio_records(self):
        header = struct.pack("<II64xII8x", 0, 0x0a4c5749, 46, 0x7e3e4b69)
        version = record(36, header[72:84])
        runtime = record(19, bytes(5))
        valid = header + version + runtime
        self.assertEqual(wifi_probe.inspect_ucode(valid),
                         dict(api=46, build="7e3e4b69", runtime_records=1))
        for bad in (valid[:-1], valid + b"x", valid + version, valid[1:], header + version,
                    header + runtime, header + record(36, bytes(12)) + runtime,
                    valid + record(19, b"x"), valid + struct.pack("<II", 0, 0xffffffff)):
            with self.assertRaises(ValueError):
                wifi_probe.inspect_ucode(bad)

    def test_exact_build_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            files = {"WIFI.UC": ("local", sha256(b"example").hexdigest())}
            with patch.object(x86_radio, "FILES", files):
                (root/"local").write_bytes(b"bad")
                with self.assertRaises(ValueError):
                    x86_radio.stage(root/"out", root)
                self.assertFalse((root/"out").exists())
                (root/"local").write_bytes(b"example")
                x86_radio.stage(root/"out", root)
                self.assertEqual((root/"out/WIFI.UC").read_bytes(), b"example")
                with self.assertRaises(FileExistsError):
                    x86_radio.stage(root/"out", root)


def record(kind, payload):
    return struct.pack("<II", kind, len(payload)) + payload + bytes(-len(payload) % 4)


@unittest.skipUnless(platform.machine() == "x86_64" and shutil.which("cc"), "requires x86-64 cc")
class Radio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as path:
            lib = Path(path)/"radio.so"
            subprocess.run(["cc", "-DOPERATOR_LINK", "-shared", "-fPIC", "-O2", "-o", lib,
                            build_x86.SOURCE/"radio.c"], check=True)
            cls.radio = ctypes.CDLL(str(lib))
            cls.radio.radio_parse.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_int]

    def test_exact_board(self):
        for n in range(4):
            fields = [0x7e408086, 0x02800020, 0x00908086]
            if n:
                fields[n-1] ^= 1
            self.assertEqual(self.radio.radio_match(*fields), n == 0)
            config = struct.pack("<I4xI32xI", *fields)
            if n:
                with self.assertRaises(ValueError):
                    x86_radio.inventory(config)
            else:
                self.assertEqual(x86_radio.inventory(config)["pci"], "8086:7e40")

    def check_records(self, data, pnvm, offset):
        size = len(data)
        self.assertEqual(self.radio.radio_parse(data, size, pnvm), 1)
        for cut in (0, 1, size-1):
            self.assertFalse(self.radio.radio_parse(data[:cut], cut, pnvm))
        for length in (0, 1, 0xffffffff, size):
            broken = data[:offset+4] + struct.pack("<I", length) + data[offset+8:]
            self.assertFalse(self.radio.radio_parse(broken, size, pnvm))

    def test_ucode(self):
        data = struct.pack("<II64xII8x", 0, 0x0a4c5749, 89, 0x123cf747)
        data += record(36, struct.pack("<III", 89, 0x123cf747, 0))
        data += record(19, bytes(5))*60
        data += record(0, bytes(1752652-len(data)-8))
        self.check_records(data, False, 88)
        self.assertFalse(self.radio.radio_parse(b"X"+data[1:], len(data), False))

    def test_pnvm(self):
        data = (record(64, bytes(12)) + record(62, struct.pack("<I", 0x472fbe9b))
                + record(19, bytes(4))*2)*4
        data += record(0, bytes(55096-len(data)-8))
        self.check_records(data, True, 0)
