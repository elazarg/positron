"""Exercise the wire and VM on a host, including builds without a Bluetooth radio."""

from __future__ import annotations

import asyncio
import ctypes
import os
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from harness import x86_ble as ble
from tools import build_x86, x86_ble_kit


class ProtocolTests(unittest.TestCase):
    def test_encoding_and_labels(self):
        self.assertEqual(
            ble.assemble("set r15 0xf00d\nloop: jz r15 loop\nhalt"),
            bytes.fromhex("01 f0 0df0 0a f0 0100 00000000"),
        )
        for text in (
            "",
            "plot r0",
            "again: again: halt",
            "x: halt\nx: halt",
            "jnz r1 missing",
            "jnz r1 1",
            "shl r0 32",
            "mul r0 r16",
            "set r2 -1",
            "halt 1",
            "halt\n" * 1025,
        ):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                ble.assemble(text)

    def test_fragments(self):
        for n in range(23, 152):
            packet = bytes(range(n))
            parts = list(ble.fragments(packet))
            self.assertEqual(b"".join(p[1:] for p in parts), packet)
            self.assertEqual([p[0] & 127 for p in parts], list(range(len(parts))))
            self.assertTrue(all(len(p) <= 20 and not (p[0] & 128) for p in parts[:-1]))
            self.assertTrue(parts[-1][0] & 128)

    def test_kit_refuses_changed_input(self):
        with tempfile.TemporaryDirectory() as path:
            (Path(path) / "ibt-17-0-1.sfi").write_bytes(b"other")
            with self.assertRaisesRegex(ValueError, "Unexpected Bluetooth firmware"):
                x86_ble_kit.inputs(Path(path))

    @unittest.skipUnless(os.name == "posix", "Linux key files")
    def test_local_key_mode_length_and_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private"
            path.write_bytes(bytes(16))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                ble.private_key(path)
            path.chmod(0o600)
            self.assertEqual(ble.private_key(path), bytes(16))
            link = path.with_name("alias")
            link.symlink_to(path)
            with self.assertRaises(OSError):
                ble.private_key(link)
            path.write_bytes(bytes(17))
            with self.assertRaises(ValueError):
                ble.private_key(path)

    def test_bleak_adapter_uses_requests_and_uncached_reads(self):
        writes = []

        class Client:
            async def write_gatt_char(self, uuid, part, *, response):
                writes.append((uuid, part, response))

            async def read_gatt_char(self, uuid, *, use_cached):
                return bytes([use_cached]) * 48

        link = ble.Bluetooth("fixture")
        link.client = Client()
        with patch.dict(
            "sys.modules", {"bleak.exc": type("Mock", (), {"BleakError": RuntimeError})}
        ):
            self.assertEqual(asyncio.run(link.transfer(bytes(23))), bytes(48))
        self.assertEqual(
            writes, [(ble.CHARACTERISTIC, part, True) for part in ble.fragments(bytes(23))]
        )


