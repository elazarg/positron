"""Shared HID-over-I2C layout, transport and portable-map evidence."""

import json
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from bench.hid import pad
from tools import kloc

RESULTS = pad.ROOT / "bench/results/hid-transfer/i2c-v1"


def native(folder, name, *, sanitize=False):
    (folder / "packets.h").write_bytes(pad.header(name))
    exe = folder / "pad"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-O1",
            "-Wall",
            "-Wextra",
            "-Werror",
            *(
                ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
                if sanitize
                else []
            ),
            "-I",
            pad.HERE,
            "-I",
            folder,
            pad.ROOT / "tests/native/i2c_pad.c",
            pad.CORE / "pad.c",
            pad.CORE / "layout.c",
            "-o",
            exe,
        ],
        check=True,
    )
    subprocess.run([exe], check=True)


class Pad(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler needed")
    def test_transfer_faults_gestures_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in pad.PROFILES:
                with self.subTest(name=name):
                    native(Path(tmp), name)

    def test_profiles_match_hardware_field_table(self):
        table = RESULTS.parent / "fields.jsonl"
        records = [json.loads(line) for line in table.read_text().splitlines()]
        for name, product in (("thinkpad", "2C2F:0028"), ("predator", "06CB:CD41")):
            ((_, _, rid, size, fields),) = [
                row for row in records if row[0] == product and row[1] == "pad"
            ]
            x, y, contact = pad.PROFILES[name][-3:]
            report = pad.packet(name, x, y, button=True)
            self.assertEqual((report[0], report[2]), (size + 2, rid))
            seen = {}
            bits = int.from_bytes(report[2:], "little")
            for bit, width, low, high, rel, usage in fields:
                value = (bits >> bit) & ((1 << width) - 1)
                self.assertFalse(rel)
                self.assertTrue(low <= value <= high)
                seen.setdefault(usage, value)
            self.assertEqual(
                [
                    seen[u]
                    for u in (
                        0x10030,
                        0x10031,
                        0xD0051,
                        0xD0042,
                        0xD0047,
                        0xD0054,
                        0x90001,
                    )
                ],
                [x, y, contact, 1, 1, 1, 1],
            )

    def test_live_linux_observation(self):
        live = json.loads((RESULTS / "linux.json").read_text())
        (device,) = live["devices"]
        self.assertEqual(
            device["descriptor"], sha256(pad.descriptor("thinkpad")).hexdigest()
        )
        self.assertEqual(device["transport"], "i2c_hid_acpi")
        self.assertEqual(device["hid"], "hid-multitouch")
        self.assertCountEqual(
            [(i["abs_xy"], i["rel_xy"]) for i in device["input_capabilities"]],
            [(True, False), (False, True)],
        )

    def test_guest_evidence(self):
        data = json.loads((RESULTS / "runs.json").read_text())
        self.assertEqual(set(data), {"thinkpad", "predator", "packed"})
        positions = {
            "thinkpad": [[311, 110], [91, 110]],
            "predator": [[311, 110], [92, 110]],
            "packed": [[310, 110], [90, 110]],
        }
        for name, record in data.items():
            self.assertEqual(record["transactions"], 17 if name == "packed" else 22)
            self.assertEqual(record["core"], data["thinkpad"]["core"])
            self.assertEqual(
                set(record["core"]),
                {"gate/x86/i2c_pad/" + n for n in ("pad.h", "layout.c", "pad.c")},
            )
            for source, digest in record["core"].items():
                self.assertEqual(
                    sha256((pad.ROOT / source).read_bytes()).hexdigest(), digest
                )
            self.assertEqual(
                record["descriptor"], sha256(pad.descriptor(name)).hexdigest()
            )
            self.assertEqual(record["script"], sha256(pad.header(name)).hexdigest())
            self.assertEqual(
                record["screen"],
                sha256((RESULTS / (name + ".png")).read_bytes()).hexdigest(),
            )
            self.assertLessEqual(record["lines"], kloc.BUDGETS["stage1"])
            self.assertEqual([r["accelerator"] for r in record["runs"]], ["kvm", "tcg"])
            for r in record["runs"]:
                self.assertEqual(r["after_lift"], positions[name])
                self.assertEqual(r["tap"], "PROCESSOR")
                self.assertEqual(r["button"], "BLUETOOTH")
                self.assertTrue(r["restored"])
                self.assertEqual(r["draft"], "sunrise")
                self.assertEqual(r["disk_writes_or_discards"], 0)
