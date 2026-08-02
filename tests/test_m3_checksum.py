"""The first ordinary workload installed inside M3's PMP cell."""

from __future__ import annotations

import os
import json
import tempfile
import unittest
from pathlib import Path

from bench.m3_checksum import (
    CHECKSUM,
    GATE,
    CELL_SETTING,
    DEFAULT_INPUT,
    fnv1a,
    run,
)
from harness.notes import Ledger, check_against_transcript
from harness.transcript.record import read_jsonl
from harness.transcript.replay import validate
from tools.inventory import inventory_from_transcript

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
needs_images = unittest.skipUnless(
    GATE.exists() and CHECKSUM.exists(),
    "build gate and workloads/checksum first",
)


@needs_qemu
@needs_images
class TestM3ChecksumCell(unittest.TestCase):
    def test_checksum_runs_as_device_free_confined_cargo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = run(root / "run", root / "ledger.json")

        self.assertTrue(result["ok"], result["verdict"])
        self.assertEqual(result["pmp"]["setting"], CELL_SETTING)
        self.assertEqual(
            result["inventory_measured"],
            ["checksum-worker", "isolation:pmp-cell"],
        )
        self.assertEqual(result["inventory_measured"], result["inventory_declared"])


class TestCommittedM3ChecksumCell(unittest.TestCase):
    def test_published_run_recomputes_and_audits(self):
        root = Path("bench/results/m3-checksum")
        verdict = json.loads((root / "verdict.json").read_text())
        transcript = root / "transcript.jsonl"
        records = list(read_jsonl(transcript))
        ledger = Ledger.load("notes/m3-checksum/ledger.json")
        inventory = inventory_from_transcript(str(transcript))

        self.assertTrue(verdict["ok"], verdict["verdict"])
        self.assertEqual(verdict["expected_digest"], fnv1a(DEFAULT_INPUT))
        self.assertEqual(verdict["observed"]["digest"], fnv1a(DEFAULT_INPUT))
        self.assertEqual(verdict["pmp"]["setting"], CELL_SETTING)
        self.assertEqual(validate(str(transcript)), [])
        self.assertEqual(records[0].args["git"][:7], "0217de1")
        self.assertEqual(ledger.audit(), [])
        self.assertEqual(check_against_transcript(ledger, records), [])
        self.assertEqual(inventory["inventory_notes_rejected"], [])
        self.assertEqual(inventory["inventory"], ledger.inventory())
        self.assertEqual(inventory["inventory"], verdict["inventory_measured"])


if __name__ == "__main__":
    unittest.main()
