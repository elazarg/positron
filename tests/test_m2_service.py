"""The complete M2 operator flow must produce evidence, not just traffic."""

from __future__ import annotations

import os
import json
import tempfile
import unittest
from pathlib import Path

from bench.m2_service import DRIVER, GATE, HTTP, run
from harness.notes import Ledger
from harness.notes import check_against_transcript
from harness.transcript.record import read_jsonl
from tools.inventory import inventory_from_transcript

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
needs_images = unittest.skipUnless(
    all(path.exists() for path in (GATE, DRIVER, HTTP)),
    "build gate, recipes/virtio-net, and workloads/http first",
)


@needs_qemu
@needs_images
class TestM2ServiceDeployment(unittest.TestCase):
    def test_deployment_transcript_ledger_and_inventory_agree(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = run(root / "run", root / "ledger.json")
            ledger = Ledger.load(root / "ledger.json")

        self.assertTrue(result["ok"], result["verdict"])
        self.assertEqual(result["operator_commands_during_window"], 0)
        self.assertEqual(
            result["inventory_measured"],
            ["ethernet-ring-v1", "http-wiring", "uart", "virtio-net-reflex"],
        )
        self.assertEqual(result["inventory_measured"], ledger.inventory())
        self.assertEqual(result["inventory_gaps"], [])
        self.assertEqual(result["network_committed_sequences"], [0, 1, 2, 3])
        self.assertEqual(result["satp"], {"driver": 0, "http": 0})


class TestCommittedM2Artifacts(unittest.TestCase):
    def test_published_run_is_auditable_and_names_the_measured_inventory(self) -> None:
        transcript = Path("bench/results/m2-service/transcript.jsonl")
        verdict_path = Path("bench/results/m2-service/verdict.json")
        ledger_path = Path("notes/m2-service/ledger.json")
        with verdict_path.open(encoding="utf-8") as handle:
            verdict = json.load(handle)
        ledger = Ledger.load(ledger_path)
        records = list(read_jsonl(transcript))
        inventory = inventory_from_transcript(str(transcript))

        self.assertTrue(verdict["ok"], verdict["verdict"])
        self.assertEqual(ledger.audit(), [])
        self.assertEqual(check_against_transcript(ledger, records), [])
        self.assertEqual(inventory["inventory_notes_rejected"], [])
        self.assertEqual(inventory["inventory"], ledger.inventory())
        self.assertEqual(inventory["inventory"], verdict["inventory_measured"])
        self.assertEqual(records[0].args["git"][:7], "c7828b3")


if __name__ == "__main__":
    unittest.main()
