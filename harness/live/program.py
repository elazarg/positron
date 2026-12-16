"""Build the local input loop, live activity meters and rule evaluator."""

import struct
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from harness import ble_monitor_screen as ui
from harness import x86_ble as ble
from harness.live.display import display

INPUT = 35072
RESPONSE = 35328
READY = 2026
WELCOME = b"\n" * 7 + b"POSITRON / LIVE\nEnter sends to T\nBLE unencrypted\nTry 6*7 then 7*8\nhelp for more\n\0"
WORD = """
    load r4 r5 3
    shl r4 8
    load r6 r5 2
    add r4 r6
    shl r4 8
    load r6 r5 1
    add r4 r6
    shl r4 8
    load r6 r5 0
    add r4 r6
"""
LOCAL_PREFIX = """
    set r1 80
    putc r1
    set r1 32
    putc r1
"""


@dataclass(frozen=True)
class Terminal:
    code: bytes
    assets: bytes
    key_pc: int
    request_pc: int
    labels: bytes

    @property
    def digest(self):
        return sha256(self.code).digest()


def terminal(usb, wifi, *, wide=False):
    rows = list(ui.rows(usb, wifi))
    rows[2:6] = [
        ("THINKPAD", "", "T / REMOTE", ui.CYAN),
        ("PREDATOR", "", "P / LOCAL", ui.MINT),
        ("INSTALLS", "", "RULES", ui.MINT),
        ("KEYBOARD", "TAB", "RECALL", ui.CYAN),
    ]
    rows[7:] = [
        ("NOTES", "THINKPAD", "RAM ONLY", ui.DIM),
        ("SHELL", "ESC", "LOCAL PAD", ui.WHITE),
    ]
    parts = ui.tiles(rows, "POSITRON", "LIVE SHELL")
    pixels = b"".join(parts)
    if len(pixels) > 2048 or len(WELCOME) > 128:
        raise ValueError("Terminal assets exceed their RAM slots")
    powers = struct.pack("<10I", *(10**i for i in reversed(range(10))))
    assets = pixels.ljust(2048, b"\0") + WELCOME.ljust(128, b"\0") + powers
    template = Path(__file__).with_name("terminal.seed").read_text()
    frame, labels = display() if wide else ("", b"")
    source = template.format(canvas=frame + ui.renderer(*parts), coefficient=WORD, local_prefix=LOCAL_PREFIX)
    code = ble.assemble(source)
    ops = [ble.OPS[i] for i in code[::4]]
    if ops.count("key") != 1 or ops.count("yield") != 2:
        raise ValueError("Unexpected input or request boundary")
    return Terminal(code, assets, ops.index("key"), len(ops) - ops[::-1].index("yield"), labels)
