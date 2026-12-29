"""Exercise the wire and VM on a host, including builds without a Bluetooth radio."""

from __future__ import annotations

import asyncio
import ctypes
import importlib.util
import os
import random
import shutil
import socket
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from bench import ble_remote, ble_timing
from harness import ble_monitor as monitor, x86_ble as ble
from tools import build_x86, x86_audio_pair, x86_ble_kit


class ProtocolTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Linux provisioning")
    def test_audio_pair_creates_private_matching_keys_and_never_replaces_either(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            x86_audio_pair, "check_volume", return_value=-1
        ):
            volume = Path(tmp) / "usb"
            local = Path(tmp) / "config/audio.key"
            target = volume / "EFI/POSITRON/AUDIO.KEY"
            target.parent.mkdir(parents=True)
            x86_audio_pair.provision(volume, local)
            key = ble.private_key(local)
            self.assertEqual(key, target.read_bytes())
            with self.assertRaises(ValueError):
                x86_audio_pair.provision(volume, local.with_name("another"))
            target.unlink()
            with self.assertRaises(ValueError):
                x86_audio_pair.provision(volume, local)
            self.assertFalse(target.exists())
            self.assertEqual(key, ble.private_key(local))

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional audio decoder")
    def test_audio_delay_noise_drift_and_wrong_key(self):
        import numpy as np

        root = bytes(range(16))
        nonce = bytes(reversed(root))
        key = ble.tag(root, b"POS1\x01" + nonce)
        check = ble.tag(root, b"POS1\x02" + nonce)[:4]
        data = bytes.fromhex("0f4b1e69") + nonce + check
        for length in (1264, 1280, 1296):
            syms = [int(c, 16) for c in data.hex()]
            hz = np.repeat(1000 + 100 * np.array(syms), length)
            signal = 4000 * np.sin(2 * np.pi * np.cumsum(hz) / 16000)
            signal = np.pad(signal, (7017, 2345))
            signal += np.random.default_rng(7).normal(0, 2500, len(signal))
            pcm = signal.astype("<i2").tobytes()
            self.assertEqual(ble.decode_tones(pcm, root), key)
            self.assertIsNone(ble.decode_tones(pcm, bytes(16)))
            self.assertIsNone(ble.decode_tones(pcm[:-24000], root))
        self.assertIsNone(ble.decode_tones(bytes(192000), root))

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional audio decoder")
    def test_ultrasonic_reception_with_an_erased_note(self):
        from bench.ble_reception import trial

        counts = trial()
        self.assertEqual(counts["improved"], counts["frames"])
        self.assertEqual(counts["wrong_key_rejected"], counts["frames"])
        self.assertIsNone(ble.decode_audio(bytes(576000), bytes(16)))

    def test_audio_closes_microphone_on_success_cancel_and_error(self):
        with patch.dict("sys.modules", {"numpy": Mock()}), patch.object(
            ble, "private_key", return_value=bytes(16)
        ), patch("subprocess.Popen") as popen, patch("select.select", return_value=([1], [], [])), \
                patch.object(ble, "decode_audio") as decode, patch("builtins.print"):
            mic = popen.return_value.__enter__.return_value
            mic.stdout.read.return_value = bytes(8192)
            decode.return_value = bytes(range(16))
            self.assertEqual(ble.audio_key(None), decode.return_value)
            decode.side_effect = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                ble.audio_key(None)
            mic.stdout.read.return_value = b""
            with self.assertRaises(OSError):
                ble.audio_key(None)
            self.assertEqual(mic.terminate.call_count, 3)
            self.assertEqual(mic.wait.call_count, 3)

    def test_camera_key_is_one_exact_hex_symbol(self):
        decoder = Mock()
        key = bytes(range(16))
        symbol = key.hex().upper().encode()
        with patch.dict("sys.modules", {"zxingcpp": decoder}):
            for codes, expected in [
                ([], None),
                ([symbol], key),
                ([symbol, symbol], None),
                ([symbol[:-1]], None),
                ([symbol + b"\n"], None),
                ([b"https://example.org"], None),
                ([bytes(32)], None),
            ]:
                decoder.read_barcodes.return_value = [Mock(bytes=value) for value in codes]
                self.assertEqual(ble.frame_key(object()), expected)

    def test_camera_closes_on_success_cancel_and_error(self):
        cv = Mock()
        device = cv.VideoCapture.return_value
        frame = Mock(shape=(720, 1280, 3))
        device.read.return_value = True, frame
        cv.getWindowProperty.return_value = 1
        with patch.dict("sys.modules", {"cv2": cv}), patch.object(ble, "frame_key") as reader:
            reader.return_value = bytes(range(16))
            self.assertEqual(ble.camera_key(0), reader.return_value)
            cv.waitKey.return_value = 27
            with self.assertRaises(KeyboardInterrupt):
                ble.camera_key(0)
            device.read.return_value = False, None
            with self.assertRaises(OSError):
                ble.camera_key(0)
        self.assertEqual(device.release.call_count, 3)
        self.assertEqual(cv.destroyAllWindows.call_count, 2)

    def test_encoding_and_labels(self):
        self.assertEqual(
            ble.assemble("set r15 0xf00d\nloop: jz r15 loop\nhalt"),
            bytes.fromhex("01 f0 0df0 0a f0 0100 00000000"),
        )
        for text in (
            "",
            "plot r0",
            "screen r0 r1",
            "span r0 r1 0",
            "span r0 r1 65",
            "again: again: halt",
            "x: halt\nx: halt",
            "jnz r1 missing",
            "jnz r1 1",
            "shl r0 32",
            "mul r0 r16",
            "set r2 -1",
            "halt 1",
            "key",
            "putc r0 r1",
            "halt\n" * 1025,
        ):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                ble.assemble(text)

    def test_reset_timing_uses_first_access_after_guest_reset(self):
        reset = "2026-12-16T12:00:00.000000Z usb_xhci_oper_write off 0x0000, val 0x00000002"
        poll = "2026-12-16T12:00:00.002001Z usb_xhci_oper_read off 0x0000, ret 0x00000000"
        config = "2026-12-16T12:00:00.003000Z usb_xhci_oper_write off 0x0038, val 0x00000001"
        firmware = [reset, poll, config.replace("0x00000001", "0x00000040")]
        trace = [*firmware, reset, poll, config]
        self.assertEqual(ble_timing.reset_gap("\n".join(trace)), 2001)
        for events in ([], firmware, trace[:-1], [reset, config, poll]):
            with self.assertRaises(ValueError):
                ble_timing.reset_gap("\n".join(events))
        early = poll.replace("002001", "000020")
        self.assertEqual(ble_timing.reset_gap(f"{reset}\n{early}\n{poll}\n{config}"), 20)
        with (
            patch.object(ble_timing.build_x86, "verified_image", return_value=b"image"),
            patch.object(ble_timing.x86_media, "_read_loader", return_value=b"efi"),
            patch.object(ble_timing, "measure", return_value=(999, None)),
            self.assertRaisesRegex(ValueError, "only 999 us"),
        ):
            ble_timing.trial("tcg", False)

    def test_fragments(self):
        for n in range(23, 24 + ble.UPLOAD):
            packet = bytes(i % 256 for i in range(n))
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
            with ble.key_session(path):
                with self.assertRaises(BlockingIOError), ble.key_session(path):
                    self.fail("Second cooperative controller obtained the same key")
            with ble.key_session(path) as key:
                self.assertEqual(key, bytes(16))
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

    def test_disconnect_error_reaches_the_same_boundary_as_a_failed_transfer(self):
        link = ble.Bluetooth("fixture")
        client = link.client = AsyncMock()
        client.disconnect.side_effect = [RuntimeError("BlueZ unavailable"), None]
        with patch.dict(
            "sys.modules", {"bleak.exc": type("Mock", (), {"BleakError": RuntimeError})}
        ):
            with self.assertRaises(ConnectionError):
                asyncio.run(link.close())
            # The next reconnect closes the previous client before opening a new one.
            asyncio.run(link.close())
        self.assertEqual(client.disconnect.await_count, 2)
        self.assertIsNone(link.client)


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
                src / "qr.c",
                "-DBLE_BOOT",
                "-I",
                str(src.parent),
                "-x",
                "c",
                "-",
            ],
            check=True,
            input=b"""
            #include <stdlib.h>
            void stop(unsigned int code) { abort(); }
            #include "keyboard.c"
            u64 ticks_per_ms = 3000000;
            void phase(const char *label, u32 detail) {}
            int scan(int mode, int byte) {
                translated = mode;
                return decode(byte);
            }
            static unsigned char output;
            static char line[1024];
            static unsigned used;
            void console_byte(unsigned char c) {
                output = c;
                if (used < sizeof(line) - 1) line[used++] = c;
            }
            const char *take_output(void) {
                line[used] = 0;
                used = 0;
                return line;
            }
            int last_output(void) { return output; }
            void plot(unsigned int x,unsigned int y) {}
            u32 local_only;
            static u32 width = 640, height = 384, fb[800][1600];
            void geometry(u32 w, u32 h) { width=w; height=h; }
            u32 dimensions(void) { return height<<16 | width; }
            void span(u32 xy,u32 color,u32 length) {
                u32 x=xy&65535, y=xy>>16;
                if (x>=width || y>=height || !length || length>64) abort();
                for (u32 i=0; i<length && x+i<width; ++i) fb[y][x+i]=color;
            }
            u32 dot(u32 x, u32 y) { return fb[y][x]; }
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
        cls.lib.take_output.restype = ctypes.c_char_p

    def setUp(self):
        self.key = os.urandom(16)
        self.lib.seed_init(self.key)
        self.lib.att_reset()
        self.op = ble.Operator(self, self.key)

    def test_qr_matches_version_2_m_alphanumeric_mask_zero(self):
        # Independent matrix from qrcode 8.2 for a deterministic public vector.
        matrix = ctypes.create_string_buffer(625)
        self.lib.key_qr.argtypes = ctypes.c_char_p, ctypes.c_void_p
        self.lib.key_qr.restype = None
        self.lib.key_qr(bytes(range(16)), matrix)
        self.assertEqual(
            sha256(bytes(x & 1 for x in matrix.raw)).hexdigest(),
            "5b5201808d27b6f82fa0c62c957b0da3b3dd61344bd130db779c4c685875ba09",
        )

    def call(self, packet, fn=None):
        buf = ctypes.create_string_buffer(176)
        n = (fn or self.lib.exchange)(packet, len(packet), buf)
        return buf.raw[:n]

    async def transfer(self, packet):
        return self.call(packet)

    async def test_live_terminal_compiles_rules_and_reuses_them_locally(self):
        from harness.live.bridge import Bridge
        from harness.live.shell import signed

        class Link:
            transfer = self.transfer

            async def reconnect(link):
                self.lib.att_reset()

        await self.op.request()
        await self.op.write(0x8000, bytes(8192))
        old = ble.assemble("halt")
        await self.op.install(old)
        before = await self.op.request(ble.RUN)
        bridge = Bridge(ble.Operator(Link(), self.key))
        with self.assertRaisesRegex(ValueError, "previous"):
            await bridge.install("0" * 64, before.next)
        await self.op.write(0x9fff, b"X")
        with self.assertRaisesRegex(ValueError, "Startup check failed"):
            await bridge.install(sha256(old).hexdigest(), self.op.state.next)
        self.assertEqual((await self.op.program()).digest, sha256(old).digest())
        self.assertEqual(await self.op.read(0x9fff, 1), b"X")
        before = await self.op.write(0x9fff, b"\0")
        await bridge.install(sha256(old).hexdigest(), before.next)
        self.lib.take_output()
        self.lib.local_pause()
        self.assertEqual(await bridge.step(), "paused")
        await bridge.op.request(ble.RUN)
        self.assertEqual(await bridge.step(), "ready")

        async def line(text, local, expected):
            number = bridge.op.state.next
            for ch in text + "\n":
                self.lib.local_key(ord(ch))
            self.assertEqual(await bridge.step(), "ready" if local else "answered", text)
            self.assertEqual(bridge.op.state.next, number + (0 if local else 3))
            printed = self.lib.take_output().decode("ascii")
            self.assertTrue(printed.endswith(("\nP " if local else "\nT ") + expected + "\n> "),
                            repr(printed))

        for x, y in [(6, 7), (7, 8), (0, 0), (2147483648, 1), (1, 4000000000)]:
            await line(f"{x}*{y}", x != 6, str(signed(x*y)))
        await line("7-11", True, "-4")
        await line("10+23", True, "33")
        await line("2+3*4", False, "14")
        await line("sum 7 13", False, "20")
        await line("sum 7 13 29 42", True, "91")
        await line("f(x)=x*x+1", False, "Defined f\nTry f 7")
        for x in [0, 1, 9, 1024, 65535, 4294967295]:
            await line(f"f {x}", True, str(signed(x*x+1)))
            await line(f"f({x})", True, str(signed(x*x+1)))
        await line("f(x)=3-5*x", False, "Defined f\nTry f 7")
        await line("f 7", True, "-32")
        for cmd, output in [("rev AbZ", "ZbA"), ("echo AbZ", "AbZ"), ("len AbZ", "3"),
                            ("upper AbZ", "ABZ"), ("lower AbZ", "abz")]:
            await line(cmd, False, output)
            await line("\t", True, output)
        await line("echo hello > msg", False, "Saved msg")
        await line("cat msg", False, "hello")
        await line("len " + "a" * 76 + "extra", True, "76")
        await line("sum 2 9\b3", True, "5")
        for ch in "exit\n":
            self.lib.local_key(ord(ch))
        self.assertEqual(await bridge.step(), "closed")
        self.assertEqual(await bridge.op.read(0x8000, 8192), bytes(8192))

        # Start again after exit. Fill every slot, then exercise maximum
        # degree, 14-character names, long inputs and saturated meters.
        await bridge.install(bridge.term.digest.hex(), bridge.op.state.next)
        self.lib.take_output()
        for i in range(32):
            name = f"functionname{i:02d}"
            for ch in f"{name}(x)={i+1}*x^10-762*x^3+107\n":
                self.lib.local_key(ord(ch))
            self.assertEqual(await bridge.step(), "answered")
            self.assertIn(b"\nT Defined ", self.lib.take_output())
        rng = random.Random(64)
        for _ in range(1000):
            i, x = rng.randrange(32), rng.randrange(10**64)
            value = ctypes.c_int32((i+1)*x**10 - 762*x**3 + 107).value
            await line(f"functionname{i:02d}({x})", True, str(value))
        self.assertEqual(bridge.local_meter, 32)
        for ch in "exit\n":
            self.lib.local_key(ord(ch))
        self.assertEqual(await bridge.step(), "closed")

    async def test_full_width_input_and_output(self):
        from harness.live.bridge import Bridge
        from harness.live.font import FONT

        class Link:
            can_stream = True
            transfer = self.transfer

            async def reconnect(link):
                self.lib.att_reset()

        await self.op.request()
        await self.op.write(0x8000, bytes(8192))
        previous = ble.assemble("halt")
        await self.op.install(previous)
        before = await self.op.request(ble.RUN)
        self.addCleanup(self.lib.geometry, 640, 384)
        for width, height in [(544, 368), (640, 384), (960, 524), (1366, 752)]:
            self.lib.geometry(width, height)
            bridge = Bridge(ble.Operator(Link(), self.key))
            await bridge.install(sha256(previous).hexdigest(), before.next, wide=True)
            self.assertTrue(bridge.op.fast)
            self.assertGreater(bridge.install_bytes_per_s, 0)
            cols = (width - 30) // 12
            rows = len(range(60, height - 45, 20))
            self.assertEqual(self.lib.dot(40, 116), 0x61ddeb)

            def type_keys(line):
                for c in line:
                    self.lib.local_key(ord(c))

            def check_text(row, line, color, start=0):
                for i, c in enumerate(line, start):
                    x, y = 16 + (i % cols)*12, 60 + ((row + i//cols) % rows)*20
                    base = 8 * (ord(c)-32)
                    for dy, bits in enumerate(FONT[base:base+7]):
                        for dx in range(5):
                            actual = self.lib.dot(x+2*dx, y+2*dy)
                            self.assertEqual(actual, color if bits & (16 >> dx) else 0x071521,
                                             (width, i, x, y, c))

            type_keys("upper hello\n")
            self.assertEqual(await bridge.step(), "answered")
            check_text(3, "T HELLO", 0x61ddeb)
            before_local = bridge.op.state.next
            line = "upper " + "ab"*37
            boundary = min(cols-2, len(line))
            type_keys(line[:boundary-1] + "x\b" + line[boundary-1:] + "ignored")
            check_text(4, "> ", 0x61ddeb)
            check_text(4, line, 0xeff7ff, start=2)
            type_keys("\n")
            self.assertEqual(await bridge.step(), "ready")
            check_text(4 + 1 + 82//cols, "P " + line[6:].upper(), 0x60e6ad)
            for _ in range(12):
                type_keys("\t\n")
                self.assertEqual(await bridge.step(), "ready")
            self.assertEqual(bridge.local_meter, 13)
            self.assertEqual(bridge.op.state.next, before_local)
            type_keys("clear\n")
            self.assertEqual(await bridge.step(), "answered")
            self.assertEqual(self.lib.dot(40, 76), 0x61ddeb)
            type_keys("exit\n")
            self.assertEqual(await bridge.step(), "closed")
            self.assertEqual(await bridge.op.read(32768, 8192), bytes(8192))
            previous, before = bridge.term.code, bridge.op.state

    async def test_only_sequenced_attestation_can_change_a_trial_proof(self):
        await self.op.request()
        previous = ble.assemble("set r0 7\nhalt")
        await self.op.install(previous)
        code = ble.assemble("set r0 5\nyield\nhalt")
        await self.op.stage(code)
        trial = await self.op.request(ble.TRY, data=sha256(code).digest())
        probe = ble.encode(self.key, 0, ble.SYNC, ble.UPLOAD, bytes(16))
        tag = self.call(probe)[-16:]
        for op, data in ((ble.CONFIRM, bytes(16)), (ble.RUN, b""), (ble.WRITE, b"x"),
                         (ble.CONFIRM, tag), (ble.WRITE_RUN, b"x"),
                         (ble.READ, b"\1"), (ble.INSTALL, bytes(32)), (ble.RESTART, b""),
                         (ble.TRY, bytes(32)), (ble.BEGIN, code), (ble.ABORT, b"x")):
            with self.assertRaisesRegex(ValueError, "rejected"):
                await self.op.request(op, data=data)
            self.assertEqual(self.op.state.next, trial.next)
        self.assertTrue((await self.op.program()).pending)
        self.assertIsNone(self.op._proof)
        for offset, data in ((1, bytes(16)), (0, bytes(15))):
            with self.assertRaisesRegex(ValueError, "rejected"):
                await self.op.request(ble.ATTEST, offset, data)
            self.assertEqual(self.op.state.next, trial.next)
        attested = await self.op.attest()
        self.assertEqual(attested.next, trial.next + 1)
        first = self.op._proof
        state, health = await monitor.sample(self.op)
        self.assertEqual((state.next, state.receipt), (attested.next, attested.receipt))
        self.assertEqual(self.op._proof, first)
        self.assertTrue(health["trial_pending"])
        self.assertEqual(health["program_sha256"], sha256(code).hexdigest())
        with self.assertRaisesRegex(ValueError, "trial"):
            await monitor.draw(self.op, state, health, state.next)
        await self.op.attest()
        self.assertNotEqual(self.op._proof, first)
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(ble.CONFIRM, data=first)
        await self.op.request(ble.ABORT)
        self.assertEqual(await self.op.program(), ble.Program(False, "aborted", sha256(previous).digest()))
        await self.op.stage(code)
        await self.op.request(ble.TRY, data=sha256(code).digest())
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(ble.CONFIRM, data=first)
        await self.op.attest()
        proof = self.op._proof
        await monitor.sample(ble.Operator(self.op.transport, self.key))
        packet = ble.encode(self.key, self.op.state.next, ble.CONFIRM, 0, proof)
        ack = self.call(packet)
        self.assertFalse(ble.decode(self.key, packet, ack).rejected)
        self.assertEqual(self.call(packet), ack)
        self.assertEqual(await self.op.program(), ble.Program(False, "confirmed", sha256(code).digest()))
        self.assertEqual((await self.op.request(ble.RUN)).state, "halted")

    async def test_trial_preserves_prior_ram_and_rejects_early_io(self):
        await self.op.request()
        await self.op.install(ble.assemble("set r0 27\nset r15 15\nyield\nadd r0 r15\nhalt"))
        ram = bytes(range(256)) * 256
        await self.op.write(0, ram)
        await self.op.request(ble.RUN)
        earlier = self.lib.last_output()
        prefix = "set r0 222\nstore r0 r1 0\nstore r0 r1 65535\n"
        for action in ("putc r0", "key r0", "plot r0 r1", "pci r0 r1 0", "screen r0", "span r0 r1 64"):
            with self.assertRaisesRegex(ValueError, "early I/O"):
                await self.op.replace(ble.assemble(prefix + action + "\nhalt"), 222)
            self.assertEqual((self.op.state.pc, self.op.state.value), (3, 27))
        self.assertEqual(self.lib.last_output(), earlier)
        self.assertEqual(await self.op.read(0, len(ram)), ram)
        self.assertEqual((await self.op.request(ble.RUN)).value, 42)
        await self.op.replace(ble.assemble(prefix + "halt"), 222)
        self.assertEqual(await self.op.read(0, len(ram)), b"\xde" + ram[1:-1] + b"\xde")
        await self.op.write(0, bytes(len(ram)))

    async def test_trial_will_not_displace_program_input(self):
        await self.op.request()
        await self.op.install(ble.assemble("key r0\nhalt"))
        waiting = await self.op.request(ble.RUN)
        code = ble.assemble("halt")
        with self.assertRaisesRegex(ValueError, "local input"):
            await self.op.replace(code, 0)
        self.assertEqual(self.op.state.next, waiting.next)
        await self.op.stage(code)
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(ble.TRY, data=sha256(code).digest())
        self.assertEqual(self.op.state.state, "waiting")
        self.lib.local_key(65)
        self.assertEqual((await self.op.request()).value, 65)

    async def test_expired_proof_cannot_commit_after_timeout(self):
        await self.op.request()
        initial = ble.assemble("set r0 41\nhalt")
        await self.op.install(initial)
        code = ble.assemble("halt")
        await self.op.stage(code)
        await self.op.request(ble.TRY, data=sha256(code).digest())
        self.assertTrue((await self.op.program()).pending)
        await self.op.attest()
        clock = ctypes.c_uint64.in_dll(self.lib, "ticks_per_ms")
        previous = clock.value
        try:
            clock.value = 1
            with self.assertRaisesRegex(ValueError, "rejected"):
                await self.op.request(ble.CONFIRM, data=self.op._proof)
        finally:
            clock.value = previous
        self.assertEqual(await self.op.program(), ble.Program(False, "timeout", sha256(initial).digest()))
        self.assertEqual((await self.op.request(ble.RUN)).value, 41)

    async def test_monitor_is_read_only_even_with_program_input_and_a_pending_upload(self):
        await self.op.request()
        await self.op.install(ble.assemble("set r0 43210\nkey r1\nhalt"))
        await self.op.request(ble.RUN)
        pending = await self.op.request(ble.BEGIN, data=ble.assemble("halt"))
        current, health = await monitor.sample(self.op)
        self.assertEqual((current.next, current.receipt), (pending.next, pending.receipt))
        self.assertEqual((current.state, current.staged), ("waiting", 4))
        self.assertEqual(len(current.data), 128)
        self.assertNotIn(self.key, current.data)
        public = monitor.summary(current, health)
        self.assertFalse({"value", "receipt", "data"}.intersection(public))
        self.assertNotIn("43210", str(public))
        with self.assertRaisesRegex(ValueError, "pending upload"):
            await monitor.draw(self.op, current, health, current.next)
        self.assertEqual((await self.op.request()).next, pending.next)
        self.lib.local_key(65)
        current, _ = await monitor.sample(self.op)
        self.assertEqual((current.state, current.staged), ("halted", 4))
        self.assertEqual(current.receipt, pending.receipt)

    async def test_monitor_rejects_bad_or_unrecognized_reports_and_supports_old_status(self):
        state = await self.op.request()
        self.assertEqual(state.data, monitor.VERSION)
        legacy = ble.State(1, 0, "empty", 0, 0, 0, 0, bytes(16), b"")
        link = Mock(request=AsyncMock(return_value=legacy))
        self.assertEqual(await monitor.sample(link), (legacy, None))
        link.request.assert_awaited_once_with()
        link.request.return_value = Mock(data=b"future")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            await monitor.sample(link)
        challenge = os.urandom(16)
        for seq, offset, body in ((0, 2, challenge), (1, 1, challenge), (0, 1, challenge[:-1])):
            self.assertEqual(self.call(ble.encode(self.key, seq, ble.SYNC, offset, body)), b"")
        query = ble.encode(self.key, 0, ble.SYNC, 1, challenge)
        self.assertEqual(self.call(query[:-1] + bytes([query[-1] ^ 1])), b"")
        reply = self.call(query)
        data = ble.decode(self.key, query, reply).data
        old = monitor.VERSION_1 + data[4:88]
        self.assertNotIn("program_sha256", monitor.unpack_health(old))
        self.assertEqual(monitor.unpack_health(ble.LEGACY_TRIAL + data[4:]), monitor.unpack_health(data))
        for position in (88, 92):
            with self.assertRaises(ValueError):
                monitor.unpack_health(data[:position] + b"\xff" + data[position + 1:])
        with self.assertRaisesRegex(ValueError, "Unauthenticated"):
            ble.decode(self.key, query, reply[:-1] + bytes([reply[-1] ^ 1]))
        for bad in (data[:-1], data + b"0", bytes(len(data)), data[:68] + bytes([255]) + data[69:]):
            with self.assertRaises(ValueError):
                monitor.unpack_health(bad)

    async def test_map_requires_disposable_code_and_unused_ram(self):
        await self.op.request()
        await self.op.install(ble.assemble("yield\nhalt"))
        await self.op.request(ble.RUN)
        current, health = await monitor.sample(self.op)
        with self.assertRaisesRegex(ValueError, "halted program"):
            await monitor.draw(self.op, current, health, current.next)
        previous = await self.op.request(ble.RUN)
        for guard in (None, previous.next - 1):
            with self.assertRaisesRegex(ValueError, "Expected"):
                await monitor.draw(self.op, previous, health, guard)
        self.assertEqual((await self.op.request()).next, previous.next)
        start = monitor.ui.BASE
        _, tiles = monitor.ui.screen(0, 0)
        end = start + len(tiles)
        await self.op.write(start - 1, b"L")
        occupied = await self.op.write(end - 1, b"XR")
        with self.assertRaisesRegex(ValueError, "workspace is not empty"):
            await monitor.draw(self.op, occupied, health, occupied.next)
        self.assertEqual(await self.op.read(end - 1, 2), b"XR")
        empty = await self.op.write(end - 1, b"\0")
        # Exercise the original loader's six-word probe path, then
        # independently check the workspace and both boundary bytes.
        result = await monitor.draw(self.op, empty, None, empty.next)
        self.assertEqual(result["usb"] + result["wifi"], ["00000000"] * 6)
        self.assertEqual(self.op.state.state, "halted")
        self.assertEqual(await self.op.read(start - 1, len(tiles) + 2), b"L" + bytes(len(tiles)) + b"R")
        await self.op.write(start, b"X")
        await self.op.request(ble.RESTART)
        self.assertEqual((await self.op.request(ble.RUN)).value, 1)
        self.assertEqual(await self.op.read(start, 1), b"X")
        await self.op.write(start - 1, bytes(len(tiles) + 2))

    async def test_remote_trial_requires_disposable_state_and_restores_nonzero_ram(self):
        class Link:
            transfer = self.transfer

            async def reconnect(link):
                self.lib.att_reset()

        link = Link()
        await self.op.request()
        original = b"saved"
        await self.op.write(32, original)
        display = ble_remote.display_program(ble_remote.result_lines(0, 91))
        await self.op.install(display)
        prior = await self.op.request(ble.RUN)
        for wrong in (None, prior.next - 1):
            with self.assertRaisesRegex(ValueError, "Expected"):
                await ble_remote.exercise(link, self.key, 0, wrong)
        self.assertEqual((await self.op.request()).next, prior.next)
        report = await ble_remote.exercise(link, self.key, 0, prior.next)
        current = await self.op.request()
        self.assertEqual(current.next, report["final_next"])
        self.assertEqual((current.state, current.size, current.staged), ("halted", len(display), 0))
        self.assertEqual(await self.op.read(32, len(original)), original)
        staged = await self.op.request(ble.BEGIN, data=ble.assemble("halt"))
        with self.assertRaisesRegex(ValueError, "Pending upload"):
            await ble_remote.exercise(link, self.key, 0, staged.next)
        self.assertEqual((await self.op.request()).staged, 4)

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

    def test_controller_capabilities_and_endpoints_in_ram(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "controller"
            subprocess.run(
                ["cc", "-std=c11", "-O2", "-I", build_x86.SOURCE, "-x", "c", "-", "-o", exe],
                input=b"""
                #include <assert.h>
                #include <stdlib.h>
                #include "ble/usb.c"
                struct diagnostics health;
                u64 ticks_per_ms;
                void phase(const char *label, u32 n) { abort(); }
                _Noreturn void stop(u32 code) { abort(); }
                int main(void) {
                    /* Intel 300 series PCH vol. 2, 20.2.1-4 and 20.2.11. */
                    u32 regs[35] = {0x01000080, 0x1a000840, 0x14200054, [34] = 1};
                    u64 base = (u64)regs;
                    assert(!read_caps(base, 14) && usb_caps.count == 34);
                    assert(!((u64)buffers % 4096) && !((u64)scratch % 4096));
                    dcbaa[1] = 123;
                    for (u32 n = 0; n <= 1023; n++) {
                        regs[2] = ((n % 32) << 27) | ((n / 32) << 21) | (1 << 26);
                        assert(!read_caps(base, 14) && usb_caps.count == n);
                        prepare_scratch();
                        assert(dcbaa[0] == (n ? (u64)buffers : 0) && dcbaa[1] == 123);
                        if (n) assert(buffers[n-1] == (u64)scratch[n-1]);
                        if (n < 1023) assert(!buffers[n]);
                    }
                    regs[2] = 0;
                    assert(!read_caps(base, 14));
                    prepare_scratch();
                    assert(!dcbaa[0]);
                    regs[34] = 2;
                    assert(read_caps(base, 14) == 0x23f);
                    regs[34] = 1;
                    regs[1] = 0x0a000840;
                    assert(read_caps(base, 14) == 0x23e && !read_caps(base, 10));
                    regs[2] = ~0u;
                    assert(read_caps(base, 10) == 0x23d);
                    regs[0] = ~0u;
                    assert(read_caps(base, 10) == 0x23c);

                    u8 dev[18] = {18,1,0,2,0,0,0,64,0x87,0x80,0x33,0};
                    assert(product(dev) == 0x33);
                    dev[8] = 0;
                    assert(!product(dev));
                    u8 d[] = {9,2,39,0,1,3,0,128,50, 9,4,0,0,3,224,1,1,0,
                              7,5,129,3,16,0,7, 7,5,2,2,64,0,0, 7,5,130,2,64,0,0};
                    assert(!interfaces(d, sizeof(d)) && event_size == 16 && interval == 5);
                    stride = 64;
                    endpoint(3, 7);
                    assert(REG(in, 256) == 5 << 16 && REG(in, 260) >> 16 == 16);
                    assert(REG(in, 272) == (16 << 16) + 16);
                    d[24] = 255;
                    assert(!interfaces(d, sizeof(d)) && interval == 10);
                    d[24] = 0;
                    assert(interfaces(d, sizeof(d)) == 0x226);
                    d[24] = 1;
                    d[22] = 65;
                    assert(interfaces(d, sizeof(d)) == 0x226);
                    d[18] = 0;
                    assert(interfaces(d, sizeof(d)) == 0x225);
                    d[5] = 0;
                    assert(interfaces(d, sizeof(d)) == 0x224);
                }
                """,
                check=True,
            )
            subprocess.run([exe], check=True)

    def test_clock_failure_and_legacy_handoff_in_ram(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "handoff"
            subprocess.run(
                ["cc", "-std=c11", "-O2", "-I", build_x86.SOURCE, "-x", "c", "-", "-o", exe],
                input=b"""
                #include <stdlib.h>
                #include "ble/usb.c"
                struct diagnostics health;
                u64 ticks_per_ms;
                void phase(const char *label, u32 n) { abort(); }
                _Noreturn void stop(u32 code) { abort(); }
                static u64 failed_stall(u64 us) { return 1; }
                int main(void) {
                    if (calibrate_clock(0) || calibrate_clock(failed_stall)) return 1;
                    ticks_per_ms = 2688000;
                    if (ms(2) != 5376000 || ms(45000) != 120960000000ULL) return 2;
                    volatile u32 registers[2] = {1, 0xffffffff};
                    legacy_handoff((u64)registers, registers[0]);
                    if (registers[0] != 1 || registers[1] != 0xe00e1fee) return 3;
                    registers[1] = 0;
                    legacy_handoff((u64)registers, registers[0]);
                    return registers[1] != 0xe0000000;
                }
                """,
                check=True,
            )
            subprocess.run([exe], check=True)

    def test_operator_status_does_not_blank_during_polls(self):
        # A final screenshot can't distinguish a steady label from one
        # erased and repainted between frames. Mark the write-only surface.
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "status"
            subprocess.run(
                ["cc", "-std=c11", "-O2", "-ffunction-sections", "-Wl,--gc-sections",
                 "-DBLE_BOOT", "-I", build_x86.SOURCE, "-x", "c", "-", "-o", exe],
                input=b"""
                #include <assert.h>
                #include <stdio.h>
                #include <string.h>
                #include "ble/console.c"
                struct diagnostics health;
                void audio_stop(void) {}
                static u32 fb[352][496], expected[352][496];
                static void mark(void) { memset(fb, 0xff, sizeof(fb)); }
                static int touched(int width) {
                    int count = 0;
                    for (int y = 0; y < 352; y++)
                        for (int x = 0; x < width; x++) count += fb[y][x] != ~0u;
                    return count;
                }
                static void check(const char *label, const char *number) {
                    struct screen ref = surface;
                    ref.origin = &expected[0][0];
                    box(&ref, 0, 0, 496, 16, BG);
                    text(&ref, 8, 4, 1, CYAN, label);
                    text(&ref, 102, 4, 1, WHITE, number);
                    assert(!memcmp(fb, expected, 16 * sizeof(fb[0])));
                }
                int main(void) {
                    panel = (struct screen){&fb[0][0], 496, 1, 1, 496, 0};
                    surface = panel;
                    height = 336;
                    mark();
                    span(0xffffffff, 1, 1);
                    span(496, 1, 1);
                    span(336 << 16, 1, 1);
                    span(0, 1, 65);
                    assert(touched(496) == 0);
                    span(0, 1, 64);
                    span((335 << 16) | 495, 2, 64);
                    assert(touched(496) == 65 && fb[16][0] == 1 && fb[351][495] == 2);
                    box(&panel, 0, 0, 496, 352, BG);
                    phase("CONNECTED", 0);
                    check("CONNECTED", "00000000");
                    show_auth(0xffff);
                    check("OPERATOR", "0000FFFF");
                    show_auth(0x10000);
                    check("OPERATOR", "00010000");
                    health.trial = 1;
                    show_auth(0x10000);
                    check("RAM TRIAL", "00010000");
                    health.trial = 0;
                    show_auth(0x10000);
                    check("OPERATOR", "00010000");
                    mark();
                    for (int n = 0; n < 100; n++) show_auth(0x10000);
                    printf("%d ", touched(496));
                    mark();
                    show_auth(0x10001);
                    printf("%d %d", touched(102), touched(496));
                }
                """,
                check=True,
            )
            idle, label, counter = map(int, subprocess.check_output([exe]).split())
            self.assertEqual((idle, label), (0, 0))
            self.assertTrue(0 < counter <= 47 * 7)

    def test_main_keyboard_in_both_scan_sets(self):
        def keys(mode, text):
            return [c for key in bytes.fromhex(text) if (c := self.lib.scan(mode, key)) >= 0]

        # Dedicated Delete alone, Ctrl+Alt+Delete held, then right modifiers.
        self.assertEqual(keys(1, "e0 53 e0 d3 1d 38 e0 53 e0 53 e0 d3 b8 9d "
                                 "e0 1d e0 38 e0 53 e0 d3 e0 b8 e0 9d"), [260, 260])
        self.assertEqual(keys(0, "e0 71 e0 f0 71 14 11 e0 71 e0 71 e0 f0 71 f0 11 f0 14 "
                                 "e0 14 e0 11 e0 71 e0 f0 71 e0 f0 11 e0 f0 14"), [260, 260])
        # Shift + A, release, repeated b make, Caps Lock, A, 1, Caps off,
        # question mark, space, Tab, Backspace, Enter, extended arrow, Esc, F2, F3, F4, F5.
        expected = [*b"AbA1? \t\b\n\x1b", 256, 257, 258, 259]
        self.assertEqual(
            keys(
                1,
                "2a 1e 9e aa 30 30 b0 3a ba 1e 9e 02 82 3a ba "
                "36 35 b5 b6 39 b9 0f 8f 0e 8e 1c 9c e0 48 e0 c8 01 81 3c bc 3d bd 3e be 3f bf",
            ),
            expected,
        )
        self.assertEqual(
            keys(
                0,
                "12 1c f0 1c f0 12 32 32 f0 32 58 f0 58 1c f0 1c 16 f0 16 58 f0 58 "
                "59 4a f0 4a f0 59 29 f0 29 0d f0 0d 66 f0 66 5a f0 5a "
                "e0 75 e0 f0 75 76 f0 76 06 f0 06 04 f0 04 0c f0 0c 03 f0 03",
            ),
            expected,
        )

    async def test_keys_resume_once_and_only_while_waiting(self):
        await self.op.request()
        await self.op.install(ble.assemble("key r0\nputc r0\nkey r0\nhalt"))
        self.lib.local_key(ord("x"))
        self.assertEqual((await self.op.request(ble.RUN)).state, "waiting")
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(ble.RUN)
        self.lib.local_key(ord("a"))
        state = await self.op.request()
        self.assertEqual((state.state, state.value, self.lib.last_output()), ("waiting", 97, 97))
        self.lib.local_pause()
        self.lib.local_key(ord("b"))
        paused = await self.op.request()
        self.assertEqual((paused.state, paused.pc, paused.value), ("yielded", 2, 97))
        self.assertEqual((await self.op.request(ble.RUN)).state, "waiting")
        self.lib.local_key(ord("c"))
        self.lib.local_key(ord("d"))
        done = await self.op.request()
        self.assertEqual((done.state, done.value), ("halted", 99))

    async def test_rekey_and_replacement_release_input_and_keys_have_fuel_limit(self):
        await self.op.request()
        code = ble.assemble("key r0\nloop: addi r0 r0 1\njnz r0 loop")
        await self.op.install(code)
        await self.op.request(ble.RUN)
        self.lib.seed_init(self.key)
        self.lib.local_key(1)
        paused = await self.op.request()
        self.assertEqual((paused.state, paused.pc, paused.value), ("yielded", 0, 0))
        await self.op.request(ble.RUN)
        await self.op.install(code)
        self.lib.local_key(2)
        self.assertEqual((await self.op.request()).state, "ready")
        await self.op.request(ble.RUN)
        self.lib.local_key(3)
        state = await self.op.request()
        self.assertEqual((state.state, state.value), ("yielded", 32771))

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

    async def test_fast_negotiation_requires_a_bound_status_reply(self):
        class Old:
            can_stream = True
            stream = False

            async def transfer(link, packet):
                if packet[5:7] == b"\0\2":
                    return b""
                return self.call(packet)

        old = Old()
        op = ble.Operator(old, self.key)
        self.assertEqual((await op.request()).next, 1)
        self.assertFalse(op.fast or old.stream)
        self.assertEqual((await op.write(0, bytes(512))).next, 5)
        stale = self.call(ble.encode(self.key, 0, ble.SYNC, 0, bytes(16)))
        old.transfer = AsyncMock(return_value=stale)
        with self.assertRaisesRegex(ValueError, "Unauthenticated"):
            await ble.Operator(old, self.key).request()
        self.assertFalse(old.stream)

    async def test_only_acknowledged_final_fragment_executes(self):
        data = bytes(range(256)) * 2
        packet = ble.encode(self.key, 1, ble.WRITE, 65024, data)
        parts = list(ble.fragments(packet))

        def send(part, opcode=0x52):
            return self.call(bytes([opcode, 9, 0]) + part, self.lib.att)

        for part in parts:
            self.assertFalse(send(part))
        self.assertEqual((await self.op.request()).next, 1)
        self.assertEqual(send(parts[-1], 0x12), b"\x13")
        self.assertEqual((await self.op.request()).next, 2)
        self.assertEqual(await self.op.read(65024, 512), data)
        for part in parts[:-1]:
            send(part)
        self.assertEqual(send(parts[-1] + b"x", 0x12)[0], 1)
        with self.assertRaises(ValueError):
            ble.encode(self.key, 1, ble.WRITE, 0, bytes(513))
        self.assertFalse(self.call(packet + b"x"))

    async def test_writer_replacement_fences_a_conflicting_receipt(self):
        from bench import ble_handoff as hand
        from harness.live.bridge import Bridge

        class Link:
            transfer = self.transfer

            async def reconnect(link):
                self.lib.att_reset()

        await self.op.request()
        await self.op.write(32768, bytes(8192))
        await self.op.install(ble.assemble("halt"))
        halted = await self.op.request(ble.RUN)
        bridge = Bridge(ble.Operator(Link(), self.key))
        await bridge.install(sha256(ble.assemble("halt")).hexdigest(), halted.next, wide=True)
        old = bridge.op
        before = old.state.next
        with self.assertRaisesRegex(ValueError, "specified NEXT"):
            await Bridge(self.op).resume(before + 1, wide=True)
        with self.assertRaisesRegex(ValueError, "specified NEXT"):
            await Bridge(self.op).resume(before)
        self.assertEqual((await old.request()).next, before)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "handoff.jsonl"
            with patch.object(old, "write", side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    await hand.propose(old, path, before)
            hand.Journal(path, mode="resume").append("cut")
            # Another action consumed exactly the number the writer intended.
            await old.write(hand.SCRATCH, b"Q" * 16)
            with self.assertRaisesRegex(ValueError, "competing writer"):
                await hand.reconcile(ble.Operator(Link(), self.key), path)
            self.assertEqual((await old.request()).next, before + 2)
            self.assertEqual(await old.read(hand.SCRATCH, 16), b"Q" * 16)
            with self.assertRaisesRegex(ValueError, "occupied"):
                await hand.propose(old, Path(root) / "occupied.jsonl", old.state.next)
            await old.write(hand.SCRATCH, hand.ZERO)
            self.lib.local_pause()

    async def test_datagram_receipt_recovers_over_att(self):
        # Private socket pair stands in for a datagram radio. Both transports
        # terminate in the same C machine with one key and one receipt.
        await self.op.request()
        await self.op.install(ble.assemble("load r0 r0 0\nyield\naddi r0 r0 1\nhalt"))
        seq = self.op.state.next
        packet = ble.encode(self.key, seq, ble.WRITE_RUN, 0, b"*" + bytes(511))
        local = ctypes.c_uint.in_dll(self.lib, "local_only")
        local.value = 1
        try:
            self.assertEqual(self.call(packet), b"")
        finally:
            local.value = 0
        client, target = socket.socketpair(type=socket.SOCK_DGRAM)
        with client, target:
            client.settimeout(1)
            target.settimeout(1)
            client.send(packet)
            original = self.call(target.recv(536))
            target.send(original)
            client.recv(177)  # Discard the first receipt.
        for part in ble.fragments(packet):
            self.assertEqual(self.call(b"\x12\x09\0" + part, self.lib.att), b"\x13")
        recovered = b"".join(
            self.call(req, self.lib.att)[1:] for req in
            (b"\x0a\x09\0", b"\x0c\x09\0\x16\0", b"\x0c\x09\0\x2c\0")
        )
        self.assertEqual(recovered, original)
        replay = ble.decode(self.key, packet, recovered)
        self.assertEqual((replay.next, replay.value), (seq + 1, 42))
        self.assertEqual((await self.op.request()).state, "yielded")
        self.assertEqual((await self.op.request(ble.RUN)).value, 43)

    async def test_stream_loss_and_lost_write_run_receipt(self):
        class Link(ble.Bluetooth):
            loss = None

            async def reconnect(link):
                self.lib.att_reset()

            async def write_gatt_char(link, uuid, part, *, response):
                if link.loss == "gap" and part[0] == 1:
                    self.assertFalse(response)
                    link.loss = None
                    return
                opcode = 0x12 if response else 0x52
                result = self.call(bytes([opcode, 9, 0]) + part, self.lib.att)
                if response and result != b"\x13":
                    raise ConnectionError("Fragment missing")
                if not response:
                    self.assertEqual(result, b"")

            async def read_gatt_char(link, uuid, *, use_cached):
                if link.loss == "reply":
                    link.loss = None
                    raise TimeoutError()
                result = self.call(b"\x0a\x09\0", self.lib.att)[1:]
                while len(result) and len(result) % 22 == 0:
                    block = self.call(b"\x0c\x09\0" + len(result).to_bytes(2, "little"), self.lib.att)
                    if len(block) <= 1:
                        break
                    result += block[1:]
                return result

        link = Link(None)
        link.client, link.can_stream = link, True
        op = ble.Operator(link, self.key)
        with patch.dict("sys.modules", {"bleak.exc": type("Mock", (), {"BleakError": RuntimeError})}):
            await op.request()
            self.assertTrue(link.stream and op.fast)
            link.loss = "gap"
            data = bytes(range(256)) * 2
            self.assertEqual((await op.write(0, data)).next, 2)
            self.assertEqual(await op.read(0, 512), data)
            self.assertFalse(link.stream)
            self.assertEqual(op.retries, 1)
            await op.install(ble.assemble("load r0 r0 0\nyield\naddi r0 r0 1\nkey r1\nhalt"))
            before = op.state.next
            link.loss = "reply"
            result = await op.request(ble.WRITE_RUN, 0, b"*")
            self.assertEqual(op.retries, 2)
            self.assertEqual((result.value, result.next, result.state), (42, before + 1, "yielded"))
            self.assertEqual((await op.request()).value, 42)
            for offset, body in ((0, b""), (65535, b"xx")):
                with self.assertRaisesRegex(ValueError, "rejected"):
                    await op.request(ble.WRITE_RUN, offset, body)
            self.assertEqual((await op.request(ble.WRITE_RUN, 0, b"x")).state, "waiting")
            with self.assertRaisesRegex(ValueError, "rejected"):
                await op.request(ble.WRITE_RUN, 0, b"y")
            self.assertEqual(await op.read(0, 1), b"x")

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
