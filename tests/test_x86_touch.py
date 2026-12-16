"""Exercise the public-key check and packaging without a radio or a real signing key."""

import ctypes
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import x86_touch as touch
from tools import build_x86, live_x86, x86_release


@unittest.skipUnless(
    os.name == "posix" and shutil.which("openssl") and shutil.which("cc"),
    "OpenSSL and C",
)
class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.key = self.path / "release.pem"
        live_x86.generate(self.key)

    def test_key_is_private_and_never_replaced(self):
        public = live_x86.public(self.key)
        self.assertEqual(len(public), 256)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            live_x86.generate(self.key)
        self.assertEqual(live_x86.public(self.key), public)
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            live_x86.sign(self.key, bytes(56))

    def test_medium_only_receives_public_key_and_signed_file(self):
        root = self.path / "usb"
        config = root / "EFI/POSITRON"
        config.mkdir(parents=True)
        (config / "AUDIO.KEY").write_bytes(os.urandom(16))
        with (
            patch.object(Path, "is_mount", return_value=True),
            patch.object(x86_release, "key_path", return_value=self.key),
        ):
            x86_release.export(root, provision=True)
            self.assertEqual(
                (config / "UPDATE.PUB").read_bytes(), live_x86.public(self.key)
            )
            with self.assertRaises(ValueError):
                x86_release.export(root, provision=True)
            with patch.object(x86_release, "release", return_value=b"signed fixture"):
                x86_release.export(root)
            self.assertEqual((root / "POSITRON.LIV").read_bytes(), b"signed fixture")
            (config / "UPDATE.PUB").write_bytes(bytes(256))
            with self.assertRaises(ValueError):
                x86_release.export(root)
        for file in root.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"PRIVATE KEY", file.read_bytes())

    def test_rfc8017_exact_padding_and_header(self):
        target = self.path / "test.so"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-fPIC",
                "-shared",
                "-I",
                str(build_x86.SOURCE),
                str(build_x86.SOURCE / "ble/auth.c"),
                "-x",
                "c",
                "-",
                "-o",
                str(target),
            ],
            input=b"""
#include "ble/seed.h"
#include <stdlib.h>
void stop(u32 n) { abort(); }
u8 modulus[257];
static u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }
#include "touch/verify.h"
int valid(const u8 *key, const u8 *p) {
    copy(modulus,key,256);
    return verified_release(p);
}
""",
            check=True,
        )
        valid = ctypes.CDLL(str(target)).valid
        valid.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        public = live_x86.public(self.key)
        header = os.urandom(56)
        signature = live_x86.sign(self.key, header)
        self.assertEqual(valid(public, header + signature), 1)
        for index in (0, 8, 12, 16, 24, 55, 56, 57, 257, 311):
            changed = bytearray(header + signature)
            changed[index] ^= 1
            self.assertEqual(valid(public, bytes(changed)), 0)
        for invalid in (bytes(256), public, bytes([255]) * 256):
            self.assertEqual(valid(public, header + invalid), 0)
        # Use OpenSSL to sign a block whose padding is one byte short.
        n = int.from_bytes(public, "big")
        malformed = bytearray(
            pow(int.from_bytes(signature, "big"), 65537, n).to_bytes(256, "big")
        )
        malformed[203] = 0
        wrong = subprocess.check_output(
            [
                "openssl",
                "pkeyutl",
                "-decrypt",
                "-inkey",
                str(self.key),
                "-pkeyopt",
                "rsa_padding_mode:none",
            ],
            input=bytes(malformed),
        )
        self.assertEqual(valid(public, header + wrong), 0)


class WireTests(unittest.TestCase):
    def test_fixed_inventory_and_pointer_layout(self):
        data = (
            struct.pack("<6I", 0xA3688086, 0, 0, 0, 1, 2)
            + b"ELAN0504"
            + bytes(40)
            + struct.pack("<14I", *range(14))
        )
        view = touch.unpack(data)
        self.assertEqual(view["controllers"][0], "8086:A368")
        self.assertEqual(view["names"], ["ELAN0504"])
        self.assertEqual(view["last_size"], 13)
        with self.assertRaises(struct.error):
            touch.unpack(data[:-1])
