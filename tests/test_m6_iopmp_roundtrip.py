"""The first physical IOPMP write remains denied and restores exactly."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bench.m6_iopmp_roundtrip import inspect, run
from tests.test_m6_preflight import FirstBootRig


class TestM6IopmpRoundTrip(unittest.TestCase):
    def test_expected_machine_roundtrips_one_disabled_register(self):
        rig = FirstBootRig()

        def storing_poke(address: int, data: bytes) -> None:
            rig.writes.append((address, bytes(data)))
            rig.memory[address] = int.from_bytes(data, "little")

        rig.poke = storing_poke  # type: ignore[method-assign]
        result = inspect(rig)  # type: ignore[arg-type]
        self.assertTrue(result["ok"])
        self.assertEqual(len(rig.writes), 2)
        self.assertEqual(result["roundtrip"]["before"], 0)
        self.assertEqual(result["roundtrip"]["restored"], 0)

    def test_failed_preflight_attempts_no_write(self):
        rig = FirstBootRig()
        rig.hello_value = rig.hello_value.__class__(
            **{**rig.hello_value.__dict__, "boot_hart": 0}
        )
        result = inspect(rig)  # type: ignore[arg-type]
        self.assertFalse(result["ok"])
        self.assertIn("no IOPMP write", result["error"])
        self.assertEqual(rig.writes, [])

    def test_runner_refuses_a_nonphysical_backend_before_opening_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "must-not-exist"
            with self.assertRaisesRegex(ValueError, "physical serial"):
                run("puppet", workdir)
            self.assertFalse(workdir.exists())


if __name__ == "__main__":
    unittest.main()
