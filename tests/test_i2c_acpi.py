"""Firmware replay, evaluated resource checks and guest continuity."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bench.hid import acpi, pad, thinkpad_acpi
from tools import kloc


def native(folder, identity, *, sanitize=False):
    (folder / "resources_data.h").write_bytes(acpi.data(identity))
    exe = folder / "resources"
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
            pad.CORE,
            "-I",
            folder,
            pad.ROOT / "tests/native/i2c_resources.c",
            "-o",
            exe,
        ],
        check=True,
    )
    subprocess.run([exe], check=True)


class Acpi(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler needed")
    def test_resource_decoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            for key in acpi.MODELS:
                with self.subTest(identity=key):
                    native(Path(tmp), key)

    def test_acpica_output(self):
        def decode(text):
            return thinkpad_acpi.decode(
                "Evaluation of TEST returned object 0x01\n  " + text, "TEST"
            )

        self.assertEqual(decode("[Integer] = 0000000000000020"), 32)
        self.assertEqual(decode('[String] Length 07 = "PNP0C50"'), "PNP0C50")
        self.assertEqual(
            decode("[Buffer] Length 03 = \n 0000: 01 02 // ..\n 0002: 03 // ."),
            "010203",
        )
        for bad in (
            "[Buffer] Length 02 = 0000: 01",
            "[Buffer] Length 01 = 0010: 01",
            "[Integer] = 1",
            "failed",
        ):
            with self.assertRaises(ValueError):
                decode(bad)
        with self.assertRaises(ValueError):
            thinkpad_acpi.replay(b"not this firmware")

    def test_same_address_different_register(self):
        raw = acpi.firmware()
        self.assertEqual(raw["dsdt_sha256"], thinkpad_acpi.TABLE)
        self.assertEqual(raw["simulated_gpio_pin"], thinkpad_acpi.PIN)
        cases = raw["cases"]
        self.assertEqual(set(cases), set(thinkpad_acpi.CASES))
        self.assertEqual(cases["2C2F:0028"]["device"], "SNSL0028")
        self.assertEqual(
            cases["2C2F:0028"]["resources"], cases["06CB:CFA8"]["resources"]
        )
        for identity, (_, address, reg) in acpi.MODELS.items():
            row = cases[identity]
            self.assertEqual(row["descriptor"], reg)
            self.assertEqual(
                int.from_bytes(bytes.fromhex(row["resources"])[16:18], "little"),
                address,
            )
        self.assertEqual(cases["FFEE:ABCD"]["matched"], 0)
        with self.assertRaises(ValueError):
            acpi.data("FFEE:ABCD")

    def test_same_driver_and_screen(self):
        results = json.loads((acpi.RESULTS / "runs.json").read_text())
        previous = json.loads((acpi.RESULTS.parent / "i2c-v2/runs.json").read_text())
        self.assertEqual(results["driver"], previous["driver"])
        self.assertEqual(set(results["platforms"]), set(acpi.MODELS))
        for identity, item in results["platforms"].items():
            name = acpi.MODELS[identity][0]
            self.assertEqual(item["reports"], name)
            prior = previous["platforms"][name]
            self.assertEqual(item["runs"], prior["runs"])
            self.assertEqual(
                item["transactions_including_retry"],
                prior["transactions_including_retry"],
            )
            self.assertLessEqual(item["lines"], kloc.BUDGETS["stage1"])
