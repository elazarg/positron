"""Recheck the USB checkpoint owner, transport and archived power cuts offline."""

import json
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from bench.keep_media import build, witness
from tools import kloc

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench/results/keep-media"


class Native(unittest.TestCase):
    def compile_test(self, name, extra):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "test"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-Iworlds/portable",
                    "-Igate/x86/portable",
                    f"tests/native/{name}.c",
                    *extra,
                    "-o",
                    exe,
                ],
                cwd=ROOT,
                check=True,
            )
            subprocess.run([exe], check=True, timeout=10)

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_every_sector_boundary_and_invalid_records(self):
        self.compile_test(
            "keep_media", ["worlds/portable/keep.c", "gate/x86/portable/checksum.c"]
        )

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_wrong_owner_replaced_header_and_failed_commands(self):
        self.compile_test("keep_media_usb", ["gate/x86/portable/bus.c"])

    def test_build_budget_and_live_kit_separation(self):
        for direct in (True, False):
            sources = build.sources(bytes(range(16)), direct)
            lines = sum(kloc.native_lines(sources.items()).values())
            self.assertLessEqual(lines, kloc.BUDGETS["stage1"])
            self.assertIn("worlds/portable/keep.c", sources)
            self.assertIn("worlds/portable/desktop.c", sources)
            self.assertNotIn("gate/x86/portable/discover.c", sources)
        self.assertFalse(
            any(n.startswith("bench/keep_media/") for n in build.portable.inputs())
        )
        with self.assertRaises(ValueError):
            build.sources(bytes(16))


