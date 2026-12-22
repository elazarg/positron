"""Fast checks for the VM-only portable workspace. No VM or machine device required."""

import json
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

from bench.portable_boot.guest import WRITES
from bench.portable_keep import build
from bench.portable_keep.__main__ import HEADER, receive
from tools import build_x86, kloc, portable

ROOT = build_x86.ROOT
RESULTS = ROOT / "bench/results/workspace/portable-keep-v1"


class Local(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_confirm_edit_replace_and_read_back(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "test"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O1",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    portable.CORE,
                    ROOT / "tests/native/portable_keep.c",
                    portable.CORE / "keep.c",
                    portable.CORE / "desktop.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            subprocess.run([exe], check=True, timeout=10)

    def test_fragmented_wrong_or_truncated_request(self):
        raw = HEADER.pack(b"W", 1, 1, 3, 0) + b"sun"
        stream = Mock()
        stream.recv.side_effect = [raw[:3], raw[3:8], raw[8:]]
        self.assertEqual(receive(stream, b"W", b"sun"), raw)
        for parts in ([raw[:-1], b""], [raw[:-1] + b"z"], [b"W" + bytes(9)]):
            stream.recv.side_effect = parts
            with self.assertRaises(ValueError):
                receive(stream, b"W", b"sun")


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((RESULTS / "trial.json").read_text())

    def test_exact_guest_sources_budget_and_unchanged_standalone_kit(self):
        files = build.sources()
        info = self.record["build"]
        self.assertFalse(self.record["smoke"])
        self.assertEqual(info["version"], build.VERSION)
        self.assertEqual(
            info["inputs"], {k: sha256(v).hexdigest() for k, v in files.items()}
        )
        self.assertEqual(sum(kloc.native_lines(files.items()).values()), info["lines"])
        self.assertLessEqual(info["lines"], kloc.BUDGETS["stage1"])
        self.assertFalse(any("/touch/" in k or "/ble/" in k for k in files))
        baseline = json.loads(
            (
                ROOT / "bench/results/portable-boot" / portable.VERSION / "clang21.json"
            ).read_text()
        )
        for field, value in self.record["portable"].items():
            self.assertEqual(value, baseline[field])
        self.assertNotEqual(info["efi_sha256"], baseline["efi_sha256"])
        self.assertFalse(set(build.EXTRA) & set(portable.inputs()))

    def test_screen_files(self):
        names = {
            "compact.png",
            "waiting.png",
            "verified.png",
            "unknown.png",
            "conflict.png",
        }
        self.assertEqual(
            self.record["screens"],
            {name: sha256((RESULTS / name).read_bytes()).hexdigest() for name in names},
        )

    def test_recovery_and_controls_on_both_accelerators(self):
        rows = self.record["runs"]
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in rows],
            [
                (accel, case)
                for accel in ("kvm", "tcg")
                for case in ("graphics", "text", "conflict", "ack")
            ],
        )
        for r in rows:
            with self.subTest(case=r["case"], accelerator=r["accelerator"]):
                main = r["case"] in {"graphics", "text"}
                retry = r["case"] in {"text", "ack"}
                conflict = r["case"] == "conflict"
                self.assertEqual(
                    r["board"], "i440fx-uhci" if r["case"] == "ack" else "q35"
                )
                self.assertEqual(r["keyboard"], "usb" if retry else "i8042")
                self.assertEqual(
                    r["edits_with_socket_closed"],
                    ["sunrises", "sunrise"] if r["case"] == "ack" else [],
                )
                if main:
                    self.assertGreaterEqual(r["offline_ms"], 60000)
                self.assertEqual(r["worker_replacements"], 2 if main else 1)
                self.assertIs(r["obsolete_refused"], main)
                self.assertIs(r["write_reply"], r["case"] == "ack")
                self.assertEqual((r["writes"], r["reads"]), (1, 2 if retry else 1))
                wanted = [("Q", 0, 0), ("W", 3, 0), ("R", 0, 1)]
                if retry:
                    wanted.append(("R", 0, 2))
                self.assertEqual(
                    r["requests"],
                    [
                        {
                            "op": op,
                            "store": 1,
                            "revision": 1,
                            "bytes": size,
                            "read": seq,
                        }
                        for op, size, seq in wanted
                    ],
                )
                digest = sha256(b"sun").hexdigest()
                name = "positron-00000001.txt"
                folder = [["put", 1, digest]]
                if r["case"] == "graphics":
                    folder.append(["linked", name])
                self.assertEqual(
                    r["folder"],
                    [*folder, ["directory synced", name], ["read", 1, digest]],
                )
                self.assertEqual((r["draft"], r["reopened"]), ("sunrise", "sun"))
                self.assertEqual(r["returned"], "sin" if conflict else "sun")
                progress = r["observed"]
                self.assertEqual(progress[0], "RAM only")
                self.assertIn("Waiting for VM store    /    Edits in RAM", progress)
                self.assertEqual(
                    "Readback unavailable    /    Result unknown" in progress, retry
                )
                result = (
                    "Conflict    /    Draft in RAM"
                    if conflict
                    else "Earlier revision verified  /  Current edits in RAM"
                )
                self.assertEqual(progress[-2:], [result, result])
                self.assertFalse(
                    any("revision verified" in state for state in progress[:-2])
                )
                self.assertEqual(
                    r["disk_counters"],
                    {name: dict.fromkeys(WRITES, 0) for name in ("stick", "internal")},
                )
