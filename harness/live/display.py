"""Compile the frame and glyph renderer sent to the Predator with the shell."""

from pathlib import Path

from harness import ble_monitor_screen as ui
from harness.live.font import FONT

BG = 0x071521
WELCOME = (b"> \0"
           b"Try 6*7 then 7*8, or type help.\n"
           b"Define f(x)=x*x+1 then run f 7.\0")


def color(register, rgb):
    return f"set {register} {rgb >> 8}\nshl {register} 8\naddi {register} {register} {rgb & 255}\n"


def fill(name, rgb, end):
    """Paint full rows from r3 until end. r1 and r2 are width and height."""
    return f"""
        {end}
        {color("r0", rgb)}
        band_{name}:
        addi r4 r3 0
        shl r4 16
        set r5 0
        stripe_{name}:
        span r0 r4 64
        addi r4 r4 64
        addi r5 r5 64
        addi r6 r5 0
        lt r6 r1
        jnz r6 stripe_{name}
        addi r3 r3 1
        addi r6 r3 0
        lt r6 r9
        jnz r6 band_{name}
    """


def frame():
    """The caption table uses offsets from either edge, at the guest's resolution."""
    data = bytearray(FONT)
    start = 32768 + len(data)
    for x, y, size, rgb, text in (
            (16, 16, 2, ui.WHITE, "POSITRON"),
            (125, 20, 1, ui.CYAN, "/ LIVE"),
            (-320, 13, 1, ui.CYAN, "T THINKPAD"),
            (-200, 13, 1, ui.MINT, "P PREDATOR"),
            (-80, 13, 1, ui.MINT, "INSTALLS"),
            (16, -18, 1, ui.DIM, "TAB RECALL    HELP    WHERE    LOCAL    HW"),
            (-118, -18, 1, ui.GOLD, "BLE / UNENCRYPTED")):
        data.extend((x < 0, abs(x) >> 8, abs(x) & 255, y < 0, abs(y), size))
        data.extend(rgb.to_bytes(3, "big") + text.encode("ascii") + b"\0")
    body_limit = "addi r9 r2 0\nset r5 29\nsub r9 r5"
    source = f"""
        {SIZE}
        set r3 0
        {fill('header', ui.HEADER, 'set r9 46')}
        {fill('accent', ui.CYAN, 'set r9 47')}
        {fill('body', BG, body_limit)}
        {fill('rule', ui.RULE, 'addi r9 r3 1')}
        {fill('footer', ui.NAVY, 'addi r9 r2 0')}
        set r11 1
        shl r11 16
        set r3 {start}
        caption:
        load r4 r3 1
        shl r4 8
        load r5 r3 2
        add r4 r5
        load r5 r3 0
        jz r5 left
        addi r5 r1 0
        sub r5 r4
        addi r4 r5 0
        left:
        load r5 r3 4
        load r6 r3 3
        jz r6 top
        addi r6 r2 0
        sub r6 r5
        addi r5 r6 0
        top:
        shl r5 16
        add r4 r5
        load r6 r3 5
        load r0 r3 6
        shl r0 8
        load r5 r3 7
        add r0 r5
        shl r0 8
        load r5 r3 8
        add r0 r5
        addi r3 r3 9
        letter:
        load r5 r3 0
        addi r3 r3 1
        jz r5 caption_end
        shl r5 3
        addi r7 r4 0
        set r8 7
        scan:
        load r9 r5 32512
        shl r9 27
        addi r10 r7 0
        bit:
        addi r12 r9 0
        shr r12 31
        jz r12 off
        addi r12 r6 0
        sub r12 r14
        jz r12 small
        span r0 r10 2
        add r10 r11
        span r0 r10 2
        sub r10 r11
        jz r15 off
        small:
        span r0 r10 1
        off:
        add r10 r6
        shl r9 1
        jnz r9 bit
        addi r12 r6 0
        shl r12 16
        add r7 r12
        addi r5 r5 1
        sub r8 r14
        jnz r8 scan
        set r12 6
        mul r12 r6
        add r4 r12
        jz r15 letter
        caption_end:
        set r5 {32768 + len(data)}
        xor r5 r3
        jnz r5 caption
    """
    return bytes(data), source


SIZE = """
    screen r1
    addi r2 r1 0
    shr r2 16
    shl r1 16
    shr r1 16
"""


def dots():
    # Unroll one row so a full reply still fits in a single keyboard slice.
    return "".join(f"""
        addi r6 r2 0
        shr r6 31
        jz r6 gap{i}
        span r0 r4 2
        add r4 r8
        span r0 r4 2
        sub r4 r8
        gap{i}:
        addi r4 r4 2
        shl r2 1
    """ for i in range(5))


def wide_display():
    glyphs, header = frame()
    keyboard = Path(__file__).with_name("wide.seed").read_text().format(
        frame=header, dots=dots(), white=color('r0', ui.WHITE), dim=color('r0', ui.DIM),
        cyan=color('r0', ui.CYAN), mint=color('r0', ui.MINT), bg=color('r0', BG),
        clear=color('r4', BG), size=SIZE,
        clear_body=fill("clear", BG, "addi r9 r2 0\nset r5 29\nsub r9 r5"))
    return glyphs, WELCOME, dict(
        keyboard=keyboard, emit="store r1 r9 0\naddi r9 r9 1",
        local_prefix="set r9 35522", end_local="store r15 r9 0\nset r9 35522",
        remote_prefix="", response="addi r9 r1 0", meter="jz r15 bar",
        result="jz r15 answer",
        leave=SIZE + "set r3 0\n" + fill("exit", BG, "addi r9 r2 0") +
              "set r1 10\n" + "putc r1\n" * 7,
    )
