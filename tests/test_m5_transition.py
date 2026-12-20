"""The M5 transition benchmark is a checked measuring instrument."""

from __future__ import annotations

import hashlib
import json
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bench import m5_transition as m5
from bench.perf import nearest_rank
from harness.become import ContinuationCapsule, WorldDescriptor
from harness.transcript.record import read_jsonl


REPO = Path(__file__).resolve().parent.parent
PUBLISHED = REPO / "bench" / "results" / "m5-transition" / "verdict.json"


class TransitionBenchmarkInstrumentTests(unittest.TestCase):
    def test_capsule_places_the_shared_address_at_the_probe_abi_offset(self):
        raw = m5._capsule(4, 5)
        capsule = ContinuationCapsule.decode(raw)
        self.assertEqual(capsule.predecessor_generation, 4)
        self.assertEqual(capsule.successor_generation, 5)
        self.assertEqual(struct.unpack_from("<Q", raw, 128)[0], m5.SHARED_BASE)

    def test_staged_cell_and_descriptor_cover_the_exact_bytes(self):
        code = struct.pack("<I", 0x0000_006F)
        image, capsule = m5._image(code, 8, 9)
        descriptor = m5._descriptor(
            generation=9,
            base=m5.CELL_B,
            image=image,
            capsule=capsule,
            deadline_us=5_000,
        )
        self.assertEqual(len(image), m5.CELL_BYTES)
        self.assertEqual(image[: len(code)], code)
        self.assertEqual(
            image[m5.CAPSULE_OFFSET : m5.CAPSULE_OFFSET + len(capsule)],
            capsule,
        )
        self.assertEqual(descriptor.cell_hash, hashlib.sha256(image).digest())
        self.assertEqual(descriptor.shared_cell, m5.SHARED_CELL)
        self.assertEqual(WorldDescriptor.decode(descriptor.encode()), descriptor)

    def test_summary_uses_observed_nearest_rank_samples(self):
        samples = [50, 10, 40, 20, 30]
        summary = m5._summary(samples, 10_000_000)
        self.assertEqual(summary["p50_ticks"], nearest_rank(samples, 50))
        self.assertEqual(summary["p95_ticks"], nearest_rank(samples, 95))
        self.assertEqual(summary["p99_ticks"], nearest_rank(samples, 99))
        self.assertEqual(summary["max_ticks"], 50)
        self.assertEqual(summary["p50_us"], 3.0)


class MeasurementOutcomes(unittest.TestCase):
    @staticmethod
    def record(generation, progress=1, gap=5_000):
        return struct.pack("<8Q", 0, 45, generation, 1, gap, progress, 1, 1)

    def measure(self, observations):
        self.rig = Mock()
        self.rig.prepare.side_effect = [
            SimpleNamespace(generation=n, capability=b"") for n in (1, 2)
        ]
        self.rig.peek.side_effect = observations
        with patch.object(m5, "_arm"):
            return m5._measure(
                self.rig, b"probe", successes=1, rollbacks=1,
                rollback_deadline_us=5_000, timebase_hz=1_000_000,
                watchdog_us=100_000,
            )

    def test_first_publication_must_match_even_if_next_read_matches(self):
        result = self.measure([self.record(9), self.record(1)])
        self.assertFalse(result["ok"])
        self.assertFalse(result["checks"]["all successful handoffs published"])
        self.assertEqual(result["attempts"][0]["first_publication"], 9)
        self.rig.ack.assert_not_called()

    def test_timing_threshold_is_a_verdict_and_never_a_wait_condition(self):
        for gap, expected in [(4_999, False), (5_000, True)]:
            with self.subTest(gap=gap):
                result = self.measure([
                    self.record(1), self.record(1), self.record(1),
                    self.record(1, 2, gap), self.record(1, 3, gap),
                ])
                self.assertEqual(result["rollback_total_ticks"], [gap])
                self.assertEqual(result["ok"], expected)
                self.assertEqual(
                    result["checks"]["every rollback crossed its configured deadline"],
                    expected,
                )

    def test_advancing_wrong_publisher_does_not_establish_rollback(self):
        result = self.measure([
            self.record(1), self.record(1), self.record(1),
            self.record(2, 2), self.record(2, 3),
        ])
        self.assertFalse(result["checks"]["all failed candidates rolled back"])
        self.assertEqual(result["attempts"][-1]["observed_generation"], 2)

    def test_timeout_retains_completed_samples_and_fails_unobserved_checks(self):
        for readings in ([], [self.record(1), self.record(1), self.record(1)]):
            with self.subTest(index=len(readings)):
                result = self.measure([*readings, TimeoutError("missing response")])
                self.assertFalse(result["ok"])
                self.assertEqual(result["successful_handoff"]["samples"], int(bool(readings)))
                self.assertEqual(result["rollback_total"]["samples"], 0)
                self.assertIn("missing response", result["attempts"][-1]["failure"])
                self.assertFalse(
                    result["checks"]["every rollback crossed its configured deadline"]
                )


@unittest.skipUnless(PUBLISHED.exists(), "no published M5 transition run")
class PublishedTransitionBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads(PUBLISHED.read_text(encoding="utf-8"))

    def test_published_sample_counts_and_summaries_are_exact(self):
        result = self.result
        success = result["successful_handoff_ticks"]
        rollback = result["rollback_total_ticks"]
        parameters = result["parameters"]
        self.assertEqual(len(success), parameters["successful_handoffs"])
        self.assertEqual(len(rollback), parameters["forced_rollbacks"])
        for samples, name in (
            (success, "successful_handoff"),
            (rollback, "rollback_total"),
        ):
            self.assertEqual(
                result[name]["p99_ticks"],
                nearest_rank(samples, 99),
            )
            self.assertEqual(result[name]["max_ticks"], max(samples))

    def test_published_run_passes_every_predeclared_check(self):
        result = self.result
        self.assertTrue(result["ok"])
        self.assertTrue(result["checks"])
        self.assertTrue(all(result["checks"].values()))
        self.assertTrue(
            all(
                left < right
                for left, right in zip(
                    result["generations"],
                    result["generations"][1:],
                )
            )
        )

    def test_published_artifacts_and_wire_counts_match_the_verdict(self):
        result = self.result
        for key, path_key in (
            ("gate", "gate_image"),
            ("transition_probe", "transition_probe_image"),
        ):
            path = PUBLISHED.parent / result["artifacts"][path_key]
            self.assertTrue(path.exists(), f"published evidence is missing {path.name}")
            self.assertEqual(result["artifacts"][key], m5._sha256(path))
        transcript = REPO / result["artifacts"]["transcript"]
        records = list(read_jsonl(str(transcript)))
        commands = [
            record.name
            for record in records
            if record.dir == "cmd"
        ]
        total = (
            result["parameters"]["successful_handoffs"]
            + result["parameters"]["forced_rollbacks"]
        )
        self.assertEqual(commands.count("prepare"), total)
        self.assertEqual(commands.count("activate"), total)
        self.assertEqual(
            commands.count("ack"),
            result["parameters"]["successful_handoffs"],
        )
        self.assertEqual(
            commands.count("finalize"),
            result["parameters"]["successful_handoffs"],
        )


if __name__ == "__main__":
    unittest.main()
