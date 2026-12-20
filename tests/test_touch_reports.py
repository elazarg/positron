"""Drive the native PAD2 receiver and count actual driver calls."""

import ctypes
import json
import platform
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness import x86_ble as ble

ROOT = Path(__file__).resolve().parents[1]
KEY = bytes(range(16))


class Peer:
    """Drop a reply after dispatch. Keep the exchanges for exact comparisons."""

    def __init__(self, native):
        self.native = native
        self.traffic = []
        self.lose = 0

    def send(self, packet):
        out = ctypes.create_string_buffer(176)
        n = self.native.exchange(packet, len(packet), out)
        self.traffic.append((packet, out.raw[:n]))
        return out.raw[:n]

    async def transfer(self, packet):
        reply = self.send(packet)
        if self.lose:
            self.lose -= 1
            raise ConnectionError("dropped response")
        return reply

    async def reconnect(self):
        pass


@unittest.skipUnless(
    platform.system() == "Linux"
    and platform.machine() == "x86_64"
    and shutil.which("cc"),
    "native x86 receiver requires Linux x86-64 and cc",
)
class Reports(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        library = Path(tmp.name) / "session.so"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-shared",
                "-fPIC",
                "-Wall",
                "-Wextra",
                "-Igate/x86",
                "tests/native/touch_session.c",
                "gate/x86/ble/auth.c",
                "-Wl,-z,defs",
                "-o",
                str(library),
            ],
            cwd=ROOT,
            check=True,
        )
        cls.native = ctypes.CDLL(str(library))
        cls.native.exchange.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_void_p]
        cls.native.exchange.restype = ctypes.c_uint
        cls.native.seed_init.argtypes = [ctypes.c_char_p]
        for method in (
            cls.native.seed_init,
            cls.native.end_of_sequence,
            cls.native.join,
        ):
            method.restype = None

    def setUp(self):
        self.native.seed_init(KEY)
        self.peer = Peer(self.native)
        self.op = ble.Operator(self.peer, KEY)

    def check_refusal(self, seq, operation, page, data, expected):
        packet = ble.encode(KEY, seq, operation, page, data)
        result = ble.decode(KEY, packet, self.peer.send(packet))
        self.assertEqual(
            (result.rejected, result.next, result.data), (1, expected, b"")
        )

    async def test_status_does_not_call_driver_and_reports_need_current_sequence(self):
        for page in ble.PAD_STATUS:
            self.assertEqual((await self.op.request(offset=page)).next, 1)
            self.check_refusal(1, ble.PAD_REPORT, page, bytes(16), 1)
        for page in (2, 14, 17, 24, 25, 65535):
            self.check_refusal(0, ble.SYNC, page, bytes(16), 1)
            self.check_refusal(0, ble.PAD_REPORT, page, bytes(16), 1)
            self.check_refusal(1, ble.PAD_REPORT, page, b"", 1)
            self.check_refusal(2, ble.PAD_REPORT, page, bytes(16), 1)
        self.assertEqual(self.native.reports(), 0)

    async def test_retry_after_lost_receipt_reuses_all_bytes_even_after_status(self):
        await self.op.request()
        self.peer.lose = 1
        result = await self.op.request(offset=25)
        self.assertTrue(result.retried_report)
        self.assertEqual((result.next, result.data), (2, bytes([1]) * 128))
        saved = self.peer.traffic[-1]
        self.assertEqual(self.peer.traffic[-2], saved)
        for page in ble.PAD_STATUS:
            self.assertEqual(
                (await self.op.request(offset=page)).receipt, result.receipt
            )
        self.assertEqual(self.peer.send(saved[0]), saved[1])
        self.assertEqual(self.native.reports(), 1)
        result = await self.op.request(offset=25)
        self.assertFalse(result.retried_report)
        self.assertEqual((result.next, result.data), (3, bytes([2]) * 128))
        old = ble.decode(KEY, saved[0], self.peer.send(saved[0]))
        self.assertEqual((old.rejected, old.next, old.receipt), (1, 3, result.receipt))
        self.assertEqual(self.native.reports(), 2)

    async def test_empty_failed_and_oversized_reports_have_one_receipt_each(self):
        await self.op.request()
        for calls, page in enumerate((3, 4, 5), 1):
            self.peer.lose = 1
            if page == 5:
                self.assertEqual((await self.op.request(offset=page)).data, b"")
            else:
                with self.assertRaisesRegex(ValueError, "after dispatch"):
                    await self.op.request(offset=page)
            self.assertEqual(self.peer.traffic[-2], self.peer.traffic[-1])
            self.assertEqual(self.op.state.receipt, self.peer.traffic[-1][0][-16:])
            self.assertEqual(self.op.state.next, calls + 1)
            self.assertEqual(self.native.reports(), calls)

    async def test_report_first_negotiates_and_keeps_the_foreground_separate(self):
        self.native.join()
        for page, size in ((2, 128), (14, 1), (17, 128), (23, 128), (24, 1), (25, 1)):
            self.assertEqual(len((await self.op.request(offset=page)).data), size)
        self.assertEqual(
            [p[4] for p, _ in self.peer.traffic], [ble.SYNC] + [ble.PAD_REPORT] * 6
        )

    async def test_lost_outcome_requires_explicit_status(self):
        await self.op.request()
        self.peer.lose = 3
        with self.assertRaisesRegex(ConnectionError, "unknown"):
            await self.op.request(offset=2)
        with self.assertRaisesRegex(ValueError, "Read status first"):
            await self.op.request(offset=2)
        packet = self.peer.traffic[-1][0]
        status = await self.op.request()
        self.assertEqual((status.next, status.receipt), (2, packet[-16:]))
        self.assertEqual(self.native.reports(), 1)

    async def test_last_sequence_can_retry_but_never_wrap(self):
        self.native.end_of_sequence()
        await self.op.request()
        self.peer.lose = 1
        result = await self.op.request(offset=2)
        self.assertEqual(result.next, 0xFFFFFFFF)
        self.check_refusal(result.next, ble.PAD_REPORT, 2, bytes(16), result.next)
        self.assertEqual(self.native.reports(), 1)


