"""The complete M2 operator flow must produce evidence, not just traffic."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from bench.m2_service import DRIVER, GATE, HTTP, run
from harness.notes import Ledger

needs_qemu = unittest.skipIf(os.environ.get("MAXWELL_NO_QEMU"), "MAXWELL_NO_QEMU is set")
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


if __name__ == "__main__":
    unittest.main()
