"""Read selected glyphs from a QMP screen. No log port or application reply."""

import re
import time

from harness.live.font import FONT
from tools.portable import VERSION

WHITE, CYAN, GREEN, DIM = ("eff7ff", "61ddeb", "60e6ad", "91b1c3")


class Screen:
    def __init__(self, raw):
        header = re.match(rb"P6\n(\d{1,5}) (\d{1,5})\n255\n", raw)
        if not header:
            raise ValueError("Missing screen")
        self.pixels = memoryview(raw)[header.end() :]
        self.width, self.height = map(int, header.groups())
        self.scale = min(self.width // 640, self.height // 360)
        if not self.scale or len(self.pixels) != self.width * self.height * 3:
            raise ValueError("Incomplete or small screen")
        self.w = min(self.width // self.scale, 960)
        self.h = min(self.height // self.scale, 600)
        self.left = (self.width - self.w * self.scale) // 2
        self.top = (self.height - self.h * self.scale) // 2

    def says(self, x, y, value, color=WHITE, size=1):
        """Match full strokes and background of printable glyphs at their physical scale."""
        ink = bytes.fromhex(color)
        side = self.scale * size
        if (
            not value
            or any(not " " <= ch <= "~" for ch in value)
            or size < 1
            or min(x, y) < 0
            or x + len(value) * size * 6 > self.w
            or y + size * 7 > self.h
        ):
            return False
        for i, ch in enumerate(value):
            n = (ord(ch) - 32) * 8
            for row, bits in enumerate(FONT[n : n + 7]):
                start = 3 * (
                    (self.top + y * self.scale + row * side) * self.width
                    + self.left
                    + x * self.scale
                    + i * side * 6
                )
                for col in range(6):
                    on = bool(bits & (16 >> col))
                    for r in range(side):
                        at = start + 3 * (col * side + r * self.width)
                        line = self.pixels[at : at + 3 * side]
                        if on and line != ink * side:
                            return False
                        if not on and any(
                            line[p : p + 3] == ink for p in range(0, len(line), 3)
                        ):
                            return False
        return True

    def home(self, version=VERSION):
        # The presenter paints top to bottom. Wait for both ends so a
        # screendump in the middle of the first paint isn't a full sample.
        return (
            self.says(57, 12, "POSITRON", size=2)
            and self.says(184, 16, "PORTABLE   /   " + version.upper(), CYAN)
            and self.says(16, 52, "This computer", size=2)
            and self.says(self.w - 92, self.h - 28, "WORKING", GREEN)
        )

    def selected(self, name):
        return self.says(self.w - (self.w * 2) // 5, 125, name, size=2)

    def card(self, index, value):
        cw = (self.w - (self.w * 2) // 5 - 52) // 2
        ch = (self.h - 150) // 4
        return self.says(
            27 + index % 2 * (cw + 10), 63 + index // 2 * (ch + 8) + ch, value
        )

    def note(self, text):
        return self.says(16, 52, "Scratchpad", size=2) and self.says(
            (self.w - 576) // 2, 100, text, size=2
        )


def wait(capture, condition, name, timeout=4):
    end = time.monotonic() + timeout
    while True:
        raw = capture()
        try:
            screen = Screen(raw)
        except ValueError:
            screen = None
        if screen and condition(screen):
            return screen
        if time.monotonic() >= end:
            raise ValueError(f"Missing visible result for {name}")
        time.sleep(0.08)
