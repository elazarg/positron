"""The concurrent M3 deployment and its scripted NIC-cargo repair."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from bench.m3_society import BATCH, CHECKSUM, DRIVER, GATE, HTTP, _repair_commands_match, run
from harness.notes import Ledger, check_against_transcript
from harness.transcript.record import Record, read_jsonl
from harness.transcript.replay import validate
from tools.inventory import inventory_from_transcript

needs_qemu = unittest.skipIf(
    os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set"
)
needs_images = unittest.skipUnless(
    all(path.exists() for path in (GATE, DRIVER, HTTP, BATCH, CHECKSUM)),
    "build the gate, NIC recipe, and M3 workloads first",
)


@needs_qemu
@needs_images
class TestM3Society(unittest.TestCase):
    def test_three_workloads_survive_a_scripted_nic_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = run(
                root / "run",
                root / "ledger.json",
                requests=1,
                warmups=0,
            )
            log = root / "run" / "transcript.jsonl"
            self.assertEqual(validate(str(log)), [])
            phases = [r.args["state"]["phase"] for r in read_jsonl(str(log))
                      if r.args.get("text") == "Executable repair"]
            self.assertEqual(phases[-3:], ["verify", "run", "complete"])
            self.assertIn("write", phases)

        self.assertTrue(result["ok"], result["verdict"])
        self.assertIsNone(result["human_interventions"])
        self.assertIn("no independent observer", result["intervention_observation"])
        self.assertLess(result["recovery_seconds"], 300)
        self.assertEqual(
            result["inventory_measured"],
            [
                "batch-worker",
                "checksum-worker",
                "ethernet-ring-v1",
                "http-wiring",
                "isolation:pmp-cell",
                "uart",
                "virtio-net-reflex",
            ],
        )


published = Path("bench/results/m3-society/verdict.json")


@unittest.skipUnless(published.exists(), "M3 society evidence is not published yet")
class TestCommittedM3Society(unittest.TestCase):
    def test_new_controller_requires_two_exact_frozen_context_reads(self):
        repair = json.loads(published.read_text())["repair"]
        rows = list(read_jsonl(str(published.parent / "transcript.jsonl")))
        trap = next(i for i, row in enumerate(rows) if row.name == "trap")
        resume = next(i for i in range(trap, len(rows)) if rows[i].name == "run")
        check = Record(
            seq=0, dir="cmd", name="regs", args={"hart": repair["hart"]},
            result=rows[trap].args["snapshot"],
        )
        first, middle, last = rows[:trap + 1], rows[trap + 1:resume], rows[resume:]

        def matches(before, after):
            return _repair_commands_match(first + before + middle + after + last, repair)

        self.assertTrue(matches([check], [check]))
        self.assertFalse(matches([], []))
        for invalid in (
            [], [check, check], [replace(check, ok=False)],
            [replace(check, args={"hart": repair["hart"] + 1})],
            [replace(check, result=check.result | {"pc": 0})],
        ):
            self.assertFalse(matches(invalid, [check]))
            self.assertFalse(matches([check], invalid))
        extra_read = next(row for row in middle if row.name == "peek")
        self.assertFalse(matches([check], [check, extra_read]))

    def test_published_exit_run_replays_and_audits(self):
        root = published.parent
        verdict = json.loads(published.read_text())
        transcript = root / "transcript.jsonl"
        records = list(read_jsonl(transcript))
        ledger = Ledger.load("notes/m3-society/ledger.json")
        inventory = inventory_from_transcript(str(transcript))

        self.assertEqual(
            records[0].args["git"],
            "18701d9bfecd591a3bb3cc121a31b4c2854a1bc5",
            "published evidence must identify the corrected mechanism commit",
        )
        self.assertTrue(verdict["ok"], verdict["verdict"])
        # The old zero was a constant. Check what can actually be observed.
        self.assertTrue(_repair_commands_match(records, verdict["repair"], legacy=True))
        trap = next(i for i, row in enumerate(records) if row.name == "trap")
        write = next(i for i in range(trap, len(records)) if records[i].name == "poke")
        for replacement in ([], [records[write]] * 2):
            altered = records[:write] + replacement + records[write + 1:]
            self.assertFalse(_repair_commands_match(altered, verdict["repair"], legacy=True))
        self.assertLess(verdict["recovery_seconds"], 300)
        self.assertEqual(verdict["repair"]["changed_bytes"], 4)
        self.assertEqual(validate(str(transcript)), [])
        self.assertEqual(ledger.audit(), [])
        self.assertEqual(check_against_transcript(ledger, records), [])
        self.assertEqual(inventory["inventory_notes_rejected"], [])
        self.assertEqual(inventory["inventory"], ledger.inventory())
        self.assertEqual(inventory["inventory"], verdict["inventory_measured"])


if __name__ == "__main__":
    unittest.main()
