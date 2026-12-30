"""Check the visible input and the independent cold restart on both builds."""

import json
import unittest
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from bench.keep_file import build
from bench.keep_media import typing_trial, witness
from tools import kloc, x86_media
from tools.boot_cycle import build as slots

ROOT = Path(__file__).resolve().parents[1] / "bench/results/keep-file/e01270a7"
KEYS = "abcdefghijklmnopqrstuvwxyz012345"
DELAYS = {
    "fast": [0, 0],
    "first": [8, 0.55],
    "raw": [8, 0.55],
    "post": [8, 0.55],
    "file": [5, 0.55],
    "bank": [8, 0.55],
    "short": [1, 0.65],
    "long": [1, 1.1],
}


class WhileSaving(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folders = [ROOT / stage for stage in ("before", "after", "repeat")]
        folders.append(ROOT.parent / "85fa087a" / "typing")
        folders.append(ROOT.parent / "00842219" / "typing")
        cls.studies = [
            json.loads((path / "trial.json").read_bytes()) for path in folders
        ]

    def test_input_at_the_same_delays(self):
        before = self.studies[0]
        for study in self.studies:
            prev = study is before
            self.assertEqual(study["control"], prev)
            self.assertEqual(study["qemu"], before["qemu"])
            self.assertEqual(study["ovmf"], before["ovmf"])
            self.assertEqual(study["keys"], KEYS)
            self.assertEqual(study["period_ms"], 125)
            self.assertEqual(study["delays"], DELAYS)
            self.assertCountEqual(
                [(r["accelerator"], r["case"]) for r in study["runs"]],
                [(a, c) for a in ("kvm", "tcg") for c in DELAYS],
            )
            for app in study["build"], study["build"]["editor"]:
                self.assertTrue(0 < app["lines"] <= kloc.BUDGETS["stage1"])
            for r in study["runs"]:
                case = r["case"]
                base = "sun" if case == "first" else "sunrise"
                target = base + KEYS + "-"
                self.assertEqual(r["exact"], r["live"] == target)
                self.assertTrue(r["live"].startswith(base))
                times = r["key_ms"]
                self.assertEqual(len(times), 32)
                self.assertTrue(0 < times[0] < times[-1] < r["observed_ms"])
                self.assertTrue(all(early < late for early, late in pairwise(times)))
                self.assertEqual(len(r["delays"]), DELAYS[case][0])
                self.assertEqual(len(r["sync"]), 1 if case == "first" else 2)
                if case in ("long", "short"):
                    self.assertEqual(r["delays"], [["flush", 0, 0]])
                    self.assertEqual(
                        r["sync"][-1], f"applied, answered {DELAYS[case][1]} s late"
                    )
                else:
                    self.assertEqual(set(r["sync"]), {"ok"})
                for op, at, length in r["delays"]:
                    if op == "flush":
                        self.assertIn(case, ("short", "long"))
                        continue
                    self.assertEqual(op, "read")
                    start = study["update_offset"]
                    if case == "bank":
                        self.assertTrue(start <= at < start + slots.FILE_SIZE)
                    elif case == "file":
                        self.assertTrue(
                            start + slots.FILE_SIZE
                            <= at
                            < start + slots.FILE_SIZE + build.SIZE
                        )
                    else:
                        self.assertEqual(length, 512)
                if prev:
                    if case == "fast":
                        self.assertTrue(r["exact"])
                    continue
                self.assertTrue(r["exact"] and r["counted"])
                self.assertEqual(r["stopped"], case == "long")
                if len(r["delays"]) > 1:
                    self.assertTrue(r["waiting"])
                    self.assertTrue(r["halfway"].startswith(base + "a"))
                    self.assertTrue((base + KEYS[:16]).startswith(r["halfway"]))
        for accel in "kvm", "tcg":
            self.assertTrue(
                any(
                    not r["exact"] and r["accelerator"] == accel for r in before["runs"]
                )
            )

    def test_only_the_text_at_the_save_key_survived(self):
        for study in self.studies:
            meta = study["build"]
            identity = bytes.fromhex(meta["editor"]["volume_id"])
            binding = bytes.fromhex(study["binding"])
            start = (study["update_offset"] + slots.FILE_SIZE) // 512
            for r in study["runs"]:
                cold = r["cold"]
                self.assertNotEqual(r["writer"], cold["boot"])
                self.assertEqual(r["accelerator"], cold["accelerator"])
                self.assertEqual(cold["original"], r["durable"])
                self.assertEqual(cold["durable"], r["durable"])
                self.assertEqual(cold["bank"], meta["bank"])
                self.assertEqual(cold["usb_write_bytes"], 0)
                for vm in r, cold:
                    self.assertTrue(vm["internal_identical"])
                    self.assertEqual(vm["internal_write_or_discard_attempts"], 0)
                    self.assertEqual(vm["internal_reads_during_editing"], 0)
                    self.assertEqual(vm["lost_bytes"], 0)
                edits = [(64, "sun", 1), (128, "", 1)]
                if r["case"] != "first":
                    edits.append((96, "sunrise", 2))
                note = build.empty(identity, binding)
                blocks = []
                for slot, draft, gen in edits:
                    data = witness.record(
                        note, slot, r["writer"], draft, len(draft), generation=gen
                    )
                    note = witness.put(note, slot, data)
                    blocks.extend(range(slot, slot + 17))
                saved = "sun" if len(edits) == 2 else "sunrise"
                self.assertEqual(
                    cold["opened"],
                    {
                        "revision": "match",
                        "fallback": False,
                        "checkpoint": {
                            "generation": len(edits) - 1,
                            "writer": r["writer"],
                            "cursor": len(saved),
                            "draft": saved,
                            "confirmed": "sun",
                        },
                    },
                )
                for digest in (
                    r["file_durable"],
                    cold["file_opened"],
                    cold["file_durable"],
                ):
                    self.assertEqual(digest, sha256(note).hexdigest())
                written = []
                for op, block, n in r["writes"]:
                    self.assertEqual(op, "write")
                    written.extend(range(block, block + n))
                self.assertEqual(r["usb_write_bytes"], len(written) * 512)
                self.assertEqual(
                    [b - start for b in written if b != x86_media.ROOT_LBA], blocks
                )


class Reader(unittest.TestCase):
    def test_wrapped_lines_use_the_current_screen_height(self):
        word = (KEYS * 3) + "-"

        class Frame:
            w = 640

            def says(self, x, y, glyph, size):
                row, dy = divmod(y - 100, self.step)
                col, dx = divmod(x - 32, 12)
                if dx or dy or size != 2 or not 0 <= col < 48:
                    return False
                return glyph == word.ljust(576)[48 * row + col]

        s = Frame()
        for s.h, s.step in ((360, 16), (400, 19), (600, 36)):
            self.assertEqual(typing_trial.decode(s), word)
