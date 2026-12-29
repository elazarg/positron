"""One-way trial frames and four narrowly scoped actions on a local USB link."""

import struct
import zlib
from dataclasses import dataclass

FRAME, CHUNK = 106, 80
LIMIT = 8 * 8192 * 65 + 4096
MAGIC = b"PSIN01"
CUES = (
    "rest",
    "right",
    "down",
    "click",
    "hold",
    "left",
    "up",
    "target",
    "passed",
    "stopped",
    "menu",
    "right and back",
    "down and back",
)
SOURCES = ("discovery", "touchpad", "USB mouse", "relative", "absolute")
LINKS = ("network", "pxe", "wifi2", "bluetooth", "ble", "dbc")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(payload):
    return struct.pack("<I", zlib.crc32(payload))


@dataclass(frozen=True)
class Frame:
    session: int
    size: int
    offset: int
    cue: int
    done: int
    idle: int
    data: bytes

    @classmethod
    def read(cls, raw):
        check(len(raw) == FRAME and raw[:6] == MAGIC, "Not an Input Lab frame")
        check(checksum(raw[:-4]) == raw[-4:], "Torn frame")
        info = struct.unpack_from("<IIIBBH", raw, 6)
        _, size, offset, cue, done, _ = info
        check(
            20 <= size <= LIMIT and offset % CHUNK == 0 and offset < size,
            "Invalid span",
        )
        check(cue < len(CUES) and done in (0, 1, 2), "Invalid status")
        n = min(CHUNK, size - offset)
        check(not any(raw[22 + n : -4]), "Unexpected padding")
        return cls(*info, raw[22 : 22 + n])

    def command(self, choice):
        key = {"next": "\r", "reset": "r"}.get(choice, choice)
        check(
            key == "r"
            or (self.cue == 10 and key in ("1", "2", "3", "4"))
            or (self.cue < 7 and key == "\r"),
            "Action unavailable for this cue",
        )
        payload = struct.pack(
            "<6sIBc", b"PSIC01", self.session, self.cue, key.encode("ascii")
        )
        return payload + checksum(payload)


def packets(chunks):
    """Recover byte alignment after a partial read or a dropped serial frame."""
    buf = bytearray()
    for chunk in chunks:
        if chunk is None:
            yield None
            continue
        buf.extend(chunk)
        while len(buf) >= FRAME:
            i = buf.find(MAGIC)
            if i < 0:
                del buf[: 1 - len(MAGIC)]
                break
            del buf[:i]
            if len(buf) < FRAME:
                break
            raw = bytes(buf[:FRAME])
            try:
                Frame.read(raw)
            except ValueError:
                del buf[:1]
                continue
            del buf[:FRAME]
            yield raw


class Trial:
    """Append-only fragments may repeat, arrive out of order or grow in place."""

    def __init__(self):
        self.latest = None
        self.pages = {}
        self.received = 0

    def accept(self, item):
        check(item.done != 2, "Recorder overflow")
        old = self.latest
        if old:
            check(old.session == item.session, "Mixed trials")
            small, large = sorted((old, item), key=lambda p: p.size)
            check(
                not small.done or small.size == large.size, "Trace grew after verdict"
            )
            if old.size == item.size:
                check(
                    (old.cue, old.done) == (item.cue, item.done), "Conflicting status"
                )
        if not old or (item.size, item.idle) >= (old.size, old.idle):
            self.latest = item
        seen = self.pages.get(item.offset, b"")
        data = item.data
        check(seen.startswith(data) or data.startswith(seen), "Conflicting fragment")
        if len(data) > len(seen):
            self.received += len(data) - len(seen)
            self.pages[item.offset] = data

    def complete(self):
        return self.latest is not None and self.received == self.latest.size

    def contents(self):
        check(self.complete(), "Missing fragments")
        return b"".join(self.pages[i] for i in range(0, self.latest.size, CHUNK))


def screen_frame(screen):
    """Read the fixed QR grid from a lossless guest display without a camera library."""
    scale = min(screen.width // 640, screen.height // 360)
    x0, y0 = (screen.width - scale * 640) // 2, (screen.height - scale * 360) // 2

    def bit(x, y):
        pos = (
            (y0 + (80 + 5 * y) * scale) * screen.width + x0 + (42 + 5 * x) * scale
        ) * 3
        pixel = bytes(screen.pixels[pos : pos + 3])
        check(pixel in (b"\0" * 3, b"\xff" * 3), "Trace view not ready")
        return int(pixel[0] == 0)

    bits = []
    for pair in range(18):
        col = 36 - pair * 2 - (pair >= 15)
        for row in range(37):
            y = row if pair % 2 else 36 - row
            for x in (col, col - 1):
                if (
                    x == 6
                    or y == 6
                    or (x <= 8 and (y <= 8 or y >= 29))
                    or (x >= 29 and y <= 8)
                    or (28 <= x <= 32 and 28 <= y <= 32)
                ):
                    continue
                bits.append(bit(x, y) ^ ((x + y) % 2 == 0))
    check(len(bits) == 1079, "Unexpected grid")
    data = bytes(
        sum(bits[i + j] << (7 - j) for j in range(8)) for i in range(0, 864, 8)
    )
    check(data[0] == 0x46 and data[1] >> 4 == 10, "Unexpected encoding")
    raw = bytes((data[i] & 15) << 4 | data[i + 1] >> 4 for i in range(1, 107))
    Frame.read(raw)
    return raw
