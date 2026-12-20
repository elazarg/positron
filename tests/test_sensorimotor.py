"""Native evidence fixtures and negative controls for the small body model."""

import json
import unittest
from dataclasses import replace
from pathlib import Path

from bench.operator import body_check, body_context
from harness.sensorimotor import Body, Sample

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/ganglion/body-v1"


def recording(name):
    return json.loads((ARCHIVE / f"{name}.json").read_bytes())


class Model(unittest.TestCase):
    def setUp(self):
        self.model = Body("one")
        self.a = Sample("one", 7, (0, 1), (10, 9), (3,))
        self.b = Sample("one", 8, (1, 1), (11, 9), (3,))
        self.model.calibrate(5, self.a, self.b, matched=True)

    def test_unobserved_features_and_unavailable_routes(self):
        unseen = replace(self.a, features=(0, 0))
        self.assertIsNone(self.model.predict(5, unseen))
        self.assertIsNone(self.model.predict(99, self.a))
        self.assertIsNone(self.model.plan(self.a.features, self.b.features, [2]))
        self.assertIsNone(self.model.plan(self.b.features, self.a.features, [5]))
        self.assertEqual(self.model.plan(self.a.features, self.a.features, []), ())
        self.assertEqual(self.model.plan(self.a.features, self.b.features, [5]), (5,))

    def test_pending_work_and_evidence_belong_to_one_binding(self):
        self.model.observe(self.a)
        attempt = self.model.issue((1, 1), [5])
        self.assertEqual(attempt.expected, self.b)
        for sample, matched, result in (
            (None, True, "unobserved"),
            (self.b, False, "unconfirmed"),
            (replace(self.b, binding="two"), True, "other attachment"),
            (replace(self.b, sequence=6), True, "stale"),
            (replace(self.b, counters=(10, 9)), True, "disagreement"),
            (replace(self.b, protected=(4,)), True, "disagreement"),
            (replace(self.b, features=(0, 1)), True, "disagreement"),
        ):
            with self.subTest(result=result):
                self.assertEqual(self.model.observe(sample, matched=matched), result)
                with self.assertRaises(ValueError):
                    self.model.issue((0, 1), [5])
                self.assertIs(self.model.pending, attempt)
        self.assertEqual(self.model.observe(self.b, matched=True), "verified")
        self.assertIsNone(self.model.issue((1, 1), [5]))
        self.assertEqual(self.model.observe(self.b, matched=True), "observed")

    def test_external_change_does_not_teach_or_commit(self):
        self.model.observe(self.a)
        self.assertEqual(self.model.observe(self.b), "external change")
        self.assertEqual(self.model.observe(replace(self.b, counters=(9, 9))), "stale")
        with self.assertRaises(ValueError):
            self.model.calibrate(5, self.a, self.b, matched=True)

    def test_invalid_calibration_and_contradictions(self):
        for invalid in (
            replace(self.b, sequence=7),
            replace(self.b, binding="two"),
            replace(self.b, protected=(4,)),
        ):
            with self.assertRaises(ValueError):
                self.model.calibrate(5, self.a, invalid, matched=True)
        with self.assertRaises(ValueError):
            self.model.calibrate(5, self.a, self.b, matched=1)
        self.assertEqual(self.model.predict(5, self.a), self.b)
        wrong = replace(self.b, features=(0, 1))
        with self.assertRaises(ValueError):
            self.model.calibrate(5, self.a, wrong, matched=True)
        self.assertIsNone(self.model.predict(5, self.a))
        with self.assertRaises(ValueError):
            self.model.calibrate(5, self.a, self.b, matched=True)
        self.assertEqual(self.model.conflicts, {5})

    def test_bound_and_typed_features(self):
        for invalid in ((), (True,), (1,) * 13, [1], (2,)):
            with self.assertRaises(ValueError):
                replace(self.b, features=invalid)
        with self.assertRaises(ValueError):
            replace(self.b, counters=(-1, 1))


class Records(unittest.TestCase):
    def test_all_measured_cases_and_ablations(self):
        for accel, fixed in (("kvm", 9), ("tcg", 6)):
            result, _ = body_check.replay(recording(accel))
            self.assertEqual(
                result,
                {
                    "accel": accel,
                    "tested": 30,
                    "predictions": 30,
                    "correct": 30,
                    "goals": 48,
                    "reached": 48,
                    "goal_commands": 72,
                    "extra_on_success": 0,
                    "known_wiring": 48,
                    "fixed_canonical": fixed,
                    "whole_state_memory": 6,
                    "receipt_or_frame_delays_resolved": 3,
                    "transport_retries": 0,
                },
            )

    def test_held_out_predictions_on_both_builds(self):
        for accel in ("kvm", "tcg"):
            old = recording(accel + "-context")
            new = recording(accel + "-desktop")
            for report, prior, correct, unanswered in (
                (old, None, 20, 14),
                (new, old, 8, 20),
            ):
                result = body_context.score(report, prior)
                self.assertTrue(result["first_card_4_error"])
                test = result["test"]
                self.assertEqual(test["original"]["correct"], correct)
                self.assertEqual(test["unchanged"]["correct"], 24 - correct)
                self.assertEqual(
                    test["bit"],
                    {"correct": 24 - unanswered, "wrong": 0, "unknown": unanswered},
                )
                self.assertEqual(
                    test["with_label"], {"correct": 24, "wrong": 0, "unknown": 0}
                )
            with self.assertRaises(ValueError):
                body_context.score(new)
            old["cases"][2][0]["forecast"]["with_label"] = 0
            with self.assertRaises(ValueError):
                body_context.score(old)
            with self.assertRaises(ValueError):
                body_context.score(new, old)

    def test_incomplete_or_inconsistent_evidence_is_rejected(self):
        for damage in (
            lambda r: r["held_out"].pop(),
            lambda r: r["goals"].pop(),
            lambda r: r["calibration"][0].update(matched=False),
            lambda r: r["goals"][0]["steps"][0]["after"]["runtime"].__setitem__(0, 99),
            lambda r: r["goals"][0]["steps"][0]["after"]["pixels"].__setitem__(3, 3),
            lambda r: r["held_out"][0].update(prediction=None),
            lambda r: r["disturbances"]["cases"][0].update(initial={}),
            lambda r: r["disturbances"]["cases"][1].update(outcome="pending"),
            lambda r: r["disturbances"]["cases"][2]["fresh"]["runtime"].__setitem__(
                0, 1000
            ),
            lambda r: r.update(commands=True),
        ):
            row = recording("kvm")
            damage(row)
            with self.assertRaises(ValueError):
                body_check.replay(row)

    def test_reordering_extends_no_authority(self):
        _, traces = body_check.replay(recording("tcg"))
        self.assertEqual(
            body_check.permute(traces),
            {
                "held_out": 21600,
                "correct": 21600,
                "goals": 34560,
                "shortest_solutions": 34560,
            },
        )
