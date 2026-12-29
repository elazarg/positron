"""Exercise the freestanding ACPI reader with an independent small AML encoding."""

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from bench.power.study import CASES, ROOT


class Recording(unittest.TestCase):
    def test_interpreter_fields_explain_console_readings(self):
        result = json.loads((ROOT / "bench/results/power/guest-v1.json").read_bytes())
        self.assertEqual(result["console"], {c.name: c.expected for c in CASES})
        self.assertEqual(len(result["boots"]), 10)
        for accel in ("kvm", "tcg"):
            for label in ("basic", "moved fields"):
                self.assertEqual(result["boots"][f"{accel} {label}"]["samples"], 22)
            for label in ("expression", "missing", "ambiguous"):
                self.assertEqual(
                    result["boots"][f"{accel} {label}"],
                    {"prompt": "unsupported", "samples": 0},
                )
        references = result["acpica_both_layouts"]
        self.assertEqual(len(references), 5)
        for name, sample in references.items():
            state, rate, remaining, _ = sample["status"]
            self.assertEqual(sample["bay"], 31)
            unit = ("mWh", "mAh")[sample["unit"]]
            ac = ("offline", "online")[sample["online"]]
            mode = {1: "discharging", 2: "charging", 8: "idle limited"}[state]
            full = sample["full"]
            self.assertEqual(
                result["console"][name],
                f"AC {ac} {mode} {100 * remaining // full}% "
                f"{remaining}/{full} {unit} {rate} {unit[:-1]} age 25ms",
            )


def group(opcode, data):
    # The byte count includes its own encoding.
    n = len(data) + 1
    size = bytes([n]) if n < 64 else bytes([64 | (n + 1) % 16, (n + 1) // 16])
    return opcode + size + data


def method(name, args):
    return group(b"\x14", name + b"\0\xa4" + args)


def table(extended):
    region = b"\x5b\x80BANK\x03\x0a\xef\x0a\x10"
    fields = group(
        b"\x5b\x81",
        b"BANK\x01CELL\x08STAT\x08LOAD\x10LEFT\x20SIZE\x20CORD\x08MODE\x08VOLT\x10",
    )
    source = group(
        b"\x5b\x82",
        b"JACK\x08_HID\x0dACPI0003\0\x08_STA\x0a\x0b" + method(b"_PSR", b"CORD"),
    )
    info = (
        b"MODE\x0b\xff\xffSIZE\x01" + b"\x01" * (11 if extended else 5) + b"\x0d\0" * 4
    )
    if extended:
        info = b"\x14\0" + info  # _BIX revision zero
    else:
        info = b"\x0d" + info
    pack = group(
        b"\x5b\x82",
        b"PACK\x08_HID\x0c\x41\xd0\x0c\x0a"
        + method(b"_STA", b"CELL")
        + method(b"_BIX" if extended else b"_BIF", group(b"\x12", info))
        + method(b"_BST", group(b"\x12", b"\x04STATLOADLEFTVOLT")),
    )
    aml = group(b"\x10", b"\\_SB_" + region + fields + source + pack)
    header = struct.pack("<4sIBB26x", b"SSDT", 36 + len(aml), 2, 0)
    result = bytearray(header + aml)
    result[9] = -sum(result) % 256
    return result


@unittest.skipUnless(shutil.which("cc"), "C compiler")
class Power(unittest.TestCase):
    def test_declarations_and_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "power"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-Ibench/power",
                    "bench/power/aml.c",
                    "bench/power/power.c",
                    "tests/native/power.c",
                    "-o",
                    exe,
                ],
                check=True,
                cwd=ROOT,
            )
            for extended in (False, True):
                subprocess.run(
                    [exe, str(int(extended))],
                    check=True,
                    input=table(extended),
                    timeout=5,
                )
