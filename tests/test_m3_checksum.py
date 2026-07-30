"""The first ordinary workload installed inside M3's PMP cell."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from bench.m3_checksum import CHECKSUM, GATE, CELL_SETTING, run

needs_qemu = unittest.skipIf(os.environ.get("MAXWELL_NO_QEMU"), "MAXWELL_NO_QEMU is set")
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


if __name__ == "__main__":
    unittest.main()