class Recording(unittest.TestCase):
    def test_both_accelerators_match_the_recorded_receiver_and_transitions(self):
        from tools.build_x86 import source_id

        root = ROOT / "bench/results/x86-touch/sequenced-v2"
        manifest = json.loads((root / "manifest.json").read_bytes())
        source = source_id(manifest["sources"])
        self.assertEqual(source, "0b8ee5d58d514edd")

        def run(name):
            rows = []
            for accel in ("kvm", "tcg"):
                data = json.loads((root / f"{name}-{accel}.json").read_bytes())
                self.assertEqual(data.pop("accel"), accel)
                self.assertEqual(data["source"], source)
                rows.append(data)
            self.assertEqual(*rows)
            return rows[0]

        probe = run("x86_touch")
        self.assertEqual(probe["retries"], 3)
        self.assertEqual(
            probe["reports"],
            {
                "protocol": "PAD2",
                "passive_refusals": [2, 14, 25],
                "passive_pages": [0, 1, 13, 15, 512],
                "report_bytes": 128,
                "lost_replies": 2,
                "next_after": 3,
            },
        )
        self.assertEqual(probe["moved"]["packets"], 1)
        for key in ("escape_stopped", "local_takeover", "typing"):
            self.assertIs(probe[key], True)
        link, usb = run("touch_handoff"), run("touch_usb")
        self.assertEqual(link["initial"], usb["initial"])
        self.assertEqual(link["initial"], link["restored"])
        self.assertEqual(link["initial"]["generation"], 1)
        self.assertIs(link["timeout_rollback"], True)
        self.assertEqual(link["trial"]["trial"], 1)
        self.assertEqual(link["updated"], {**link["trial"], "trial": 0})
        self.assertEqual(link["updated"]["generation"], 2)
        self.assertEqual(usb["corrupt"], {**usb["initial"], "media": 11})
        self.assertEqual(usb["installed"], {**link["updated"], "media": 12})
        self.assertTrue(link["ps2"] and usb["ps2"])
