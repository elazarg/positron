"""Encode a 960 by 520 vector scene for the dedicated display runtime."""

import struct

from harness.cockpit import scene


class Canvas:
    def __init__(self):
        self.commands = []

    def _add(self, op, x, y, color, suffix):
        spec = (
            bytes([op]) + color.to_bytes(3, "big") + struct.pack("<hh", x, y) + suffix
        )
        if len(spec) > 128:
            raise ValueError("Command too long")
        self.commands.append(spec)

    def rect(self, x, y, w, h, color):
        self._add(0, x, y, color, struct.pack("<hh", w, h))

    def line(self, x1, y1, x2, y2, color):
        self._add(1, x1, y1, color, struct.pack("<hh", x2, y2))

    def circle(self, x, y, r, color):
        self._add(2, x, y, color, struct.pack("<hh", r, 0))

    def text(self, x, y, text, color, scale=1):
        chars = text.encode("ascii")
        self._add(128 + len(chars), x, y, color, bytes([scale]) + chars)

    def blocks(self):
        current = b""
        for command in self.commands:
            if len(current) + len(command) > 128:
                yield current
                current = b""
            current += command
        if current:
            yield current


async def render(op, state, *, partial=False):
    canvas = Canvas()
    (scene.draw_dynamic if partial else scene.draw)(canvas, state)
    before = int.from_bytes((await op.request(offset=16)).data, "little")
    blocks = list(canvas.blocks())
    for block in blocks:
        await op.request(12, 7, block)
    after = int.from_bytes((await op.request(offset=16)).data, "little")
    if (after - before) & 0xFFFFFFFF != len(canvas.commands):
        raise ValueError("Incomplete scene")
    return {
        "blocks": len(blocks),
        "commands": len(canvas.commands),
        "bytes": sum(map(len, blocks)),
    }
