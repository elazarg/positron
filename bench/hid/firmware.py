"""Emit RV32IM report producers. Only generated programs run in disposable QEMU RAM."""

from __future__ import annotations

import struct
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

# One sample holds five (X, Y, tip, confidence, contact ID) groups,
# three buttons, a contact count, relative X/Y and one spare word.
X, Y, TIP, CONF, ID = 0x10030, 0x10031, 0xD0042, 0xD0047, 0xD0051
BUTTON, COUNT, TIME = 0x90001, 0xD0054, 0xD0056
CONTACT = (X, Y, TIP, CONF, ID)
INPUT = struct.Struct("<32i")
FRAMES, STRIDE, BATCH = 64, 64, 512
BASE, SOURCE, OUTPUT = 0x80000000, 0x80400000, 0x81000000


def channel(usage, index, relative):
    if relative and usage in (X, Y) and not index:
        return 29 + (usage == Y)
    if usage in CONTACT and index < 5 and not relative:
        return 5 * index + CONTACT.index(usage)
    if not relative and not index and usage in (BUTTON, BUTTON + 1, BUTTON + 2, COUNT):
        return 25 + (BUTTON, BUTTON + 1, BUTTON + 2, COUNT).index(usage)
    raise ValueError("Unsupported sensor channel")


def _imm(rd, rs, value, op=0, opcode=0x13):
    if not -2048 <= value < 2048:
        raise ValueError("Immediate out of range")
    return ((value & 4095) << 20) | (rs << 15) | (op << 12) | (rd << 7) | opcode


def _bne(rs, other, offset):
    if not offset or offset % 4 or not -4096 <= offset < 4096:
        raise ValueError("Invalid branch")
    return (
        0x1063
        | rs << 15
        | other << 20
        | (offset & 0x1000) << 19
        | (offset & 0x7E0) << 20
        | (offset & 0x1E) << 7
        | (offset & 0x800) >> 4
    )


def _reading(usage, index, high, relative, width):
    # t0 holds the value. a2 is the device clock.
    if usage == TIME:
        return [_imm(5, 12, 0)]
    words = [_imm(5, 10, 4 * channel(usage, index, relative), 2, 0x03)]  # lw
    if relative:
        words.extend([_imm(5, 5, 32 - width, 1), _imm(5, 5, 32 - width, 5)])
    elif usage in (X, Y):
        # Map normalized 16-bit sensor coordinates to the advertised range.
        scale = high + 1
        words.extend(
            [
                ((scale + 2048) & 0xFFFFF000) | 0x3B7,  # lui t2
                _imm(7, 7, (scale + 2048) % 4096 - 2048),
                0x027282B3,
                _imm(5, 5, 16, 5),
            ]
        )  # mul t0,t0,t2; srli
    return words


def compile_loop(report, *, debounce=False):
    """a0 walks the sensor samples, a1 the output. One loop per layout."""
    if (
        not 1 <= report.number <= 255
        or not 0 < report.size <= STRIDE
        or not report.signals
    ):
        raise ValueError("Invalid model dimensions")
    words = [_imm(12, 0, 0), _imm(13, 0, FRAMES)]
    body = [_imm(12, 12, 1 + report.number)]
    if debounce:
        # a4 is the last sample. a5 is the reported button. Keep it
        # unchanged until two successive raw samples (a6) agree.
        words.extend([_imm(14, 0, 0), _imm(15, 0, 0)])
        body.extend(
            [
                _imm(16, 10, 100, 2, 0x03),
                _bne(14, 16, 8),
                _imm(15, 16, 0),
                _imm(14, 16, 0),
            ]
        )
    parts = [[] for _ in range((report.size + 3) // 4)]
    seen = Counter()
    end = 8
    for row, usage in zip(report.signals, report.labels, strict=True):
        start, width, low, high, relative = row
        if (
            not 1 <= width <= 16
            or start < end
            or start + width > report.size * 8
            or low > high
            or high >= (1 << width)
            or relative not in (0, 1)
            or (
                relative
                and not -(1 << (width - 1)) <= low < 0 <= high < 1 << (width - 1)
            )
            or (not relative and low != 0)
            or (
                usage == TIME
                and (seen[usage] or relative or high < FRAMES * (1 + report.number))
            )
        ):
            raise ValueError("Unsupported field geometry")
        code = _reading(usage, seen[usage], high, relative, width)
        if debounce and usage == BUTTON:
            code = [_imm(5, 15, 0)]
        seen[usage] += 1
        end = start + width
        for word in range(start // 32, (end - 1) // 32 + 1):
            shift = start - 32 * word
            parts[word].extend(code)
            if shift:
                parts[word].append(_imm(5, 5, abs(shift), 1 if shift > 0 else 5))
            parts[word].append(0x00536333)  # or t1,t1,t0
    for i, instructions in enumerate(parts):
        body.append(_imm(6, 0, report.number if i == 0 else 0))
        body.extend(instructions)
        offset = i * 4
        body.append(
            0x0065A023 | (offset & 31) << 7 | (offset >> 5) << 25
        )  # sw t1,offset(a1)
    body.extend([_imm(10, 10, INPUT.size), _imm(11, 11, STRIDE), _imm(13, 13, -1)])
    body.append(_bne(13, 0, -4 * len(body)))
    words.extend(body)
    return struct.pack(f"<{len(words)}I", *words)


def image(reports, *, debounce=False):
    if not 1 <= len(reports) <= BATCH:
        raise ValueError("Invalid model batch")
    loops = [compile_loop(r, debounce=debounce) for r in reports]
    head = struct.pack("<II", SOURCE | 0x537, OUTPUT | 0x5B7)
    # A completion word, then the QEMU virt test finisher.
    tail = struct.pack(
        "<7I", 0x1002B7, 0x5337, 0x55530313, 0x65A023, 0x0FF0000F, 0x62A023, 0x6F
    )
    data = head + b"".join(loops) + tail
    if len(data) > SOURCE - BASE:
        raise ValueError("Program would overlap samples")
    return data


def run(reports, sensors, *, debounce=False):
    """No network, block device, host peripheral or caller-supplied code."""
    from harness.physical_media import SharedRam

    code = image(reports, debounce=debounce)
    if len(sensors) != len(reports) * FRAMES * INPUT.size:
        raise ValueError("Expected 64 samples per model")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "device.bin").write_bytes(code)
        (root / "sensor.bin").write_bytes(sensors)
        subprocess.run(
            [
                "qemu-system-riscv32",
                "-machine",
                "virt",
                "-bios",
                "none",
                "-m",
                "32M",
                *SharedRam.qemu_args("ram.bin", 32),
                "-nodefaults",
                "-nic",
                "none",
                "-display",
                "none",
                "-monitor",
                "none",
                "-serial",
                "none",
                "-no-reboot",
                "-device",
                f"loader,file=device.bin,addr={BASE:#x},force-raw=on,cpu-num=0",
                "-device",
                f"loader,file=sensor.bin,addr={SOURCE:#x},force-raw=on",
            ],
            check=True,
            cwd=root,
            timeout=20,
        )
        size = STRIDE * FRAMES * len(reports)
        with (root / "ram.bin").open("rb") as ram:
            ram.seek(OUTPUT - BASE)
            result = ram.read(size)
            if ram.read(4) != struct.pack("<I", 0x5555):
                raise ValueError("Missing end of firmware batch")
    return code, result