@unittest.skipUnless(
    os.name == "posix" and shutil.which("cc") and os.uname().machine == "x86_64",
    "host C checks require an x86-64 C compiler",
)
class MachineTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        so = Path(directory.name) / "machine.so"
        src = build_x86.SOURCE / "ble"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-shared",
                "-fPIC",
                "-o",
                so,
                src / "machine.c",
                src / "auth.c",
                src / "att.c",
                "-x",
                "c",
                "-",
            ],
            check=True,
            input=b"""
            #include <stdlib.h>
            void stop(unsigned int code) { abort(); }
            void plot(unsigned int x,unsigned int y) {}
            void authenticated(unsigned int n) {}
            unsigned int radio_identity(unsigned int x,unsigned int y) { return 0; }
        """,
        )
        cls.lib = ctypes.CDLL(str(so))
        cls.lib.exchange.argtypes = cls.lib.att.argtypes = (
            ctypes.c_char_p,
            ctypes.c_uint,
            ctypes.c_void_p,
        )
        cls.lib.seed_init.argtypes = (ctypes.c_char_p,)

    def setUp(self):
        self.key = os.urandom(16)
        self.lib.seed_init(self.key)
        self.lib.att_reset()
        self.op = ble.Operator(self, self.key)

    def call(self, packet, fn=None):
        buf = ctypes.create_string_buffer(176)
        n = (fn or self.lib.exchange)(packet, len(packet), buf)
        return buf.raw[:n]

    async def transfer(self, packet):
        return self.call(packet)

    async def test_request_and_reply_binding(self):
        await self.op.request()
        packet = ble.encode(self.key, 1, ble.WRITE, 11, b"hello")
        for i in range(len(packet)):
            damaged = bytearray(packet)
            damaged[i] ^= 1
            self.assertEqual(self.call(bytes(damaged)), b"")
        reply = self.call(packet)
        with self.assertRaises(ValueError):
            ble.decode(self.key, packet, reply[:-1] + bytes([reply[-1] ^ 1]))
        with self.assertRaises(ValueError):
            ble.decode(self.key, ble.encode(self.key, 1, ble.WRITE, 11, b"world"), reply)
        await self.op.request()
        self.assertEqual(self.call(packet), reply)
        self.assertEqual(await self.op.read(11, 5), b"hello")
        self.assertTrue(ble.decode(self.key, packet, self.call(packet)).rejected)

    async def test_memory_and_program_boundaries(self):
        await self.op.request()
        data = bytes(range(256)) * 2
        await self.op.write(65536 - len(data), data)
        self.assertEqual(await self.op.read(65536 - len(data), len(data)), data)
        for op, offset, data in (
            (ble.READ, 65535, b"\2"),
            (ble.WRITE, 65535, b"xy"),
            (ble.READ, 0, b"\x81"),
            (ble.APPEND, 5, b"data"),
            (255, 0, b""),
        ):
            with self.assertRaisesRegex(ValueError, "rejected"):
                await self.op.request(op, offset, data)
        code = ble.assemble("set r0 42\n" + "halt\n" * 1023)
        self.assertEqual((await self.op.install(code)).size, 4096)
        bad = b"\xff\0\0\0"
        await self.op.request(ble.BEGIN, data=bad)
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(ble.INSTALL, data=sha256(bad).digest())
        self.assertEqual((await self.op.request(ble.RUN)).value, 42)
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(ble.RUN)
        self.assertEqual((await self.op.request(ble.RESTART)).value, 0)

    async def test_fuel_and_state_carry(self):
        await self.op.request()
        await self.op.write(0, b"\x09")
        await self.op.install(ble.assemble("load r1 r0 0\nloop: add r0 r1\njnz r1 loop"))
        self.assertEqual((await self.op.request(ble.RUN)).value, 9 * 32768)
        self.assertEqual((await self.op.request(ble.RUN)).value, 9 * 65536)
        await self.op.install(ble.assemble("load r0 r0 0\nyield\naddi r0 r0 1\nhalt"))
        self.assertEqual((await self.op.request(ble.RUN)).value, 9)
        self.assertEqual((await self.op.request(ble.RUN)).value, 10)

    async def test_invalid_att_and_lost_fragment(self):
        for n in range(25):
            for opcode in range(256):
                raw = (bytes([opcode, 9, 0, 1, 0]) + bytes(20))[:n]
                self.assertLessEqual(len(self.call(raw, self.lib.att)), 23)
        parts = list(ble.fragments(ble.encode(self.key, 1, ble.WRITE, 32, bytes(128))))

        def write(p):
            return self.call(b"\x12\x09\0" + p, self.lib.att)

        self.assertEqual(write(parts[0]), b"\x13")
        self.assertEqual(write(parts[2])[0], 1)
        self.assertEqual(write(parts[1])[0], 1)
        self.assertEqual((await self.op.request()).next, 1)

    async def test_unknown_tail_needs_sync(self):
        class Down:
            async def transfer(self, packet):
                raise TimeoutError()

            async def reconnect(self):
                pass

        await self.op.request()
        self.op.transport = Down()
        with self.assertRaisesRegex(ConnectionError, "unknown"):
            await self.op.request(ble.WRITE, 0, b"x")
        with self.assertRaisesRegex(ValueError, "status"):
            await self.op.request(ble.WRITE, 0, b"x")
