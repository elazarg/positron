"""Recount phase observations from the QEMU trap delivery trial."""

import copy
import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.operator import idle_traps as trial
from harness.transcript.record import Record

RESULTS = Path(__file__).resolve().parents[1] / "bench" / "results"
ARCHIVE = RESULTS / "idle-traps"


class TestIdleTraps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = gzip.decompress((ARCHIVE / "transcript.jsonl.gz").read_bytes())
        cls.rows = [Record.from_json(json.loads(line)) for line in data.splitlines()]

    def test_report_recounts_every_phase_and_seal(self):
        counts = trial.check(ARCHIVE)
        report = (RESULTS / "IDLE-TRAPS.md").read_text()
        self.assertEqual(set(counts), {"previous", "current"})
        self.assertIn(self.rows[0].args["git"], report)
        for arm, figures in counts.items():
            self.assertEqual(figures["runs"], 30)
            self.assertEqual(figures["delivered"] + figures["missing"], 30)
            self.assertIn(
                f"| {arm} | {figures['runs']} | {figures['dropped_frames']} | "
                f"{figures['phases_with_drops']} | {figures['wire_traps']} | "
                f"{figures['delivered']} | {figures['missing']} |", report)

    def test_each_observer_keeps_its_own_cadence_and_log(self):
        first, second = [], []
        with patch.object(trial.gateport, "_idle_read_pause", return_value=0.010) as read:
            previous = trial._pause_observer("previous", first)
            current = trial._pause_observer("current", second)
        self.assertEqual(current(None, 0.25), 0.010)
        self.assertEqual(previous(None, 0.25), 0.25)
        read.assert_called_once_with(None, 0.25)
        self.assertEqual((first, second), ([250], [10]))

    def test_drop_and_missing_wakeup_counts_are_distinct(self):
        # The last control phase lost a frame but its trap still reached the waiter.
        last = max(i for i, row in enumerate(self.rows) if row.args.get("text") == trial.PHASE)
        phase = self.rows[last:]
        self.assertEqual(phase[0].args["arm"], "previous")
        before, after = [row.result for row in phase if row.name == "sysreg"]
        self.assertGreater(after, before)
        event, = [row for row in phase if row.name == "trap"]
        receipt, = [row for row in phase if row.args.get("text") == trial.DELIVERY]
        self.assertEqual(receipt.args["epcs"], [event.args["epc"]])

    def test_compressed_log_and_seal_disclose_no_private_path(self):
        raw = (ARCHIVE / "transcript.jsonl.gz").read_bytes()
        for data in (raw, gzip.decompress(raw), (ARCHIVE / trial.SEAL).read_bytes()):
            for prefix in (b"/home/", b"/tmp/", b"build/", b"file://"):
                self.assertFalse(prefix in data, "private path in the transcript or seal")

    def test_the_seal_is_required_and_catches_a_changed_counter(self):
        name = "transcript.jsonl.gz"
        with tempfile.TemporaryDirectory() as work:
            copy_dir = Path(work)
            log = gzip.decompress((ARCHIVE / name).read_bytes())
            changed = log.replace(b'"result":0,', b'"result":1,', 1)
            self.assertTrue(log != changed, "could not locate the first zero counter")
            (copy_dir / name).write_bytes(gzip.compress(changed))
            with self.assertRaises(FileNotFoundError):
                trial.check(copy_dir)
            (copy_dir / trial.SEAL).write_bytes((ARCHIVE / trial.SEAL).read_bytes())
            with self.assertRaisesRegex(ValueError, "chain broken"):
                trial.check(copy_dir)

    def test_a_missing_phase_snapshot_counter_or_observation_cannot_pass(self):
        for name in (trial.PHASE, "trap", "sysreg", "regs", trial.DELIVERY):
            with self.subTest(missing=name):
                rows = list(self.rows)
                del rows[next(i for i, r in enumerate(rows)
                              if r.name == name or r.args.get("text") == name)]
                with self.assertRaises(ValueError):
                    trial.recount(rows)

    def test_a_frozen_hart_is_insufficient_evidence_of_delivery(self):
        rows = copy.deepcopy(self.rows)
        receipt = next(r for r in rows if r.args.get("text") == trial.DELIVERY
                       and r.args["epcs"] == [])
        receipt.args["epcs"] = [0x80500016]
        with self.assertRaisesRegex(ValueError, "invalid consumer observation"):
            trial.recount(rows)