class Evidence(unittest.TestCase):
    def test_failed_checkpoint_readback(self):
        folder = RESULTS / "beb74cf3"
        for accel in ("kvm", "tcg"):
            for control in (True, False):
                prefix = "before" if control else "after"
                trial = json.loads((folder / f"{prefix}-{accel}.json").read_bytes())
                self.assertEqual(
                    (trial["accelerator"], trial["control"]), (accel, control)
                )
                blank = b"USBNOTE1" + bytes.fromhex(trial["build"]["volume_id"])
                blank = blank.ljust(build.VOLUME, b"\0")
                first, first_boot, later, later_boot = trial["boots"]
                for fault, start, end, draft in (
                    (64, first, first_boot, "sunrise"),
                    (96, later, later_boot, "sunrisex"),
                ):
                    self.assertEqual(start["draft"], draft)
                    errors = [op for op in start["io"] if len(op) == 4]
                    self.assertEqual(
                        errors, [["read", fault, 17, "error injected, not applied"]]
                    )
                    self.assertEqual(
                        start["f5_sectors"], [] if control else [0, 64, 0, 96]
                    )
                    writer = start["writer"]
                    self.assertNotEqual(writer, end["reader"])
                    self.assertFalse(any(op[0] != "read" for op in end["io"]))
                    self.assertEqual(start["cache_lost"] + end["cache_lost"], 0)
                    records = [(64, "sun", 1)]
                    if fault == 96 or not control:
                        records.extend([(96, "sunrise", 2), (128, "", 1)])
                    if fault == 96 and not control:
                        records.append((64, draft, 3))
                    expected = blank
                    for slot, text, seq in records:
                        data = witness.record(
                            blank, slot, writer, text, len(text), generation=seq
                        )
                        expected = witness.put(expected, slot, data)
                    self.assertEqual(start["writes"], 2 * len(records))
                    self.assertEqual(start["flushes"], 3 * len(records))
                    self.assertEqual(start["disk_sha256"], sha256(expected).hexdigest())
                    self.assertEqual(end["disk_sha256"], start["disk_sha256"])
                    self.assertEqual(
                        end["recovered"],
                        ("sun" if fault == 64 else "sunrise") if control else draft,
                    )
                    self.assertEqual(
                        end["status"],
                        witness.MISSING
                        if control and fault == 64
                        else witness.RECOVERED,
                    )

    def rows(self):
        for accel in ("kvm", "tcg"):
            trial = json.loads((RESULTS / f"{accel}.json").read_bytes())
            self.assertEqual(trial["accelerator"], accel)
            for name in ("direct", "firmware"):
                data = trial[name]
                rows = {r["case"]: r for r in data["boots"]}
                self.assertEqual(len(rows), len(data["boots"]))
                self.assertLessEqual(data["build"]["lines"], kloc.BUDGETS["stage1"])
                self.assertEqual(len(rows), 24 if name == "direct" else 4)
                for row in rows.values():
                    writes = [op[1:3] for op in row["io"] if op[0] == "write"]
                    self.assertEqual(row["writes"], len(writes))
                    for sector, size in writes:
                        self.assertIn(
                            (sector, size),
                            {
                                (64, 16),
                                (80, 1),
                                (96, 16),
                                (112, 1),
                                (128, 16),
                                (144, 1),
                            },
                        )
                    if row["case"].endswith("-restart"):
                        self.assertFalse(writes)
                    self.assertEqual(
                        row["flushes"], sum(op[0] == "flush" for op in row["io"])
                    )
                volume = b"USBNOTE1" + bytes.fromhex(data["build"]["volume_id"])
                yield name, rows, volume.ljust(build.VOLUME, b"\0"), trial["offline"]

    def test_whole_volume_and_controls(self):
        for name, rows, blank, offline in self.rows():
            self.assertEqual(len(offline["checked"]), 6)
            self.assertEqual(offline["edits_hid_counts"], 5)
            self.assertTrue(offline["caret_kept_count"])
            for cache in (
                ["writeback"] if name == "direct" else ["writeback", "writethrough"]
            ):
                trial = f"{name}-{cache}"
                start, end = rows[trial], rows[trial + "-restart"]
                self.assertNotEqual(start["writer"], end["reader"])
                self.assertEqual(start["writes"], 6)
                self.assertEqual(start["disk_sha256"], end["disk_sha256"])
                self.assertEqual(
                    [r["method"] for r in start["counts"]], ["full", "extended"]
                )
                self.assertEqual([r["characters"] for r in start["counts"]], [3, 7])
                self.assertFalse(any(r["media_operations"] for r in start["counts"]))
                disk = blank
                if trial == "firmware-writeback":
                    self.assertEqual(
                        (start["flushes"], start["cache_lost"]), (0, 26112)
                    )
                    self.assertEqual((end["recovered"], end["confirmed"]), ("", ""))
                else:
                    self.assertEqual(
                        (start["flushes"], start["cache_lost"]),
                        (9 if name == "direct" else 6, 0),
                    )
                    self.assertEqual(
                        (end["recovered"], end["confirmed"]), ("sunrise", "sun")
                    )
                    self.assertEqual(
                        end["counts"],
                        [{"method": "full", "characters": 7, "media_operations": 0}],
                    )
                    for sector, text, cursor, sequence in (
                        (64, "sun", 3, 1),
                        (96, "sunrise", 3, 2),
                        (128, "", 0, 1),
                    ):
                        record = witness.record(
                            blank,
                            sector,
                            start["writer"],
                            text,
                            cursor,
                            generation=sequence,
                        )
                        disk = witness.put(disk, sector, record)
                self.assertEqual(start["disk_sha256"], sha256(disk).hexdigest())
                if name == "direct":
                    repair = rows["fallback"]
                    self.assertEqual((repair["writes"], repair["flushes"]), (2, 3))
                    data = witness.record(
                        blank, 64, repair["writer"], "sun rise", 4, generation=3
                    )
                    repaired = witness.put(disk, 64, data)
                    self.assertEqual(
                        repair["disk_sha256"], sha256(repaired).hexdigest()
                    )
                    new = rows["repair-restart"]
                    self.assertEqual(new["disk_sha256"], repair["disk_sha256"])
                    self.assertEqual(
                        (new["recovered"], new["confirmed"]), ("sun rise", "sun")
                    )

    def test_cut_position_and_recovery(self):
        for name, rows, blank, _ in self.rows():
            if name != "direct":
                continue
            for label, op, index, status in (
                ("journal", "flush", 2, witness.INVALID),
                ("missing", "write", 2, witness.MISSING),
                ("partial", "flush", 5, witness.PARTIAL),
                ("lost-receipt", "flush", 5, witness.SURVIVED),
                ("lost-read", "read", 15, witness.SURVIVED),
            ):
                start = rows[label]
                end = rows[label + "-restart"]
                self.assertEqual(
                    (start["held"]["event"], start["held"]["index"]), (op, index)
                )
                self.assertEqual(start["io"][-1][-1], start["held"]["result"])
                self.assertEqual(start["disk_sha256"], end["disk_sha256"])
                self.assertEqual(end["status"], status)
                self.assertNotEqual(start["writer"], end["reader"])
                log = witness.record(blank, 64, start["writer"], "sun", 3)
                disk = witness.put(blank, 64, log[:8192] if label == "journal" else log)
                if label not in ("missing", "journal"):
                    stored = witness.record(blank, 128, start["writer"])
                    disk = witness.put(
                        disk, 128, stored[:8192] if label == "partial" else stored
                    )
                self.assertEqual(sha256(disk).hexdigest(), start["disk_sha256"])
            self.assertEqual(rows["read-error"]["writes"], 4)
            self.assertEqual(
                rows["read-error"]["io"][-3:],
                [
                    ["read", 128, 17, "error injected, not applied"],
                    ["read", 0, 1],
                    ["read", 128, 17],
                ],
            )
            self.assertEqual(rows["flush-error"]["cache_lost"], 512)
            self.assertEqual(rows["flush-error-restart"]["status"], witness.PARTIAL)
            self.assertEqual(rows["conflict"]["status"], witness.CONFLICT)
            for label in (
                "conflict",
                "changed-after-selection",
                "replacement",
                "fixed",
                "wrong-port",
            ):
                self.assertEqual(rows[label]["writes"], 0)
            self.assertTrue(all(step[1] == 0 for step in rows["replacement"]["io"]))
