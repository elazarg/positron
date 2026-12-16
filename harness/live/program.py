"""Build the local input loop, live activity meters and rule evaluator."""

import struct
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from harness import ble_monitor_screen as ui
from harness import x86_ble as ble
from harness.live.display import wide_display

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
    wide: bool

    @property
    def digest(self):
        return sha256(self.code).digest()


def pad(usb, wifi):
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
    keyboard = Path(__file__).with_name("pad.seed").read_text().format(canvas=ui.renderer(*parts))
    return pixels, WELCOME, dict(
        keyboard=keyboard, local_prefix=LOCAL_PREFIX, emit="putc r1", end_local="",
        remote_prefix="""set r1 84
putc r1
set r1 32
putc r1
""",
        response="""set r4 35456
reply_char:
addi r2 r1 0
lt r2 r4
jz r2 remote_done
load r2 r1 0
jz r2 remote_done
putc r2
addi r1 r1 1
jz r15 reply_char
remote_done:
""",
        meter="""set r2 2816
mul r2 r13
addi r2 r2 12889
addi r3 r1 0
shl r3 1
add r2 r3
addi r1 r1 1
store r1 r13 35456
set r4 25053
shl r4 8
addi r4 r4 235
jz r13 paint
set r4 24806
shl r4 8
addi r4 r4 173
paint:
set r5 5
bar:
plot r4 r2
addi r2 r2 1
plot r4 r2
addi r2 r2 255
sub r5 r14
jnz r5 bar
""",
        result="set r1 10\nputc r1\njz r15 prompt", leave="set r1 10\nputc r1",
    )


def terminal(usb, wifi, *, wide=False):
    pixels, welcome, hooks = wide_display() if wide else pad(usb, wifi)
    if len(pixels) > 2048 or len(welcome) > 128:
        raise ValueError("Terminal assets exceed their RAM slots")
    powers = struct.pack("<10I", *(10**i for i in reversed(range(10))))
    assets = pixels.ljust(2048, b"\0") + welcome.ljust(128, b"\0") + powers
    template = Path(__file__).with_name("terminal.seed").read_text()
    code = ble.assemble(template.format(coefficient=WORD, **hooks))
    ops = [ble.OPS[i] for i in code[::4]]
    if ops.count("key") != 1 or ops.count("yield") != 2:
        raise ValueError("Unexpected input or request boundary")
    return Terminal(code, assets, ops.index("key"), len(ops) - ops[::-1].index("yield"), wide)
