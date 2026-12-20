"""Synthetic Synaptics precision input and I²C feature transfers, without a device."""

import ctypes as ct
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import build_x86


@unittest.skipUnless(os.name == "posix" and shutil.which("cc"), "requires a C compiler")
class PrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        lib = Path(tmp.name) / "precision.so"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-fPIC",
                "-shared",
                "-I",
                str(build_x86.SOURCE),
                "-x",
                "c",
                "-",
                "-o",
                str(lib),
            ],
            check=True,
            input=b"""
#include "touch/pad.h"
static u8 hid[30];
static volatile u32 *bar;
static u32 *sent;
static int event[5];
static u32 dw_transfer(volatile u32 *b,u32 *cmd,u32 n,u8 *scratch) {
    if (n!=10 || b!=bar || !scratch) return 1;
    for (u32 i=0; i<=n; i++) sent[i]=cmd[i];
    return 0x41000001;
}
static void pad_move(int x,int y,u32 button,int tap) {
    event[0]++;
    event[1]=x; event[2]=y; event[3]=button; event[4]=tap;
}
#include "touch/precision.h"
u32 request(u32 mode,u32 command,u32 data,u32 *out) {
    put(hid+16,command);
    put(hid+18,data);
    sent=out;
    return pad_mode(mode);
}
void clear_contact(void) { reset_contact(); }
int *deliver(const u8 *input,u32 millis) {
    const u64 clock=2593040;
    event[0]=0;
    precise(input,clock*millis,clock);
    return event;
}
""",
        )
        cls.lib = ct.CDLL(str(lib))
        cls.lib.clear_contact.restype = None
        cls.lib.request.argtypes = [ct.c_uint] * 3 + [ct.POINTER(ct.c_uint)]
        cls.lib.request.restype = ct.c_uint
        cls.lib.deliver.argtypes = [ct.c_char_p, ct.c_uint]
        cls.lib.deliver.restype = ct.POINTER(ct.c_int)

    def setUp(self):
        self.lib.clear_contact()

    def frame(self, ms, x=300, y=400, *, button=0, tip=1, confident=1, finger=0, n=1):
        data = bytearray(32)
        flags = finger << 2 | tip << 1 | confident
        struct.pack_into("<HBBHH", data, 0, 32, 3, flags, x, y)
        data[30:] = bytes((n, button))
        out = self.lib.deliver(bytes(data), ms)
        self.assertIn(out[0], (0, 1))
        return tuple(out[1:5]) if out[0] else None

    def test_feature_4_write_length_stop_and_transfer_error(self):
        for mode in (0, 3):
            words = (ct.c_uint * 11)()
            self.assertEqual(self.lib.request(mode, 0x22, 0x23, words), 0x41000001)
            self.assertEqual(
                list(words), [44, 34, 0, 0x34, 3, 35, 0, 4, 0, 4, 0x200 | mode]
            )
        for request in ((2, 34, 35), (3, 33, 35), (3, 34, 0x123)):
            words = (ct.c_uint * 11)()
            self.assertEqual(self.lib.request(*request, words), 5)
            self.assertFalse(any(words))

    def test_taps_trigger_on_lift_once_with_or_without_terminal_slot(self):
        for t, lift in [(0, {"tip": 0}), (200, {"n": 0})]:
            self.assertIsNone(self.frame(t))
            self.assertIsNone(self.frame(t + 12))
            self.assertEqual(self.frame(t + 96, **lift), (0, 0, 0, 1))
            self.assertIsNone(self.frame(t + 108, **lift))

    def test_press_release_while_touching_cancels_tap(self):
        self.assertIsNone(self.frame(0))
        self.assertEqual(self.frame(12, button=1), (0, 0, 1, 0))
        self.assertIsNone(self.frame(24, button=1))
        self.assertEqual(self.frame(36, x=312, button=1), (3, 0, 1, 0))
        self.assertEqual(self.frame(48, x=312), (0, 0, 0, 0))
        self.assertIsNone(self.frame(60, x=312, tip=0))

    def test_integrated_button_also_works_without_a_touch(self):
        self.assertEqual(self.frame(0, n=0, button=1), (0, 0, 1, 0))
        self.assertIsNone(self.frame(12, n=0, button=1))
        self.assertEqual(self.frame(24, n=0), (0, 0, 0, 0))
        self.assertIsNone(self.frame(36))
        self.assertEqual(self.frame(48, tip=0, button=1), (0, 0, 1, 0))
        self.assertEqual(self.frame(60, tip=0), (0, 0, 0, 0))

    def test_motion_preserves_subpixels_and_cannot_tap_after_return(self):
        self.assertIsNone(self.frame(0))
        self.assertIsNone(self.frame(12, 303, 398))
        self.assertEqual(self.frame(24, 304, 396), (1, -1, 0, 0))
        self.assertEqual(self.frame(36, 320, 396), (20, 0, 0, 0))
        self.assertIsNone(self.frame(48, 320, 396))
        self.assertEqual(self.frame(60), (-15, 3, 0, 0))
        self.assertIsNone(self.frame(72, tip=0))

    def test_swipe_reaches_both_edges_and_slow_drag_keeps_fractions(self):
        for start, sign in ((200, 1), (1000, -1)):
            self.assertIsNone(self.frame(0, start))
            distance = 0
            for j in range(1, 35):
                report = self.frame(j * 8, start + 20 * sign * j)
                distance += report[0]
                self.assertEqual(report[1:], (0, 0, 0))
                self.assertIsNone(self.frame(j * 8 + 1, start + 20 * sign * j))
            self.assertEqual(distance, sign * 1020)
            self.assertIsNone(self.frame(300, tip=0))
        self.assertIsNone(self.frame(500))
        self.assertIsNone(self.frame(700, 301, 399))
        self.assertEqual(self.frame(708, 302, 398), (1, -1, 0, 0))
        self.assertIsNone(self.frame(716, 301, 399))
        self.assertEqual(self.frame(724), (-1, 1, 0, 0))

    def test_acceleration_uses_time_and_preserves_diagonals(self):
        for dt, distance in ((8, 36), (16, 36), (24, 24), (48, 18)):
            self.lib.clear_contact()
            self.assertIsNone(self.frame(0))
            self.assertEqual(self.frame(dt, 324, 388), (distance, -distance // 2, 0, 0))

    def test_ambiguous_contact_cancels_tap_and_reanchors(self):
        for change in (
            {"finger": 5},
            {"n": 2},
            {"n": 255},
            {"confident": 0},
            {"x": 1237},
            {"y": 897},
            {"finger": 7},
        ):
            with self.subTest(change=change):
                self.assertIsNone(self.frame(0))
                self.assertIsNone(self.frame(12, **change))
                self.assertIsNone(self.frame(24, 900, 650))
                self.assertIsNone(self.frame(36, 900, 650, tip=0))

    def test_timeout_and_reset_cancel_pending_taps(self):
        self.assertIsNone(self.frame(0))
        self.assertIsNone(self.frame(181, tip=0))
        self.assertIsNone(self.frame(200))
        self.lib.clear_contact()
        self.assertIsNone(self.frame(212, tip=0))
