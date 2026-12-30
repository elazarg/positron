"""Exercise the local USB entry separately from the signed trial image."""

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from bench.keep_file import build as base
from bench.keep_file.local import build
from bench.keep_file.power import build as power
from bench.keep_media import witness
from tests.test_keep_file_power import disk
from tools import kloc, portable, x86_media
from tools.boot_cycle import build as slots

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench/results/keep-file/073f6da8"


class Local(unittest.TestCase):
    def test_only_the_older_confirmed_fixture_record_is_cleared(self):
        original = bytearray(slots.FILE_SIZE)
        original[:8] = original[-512:-504] = b"POSBANK1"
        for slot in range(2):
            struct.pack_into(
                "<8s4I",
                original,
                512 * (slot + 1),
                b"POSBOOT1",
                slot + 1,
                512,
                slot,
                slots.KEEP,
            )
            original[slots.payload(slot)] = slot + 10
        blank = build.bank(original)
        self.assertEqual(blank[:512] + blank[1024:], original[:512] + original[1024:])
        self.assertFalse(any(blank[512:1024]))
        self.assertEqual(original[512:520], b"POSBOOT1")
        for offset in (0, 512, 520, 528, 532, 1024, 1032, 1040, 1044, -1):
            with self.subTest(offset=offset):
                original[offset] ^= 1
                with self.assertRaises(ValueError):
                    build.bank(original)
                original[offset] ^= 1
        with self.assertRaises(ValueError):
            build.bank(blank[:-1])

    def test_trial_and_local_boot_share_no_entry_point(self):
        fixture = bytes(range(16))
        for files in (
            portable.inputs(),
            base.sources(fixture),
            power.editor(fixture, b"test"),
            power.owner(),
        ):
            self.assertFalse(any(p.startswith(build.PREFIX) for p in files))
        for pin in b"", bytes(32), bytes(33):
            with self.assertRaises(ValueError):
                build.sources(b"a", b"b", pin)

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_file_and_sync_reject_the_other_handoff(self):
        self.check_adapters("LOCAL_NOTE")

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_reconnect_only_on_the_expected_volume_and_driver(self):
        self.check_adapters("ACTIVE_NOTE")

    def check_adapters(self, flag):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "test"
            for component in "keep_file", "keep_file_power", "keep_file_prompt":
                with self.subTest(component=component):
                    subprocess.run(
                        [
                            "cc",
                            "-std=c11",
                            "-O2",
                            f"-D{flag}",
                            "-Wall",
                            "-Wextra",
                            "-Werror",
                            "-Iworlds/portable",
                            "-Igate/x86/portable",
                            "-Igate/x86",
                            f"tests/native/{component}.c",
                            "gate/x86/portable/bus.c",
                            "gate/x86/portable/checksum.c",
                            "-o",
                            binary,
                        ],
                        check=True,
                        cwd=ROOT,
                    )
                    subprocess.run(
                        [binary],
                        input=disk() if component == "keep_file_power" else b"",
                        check=True,
                        timeout=12,
                    )


