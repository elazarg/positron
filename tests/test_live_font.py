"""Check the VM's ASCII cell layout and screen-reader compatibility."""

import unittest

from harness.live.font import FONT
from harness.x86_boot import GLYPHS


def glyph(ch):
    offset = (ord(ch) - 32) * 8
    return FONT[offset:offset + 8]


class LiveFontTests(unittest.TestCase):
    def test_printable_ascii_and_cursor(self):
        self.assertIsInstance(FONT, bytes)
        self.assertEqual(len(FONT), 96 * 8)
        self.assertEqual(glyph(" "), bytes(8))
        self.assertEqual(glyph("\x7f"), b"\x1f" * 7 + b"\0")
        for code in range(33, 127):
            with self.subTest(ch=chr(code)):
                cell = glyph(chr(code))
                self.assertTrue(any(cell))
                self.assertLess(max(cell), 32)
                self.assertEqual(cell[-1], 0)

    def test_boot_screen_glyphs(self):
        for rows, ch in GLYPHS.items():
            with self.subTest(ch=ch):
                self.assertEqual(glyph(ch), bytes(rows) + b"\0")

    def test_lowercase_and_symbols(self):
        self.assertEqual(glyph("g"), bytes([0, 0, 15, 17, 15, 1, 14, 0]))
        self.assertEqual(glyph("\\"), bytes([16, 16, 8, 4, 2, 1, 1, 0]))
        self.assertEqual(glyph(">"), bytes([16, 8, 4, 2, 4, 8, 16, 0]))
