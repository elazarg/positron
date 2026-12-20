"""Screen-only checks using synthetic 1080p images and the boot reader's glyphs."""

import unittest

from bench.cockpit_witness import observe
from harness.x86_boot import GLYPHS

FONT = {ch: bits for bits, ch in GLYPHS.items()}
FONT[" "] = (0,) * 7
HEADER = b"P6\n1920 1080\n255\n"
MARKER = "HANDOFF A7B80C"


def screen(*messages, title="PREDATOR", legend=True, samples=False, log=True):
    image = bytearray(HEADER) + bytes.fromhex("0a2030") * (1920 * 1080)

    def paint(x, y, text, size, color):
        for char in text:
            for row, bits in enumerate(FONT[char]):
                for col in range(5):
                    if bits & (16 >> col):
                        for j in range(size):
                            at = len(HEADER) + 3 * (
                                (y + row * size + j) * 1920 + x + col * size
                            )
                            image[at : at + 3 * size] = bytes.fromhex(color) * size
            x += 6 * size

    paint(58, 176, title, 4, "e1f5ff")
    if legend:
        paint(78, 732, "ACTIVE", 2, "8db0c6")
    if samples:
        paint(382, 184, "LAST 60 SAMPLES", 2, "8db0c6")
    if log:
        paint(58, 832, "EVENT LOG", 4, "e1f5ff")
    for i, message in enumerate(messages):
        paint(204, 902 + i * 36, message, 2, "8db0c6" if i else "e1f5ff")
    return bytes(image)


class WitnessTests(unittest.TestCase):
    def test_notebook_map_uses_its_own_target(self):
        capture = screen(MARKER, title="QEMU")
        self.assertEqual(observe(capture, MARKER)["view"], "unknown")
        self.assertEqual(observe(capture, MARKER, target="QEMU")["view"], "map")

    def test_exactly_one_complete_message_on_map(self):
        capture = screen(MARKER, "PRIVATE", "HANDOFF A7B80D")
        self.assertEqual(
            observe(capture, MARKER),
            {"log_visible": True, "occurrences": 1, "view": "map"},
        )

    def test_all_four_rows_in_performance_view(self):
        capture = screen(
            MARKER,
            "ACTIVE",
            MARKER,
            MARKER,
            title="PERFORMANCE",
            legend=False,
            samples=True,
        )
        self.assertEqual(
            observe(capture, MARKER),
            {"log_visible": True, "occurrences": 3, "view": "performance"},
        )

    def test_missing_and_lookalike_rows(self):
        capture = screen(MARKER + "0", "NO " + MARKER, MARKER[:-1], MARKER + " FAILED")
        self.assertEqual(
            observe(capture, MARKER),
            {"log_visible": True, "occurrences": 0, "view": "map"},
        )

    def test_one_damaged_pixel_in_another_row_invalidates_the_count(self):
        damaged = bytearray(screen(MARKER, MARKER))
        # Damage only one of the four pixels in a logical pixel.
        damaged[len(HEADER) + 3 * (939 * 1920 + 205)] ^= 1
        for capture in (bytes(damaged), screen(MARKER, log=False)):
            self.assertFalse(observe(capture, MARKER)["log_visible"])

    def test_half_switched_view_is_unknown_even_with_a_valid_event(self):
        for capture in (
            screen(MARKER, samples=True),
            screen(MARKER, title="PERFORMANCE"),
        ):
            self.assertEqual(
                observe(capture, MARKER),
                {"log_visible": True, "occurrences": 1, "view": "unknown"},
            )

    def test_invalid_extent_header_and_marker(self):
        capture = screen(MARKER)
        for bad in (b"", capture[:-1], capture + b"X", b"P3" + capture[2:]):
            with self.assertRaises(ValueError):
                observe(bad, MARKER)
        for bad in ("", MARKER.lower(), MARKER + "0", MARKER + "\n", "HANDOFF X00000"):
            with self.assertRaises(ValueError):
                observe(capture, bad)