class Recorded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((RESULTS / "trial.json").read_bytes())

    def test_separate_efi_budgets_and_embedded_images(self):
        app = self.report["build"]
        for image in app, app["startup"], app["editor"], app["editor"]["owner"]:
            self.assertTrue(0 < image["lines"] <= kloc.BUDGETS["stage1"])
        self.assertEqual(app["sources"]["startup_image"], app["startup"]["sha256"])
        self.assertEqual(app["sources"]["notebook_image"], app["editor"]["sha256"])
        self.assertEqual(
            app["editor"]["sources"]["shutdown_image"], app["editor"]["owner"]["sha256"]
        )

    def test_notebook_bytes_follow_the_keyboard_history(self):
        editor = self.report["build"]["editor"]
        identity = bytes.fromhex(editor["volume_id"])
        binding = bytes.fromhex(self.report["binding"])
        attempts = {
            "first": [(64, "sun", 3, 1), (128, "", 0, 1), (96, "sunrise", 3, 2)],
            "error": [(64, "sun rise", 4, 3)],
            "postread": [(64, "sun rise", 4, 3)],
            "next": [(96, "sun rises", 9, 4)],
            "leave": [],
        }
        for accel in ("kvm", "tcg"):
            saved = base.empty(identity, binding)
            for row in self.report["runs"]:
                if row["accelerator"] != accel:
                    continue
                self.assertEqual(sha256(saved).hexdigest(), row["file_opened"])
                writer = row["boot"]

                note = saved
                step = row["step"]
                for at, draft, cursor, generation in attempts[step]:
                    payload = witness.record(
                        note, at, writer, draft, cursor, generation=generation
                    )
                    note = witness.put(note, at, payload)
                if step != "leave":
                    self.assertEqual(sha256(note).hexdigest(), row["file_checked"])
                if step != "error":
                    saved = note
                self.assertEqual(sha256(saved).hexdigest(), row["file_durable"])

    def test_independent_cold_boot_chain(self):
        data = self.report
        rows = data["runs"]
        self.assertEqual(len(rows), 10)
        self.assertEqual(len({r["boot"] for r in rows}), 10)
        self.assertEqual({r["bank"] for r in rows}, {data["build"]["bank"]})
        start = (data["update_offset"] + slots.FILE_SIZE) // 512
        for accel in "kvm", "tcg":
            chain = [row for row in rows if row["accelerator"] == accel]
            self.assertEqual(
                [r["step"] for r in chain],
                ["first", "error", "postread", "next", "leave"],
            )
            self.assertIsNone(chain[0]["opened"]["checkpoint"])
            self.assertEqual([r["lost_bytes"] for r in chain], [0, 9728, 0, 0, 0])
            for prev, cold in pairwise(chain):
                self.assertEqual(prev["durable"], cold["original"])
                self.assertEqual(prev["survived"], cold["opened"])
            for i, r in enumerate(chain):
                expected = (2, 2, 3, 4, 4)[i]
                writer = chain[(0, 0, 2, 3, 3)[i]]["boot"]
                self.assertEqual(
                    r["survived"],
                    {
                        "revision": "match",
                        "fallback": False,
                        "checkpoint": {
                            "confirmed": "sun",
                            "generation": expected,
                            "writer": writer,
                            "cursor": (3, 3, 4, 9, 9)[i],
                            "draft": (
                                "sunrise",
                                "sunrise",
                                "sun rise",
                                "sun rises",
                                "sun rises",
                            )[i],
                        },
                    },
                )
                self.assertEqual(r["before_selection_writes"], 0)
                if i == 4:
                    self.assertTrue(r["portable_map"])
                    self.assertEqual(r["usb_write_bytes"], 0)
                    self.assertEqual(r["original"], r["durable"])
                    continue
                sectors = (64, 128, 96) if i == 0 else ((64,) if i < 3 else (96,))
                writes = [
                    b + j
                    for op, b, n in r["prior_io"]
                    for j in range(n)
                    if op == "write"
                ]
                self.assertEqual(512 * len(writes), r["usb_write_bytes"])
                self.assertEqual(
                    [b - start for b in writes if b != x86_media.ROOT_LBA],
                    [b + j for b in sectors for j in range(17)],
                )
                self.assertEqual(r["editor_internal_reads"], 0)
                self.assertEqual(r["handoff_writes"], 0)
                self.assertEqual(
                    r["first_sync"],
                    {"before": r["original"], "before_reply": r["durable"]},
                )
                self.assertEqual(r["durable"], r["original" if i == 1 else "live"])
                self.assertEqual(r["checked"]["checkpoint"]["writer"], r["boot"])
                self.assertEqual(r["read_errors"], int(i == 2))
                if i in (1, 2):
                    self.assertIsNone(r["guest_event"])
                    self.assertEqual(r["still_editable"], "sun risexd")
                else:
                    self.assertEqual(r["guest_event"]["reason"], "guest-shutdown")
                    self.assertEqual(r["notebook_read_after_sync"], base.SIZE)

    def test_startup_and_fallback(self):
        rows = self.report["controls"]
        for row in self.report["runs"] + rows:
            self.assertTrue(row["internal_identical"])
            self.assertEqual(row["internal_write_or_discard_attempts"], 0)
            if "selection" in row:
                order = row["selection"]
                self.assertIsNone(order["next"])
                self.assertEqual(order["order"][0], order["usb"])
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in rows],
            [
                (a, c)
                for a in ("kvm", "tcg")
                for c in (
                    "cut",
                    "enter",
                    "changed",
                    "late",
                    "notebook",
                    "timeout",
                    "pending",
                )
            ],
        )
        for row in rows:
            case = row["case"]
            if case == "cut":
                self.assertEqual(row["original"], row["durable"])
                self.assertNotEqual(row["live"], row["durable"])
                self.assertEqual(row["lost_bytes"], 29184)
                self.assertEqual(row["usb_write_bytes"], row["lost_bytes"])
                self.assertTrue(all(op[0] == "write" for op in row["prior_io"]))
                continue
            if case != "pending":
                self.assertEqual(row["usb_write_bytes"], 0)
            else:
                self.assertEqual(row["consumed"], row["final"])
                self.assertFalse(row["trial_pending"])
            if case in ("timeout", "pending"):
                self.assertEqual(
                    (row["returned_slot"], row["returned_sequence"]), (1, 2)
                )
            else:
                self.assertTrue(row["portable_map"])
            self.assertEqual(row.get("ram_only", False), case == "notebook")
            self.assertEqual(row.get("second_read_changed", False), case == "late")
