"""Guard the terminal owner, both independent EFI images and their evidence."""

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from bench.boot_cycle import media
from bench.keep_file import build as base
from bench.keep_file.power import build
from tools import kloc, portable
from tools.boot_cycle import build as slots

ID = bytes(range(16))
ROOT = Path(__file__).resolve().parents[1]


def disk():
    marker = b"POSBANK1".ljust(512, b"\0")
    arena = bytearray(slots.FILE_SIZE)
    arena[:512] = arena[-512:] = marker
    struct.pack_into("<8s4I", arena, 1024, b"POSBOOT1", 2, 512, 1, slots.KEEP)
    return media.image(
        b"boot",
        b"recovery",
        b"public",
        arena,
        notebook=base.empty(ID, bytes(range(32))),
    )[0]


class Owner(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_firmware_handoff_readback_and_only_one_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "owner"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-O2",
                    "-Iworlds/portable",
                    "-Igate/x86/portable",
                    "-Igate/x86",
                    "tests/native/keep_file_power.c",
                    "gate/x86/portable/bus.c",
                    "gate/x86/portable/checksum.c",
                    "-o",
                    binary,
                ],
                check=True,
                cwd=ROOT,
            )
            subprocess.run([binary], input=disk(), check=True, timeout=15)

    def test_separate_builds_keep_the_public_kit_and_file_trial_unchanged(self):
        child = build.owner()
        editor = build.editor(ID, b"child")
        for units in child, editor:
            self.assertLessEqual(build.lines_in(units), kloc.BUDGETS["stage1"])
        self.assertIn(build.PREFIX + "owner.c", child)
        self.assertNotIn("bench/keep_file/file.c", child)
        self.assertNotIn(build.PREFIX + "owner.c", editor)
        self.assertIn("bench/keep_file/file.c", editor)
        for units in portable.inputs(), base.sources(ID):
            self.assertFalse(any(name.startswith(build.PREFIX) for name in units))


class Evidence(unittest.TestCase):
    def test_first_flush_precedes_the_guest_power_event(self):
        record = ROOT / "bench/results/keep-file/034f4a6d/trial.json"
        report = json.loads(record.read_bytes())
        self.assertLessEqual(report["build"]["lines"], kloc.BUDGETS["stage1"])
        self.assertLessEqual(report["build"]["owner"]["lines"], kloc.BUDGETS["stage1"])
        self.assertEqual(
            report["build"]["sources"]["shutdown_image"],
            report["build"]["owner"]["sha256"],
        )
        rows = report["runs"]
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in rows],
            [
                (a, c)
                for a in ("kvm", "tcg")
                for c in ("power", "changed", "error", "postread")
            ],
        )
        self.assertEqual(len({r["original"] for r in rows}), 1)
        for r in rows:
            case = r["case"]
            off = case == "power"
            persisted = off or case == "postread"
            self.assertTrue(r["order_unchanged"] and r["internal_identical"])
            self.assertEqual(
                (
                    r["unready_io"],
                    r["cancel_io"],
                    r["handoff_writes"],
                    r["editor_internal_reads"],
                    r["internal_write_or_discard_attempts"],
                ),
                (0,) * 5,
            )
            self.assertEqual(
                r["guest_event"],
                {"event": "SHUTDOWN", "guest": True, "reason": "guest-shutdown"}
                if off
                else None,
            )
            self.assertEqual(r["still_editable"], None if off else "sunrisexd")
            self.assertEqual(r["notebook_read_after_sync"], base.SIZE if off else 0)
            self.assertEqual(r["raw_mismatch"], case == "changed")
            self.assertEqual(r["read_errors"], int(case == "postread"))
            self.assertNotEqual(r["live"], r["original"])
            self.assertEqual(
                r["first_sync"],
                None
                if case == "changed"
                else {"before": r["original"], "before_reply": r["durable"]},
            )
            self.assertEqual(
                r["flush_replies"],
                {
                    "power": ["ok", "ok"],
                    "changed": [],
                    "error": ["error injected, not applied"],
                    "postread": ["ok"],
                }[case],
            )
            self.assertEqual(r["durable"], r["live" if persisted else "original"])
            self.assertEqual(r["trial_pending"], not persisted)
            self.assertEqual(
                r["usb_write_bytes"], 512 * sum(n for _, _, n in r["prior_io"])
            )
            self.assertEqual(r["lost_bytes"], 0 if persisted else r["usb_write_bytes"])
            self.assertEqual(r["cold"]["revision"], "match" if persisted else "empty")
            self.assertEqual(
                r["cold"]["checkpoint"],
                {
                    "generation": 2,
                    "writer": r["writer"],
                    "confirmed": "sun",
                    "draft": "sunrise",
                    "cursor": 3,
                }
                if persisted
                else None,
            )
            if persisted:
                cold = r["restart"]
                self.assertTrue(cold["dashboard"] and cold["internal_identical"])
                self.assertEqual(cold["original"], r["durable"])
                self.assertEqual(
                    (
                        cold["usb_write_bytes"],
                        cold["internal_write_or_discard_attempts"],
                    ),
                    (0, 0),
                )
