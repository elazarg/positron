"""Operator-supplied startup pixels for the x86 Bluetooth display."""

import struct

from harness.x86_boot import GLYPHS

NAME = "START.PIX"
BG, LINE, WHITE, DIM, CYAN, GREEN = 0x071521, 0x1C3446, 0xEFF7FF, 0x91AABF, 0x61DDEB, 0x60E6AD
FONT = {letter: rows for rows, letter in GLYPHS.items()}


def address(x, y):
    """Logical coordinates on the centered 496 by 352 startup panel."""
    if not (0 <= x < 496 and 0 <= y < 352):
        raise ValueError("Outside controller drawing area")
    return y << 16 | x


def encode(pixels):
    """One little-endian offset and RGB word per dot. Untouched pixels stay dark."""
    if len(pixels) > 8192:
        raise ValueError("Startup drawing exceeds 8192 pixels")
    return b"".join(struct.pack("<II", address(x, y), rgb) for (x, y), rgb in pixels.items())


def theme():
    pixels = {}

    def box(x, y, width, height, color):
        for row in range(y, y + height):
            for col in range(x, x + width):
                pixels[col, row] = color

    def text(x, y, line, color, scale=2):
        for letter in line:
            if letter != " ":
                for row, bits in enumerate(FONT[letter]):
                    for col in range(5):
                        if bits & (16 >> col):
                            box(x + scale*col, y + scale*row, scale, scale, color)
            x += 6 * scale
        return x

    box(0, 0, 5, 22, CYAN)
    box(5, 0, 10, 4, CYAN)
    box(5, 9, 10, 4, CYAN)
    box(14, 2, 5, 9, CYAN)
    box(15, 14, 3, 9, GREEN)
    box(12, 17, 9, 3, GREEN)
    end = text(34, 4, "POSITRON", WHITE)
    text(end, 4, " / X86-64", DIM)
    text(354, 4, "BLUETOOTH LE", CYAN)
    box(0, 38, 496, 1, LINE)
    box(0, 92, 496, 1, LINE)
    box(0, 324, 496, 1, LINE)
    text(0, 54, "CTRL ALT DEL / LOCAL ONLY", CYAN)
    # The left caption belongs to the active loader, even on the first
    # touch receiver. The right side is always the local typing area.
    text(268, 168, "LOCAL PAD", CYAN, 1)

    # Antihydrogen with a negative center and one positive particle.
    for y in range(-64, 64):
        for x in range(-128, 128):
            color = LINE if x % 12 == y % 12 == 0 else BG
            a, b = 3*x - y, x + 3*y
            if 96500 <= a*a + 6*b*b <= 103500:
                color = 0x287691 if b > 0 else CYAN
            core = x*x + y*y
            if core <= 324:
                color = CYAN if core <= 196 else 0x103649
            orbit = (x - 84)**2 + (y + 43)**2
            if orbit <= 196:
                color = GREEN if orbit <= 100 else 0x11443C
            if color != BG:
                pixels[x + 128, y + 250] = color
    box(121, 249, 15, 3, BG)
    box(207, 206, 11, 3, BG)
    box(211, 202, 3, 11, BG)
    return {xy: rgb for xy, rgb in pixels.items() if rgb != BG}
