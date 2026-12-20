"""Reproduce and independently check the preparation experiment."""

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path

from bench import teach_workspace as demo
from bench.operator.preparation import Lesson, Observation, Recorder, teach
from harness.ganglion import Action

EXAMPLE = Action("compute", "counter A", "draft", "report")
PUT = Action("append", "folder B", "report", "attempt/folder B")
CHECK = Action("check", "folder B", "attempt/folder B", "copy")


def window(*offers):
    return Observation.capture("copy", {"draft"}, offers)


class Advice(unittest.TestCase):
    def setUp(self):
        self.counter, self.storage = window(EXAMPLE), window(PUT, CHECK)
        self.lesson = teach((self.counter, self.storage))

    def test_changes_provider_and_waits_without_an_offer(self):
        self.assertEqual(self.lesson, Lesson("copy", "draft", "report"))
        alternative = replace(EXAMPLE, source="other")
        choose = self.lesson.choose
        self.assertEqual(choose("copy", {"draft"}, [alternative]), alternative)
        self.assertEqual(choose("copy", {"draft", "report"}, [PUT, CHECK]), PUT)
        self.assertEqual(choose("copy", {"draft", "attempt/folder B"}, [CHECK]), CHECK)
        self.assertIsNone(choose("copy", {"draft"}, [PUT, CHECK]))

    def test_cannot_advance_a_write_or_an_unrelated_product(self):
        for action in (
            replace(EXAMPLE, operation="append"),
            replace(EXAMPLE, requires="missing"),
            replace(EXAMPLE, produces="different"),
        ):
            self.assertIsNone(self.lesson.choose("copy", {"draft"}, [action]))
        self.assertIsNone(self.lesson.choose("diff", {"draft"}, [EXAMPLE]))
        self.assertIsNone(self.lesson.choose("copy", {"draft", "copy"}, [EXAMPLE]))
        self.assertIsNone(self.lesson.choose("copy", {"draft", "report"}, [EXAMPLE]))
        read = Action("read", "other", "draft", "copy")
        self.assertEqual(self.lesson.choose("copy", {"draft"}, [EXAMPLE, read]), read)

    def test_rejects_wrong_order_or_no_evidence(self):
        for pair in (
            (),
            (self.counter,),
            (self.storage, self.counter),
            (window(), self.storage),
            (self.counter, window(PUT)),
            (self.counter, replace(self.storage, goal="different")),
            (self.counter, replace(self.storage, known=("other",))),
            (self.counter, window(EXAMPLE, PUT, CHECK)),
            (window(replace(EXAMPLE, operation="append")), self.storage),
        ):
            with self.subTest(pair=pair):
                self.assertIsNone(teach(pair))

    def test_no_arbitrary_choice_between_intermediates(self):
        one = window(EXAMPLE, replace(EXAMPLE, produces="translation"))
        two = window(PUT, replace(PUT, requires="translation"), CHECK)
        self.assertIsNone(teach((one, two)))

    def test_redacts_provider_names_and_preserves_links(self):
        view = window(
            PUT, replace(PUT, source="second", produces="attempt/second"), CHECK
        )
        self.assertNotIn("folder B", repr(view))
        self.assertNotIn("second", repr(view))
        self.assertNotEqual(view.offers[0].produces, view.offers[1].produces)
        self.assertEqual(view.offers[0].produces, view.offers[2].requires)
        pending = Observation.capture("copy", {"attempt/folder B"}, [CHECK])
        self.assertEqual(pending.known, (pending.offers[0].requires,))

    def test_bounded_one_request_history_clears_on_progress(self):
        recorder = Recorder()
        for _ in range(12):
            self.assertIsNone(recorder.choose("copy", {"draft"}, [EXAMPLE]))
        self.assertEqual(len(recorder.stalled), 8)
        self.assertEqual(
            recorder.choose("copy", {"draft"}, [EXAMPLE, PUT, CHECK]), EXAMPLE
        )
        self.assertFalse(recorder.stalled)


class Comparison(unittest.TestCase):
    path = demo.ROOT / "bench/results/workspace/teaching.json"

    @unittest.skipUnless(sys.platform == "linux", "Linux publisher")
    def test_reproduce_after_three_processes_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            actual = demo.run(Path(tmp))
        self.assertEqual(
            json.loads(json.dumps(actual)), json.loads(self.path.read_text())
        )

    def test_all_orderings_against_independent_oracle(self):
        report = json.loads(self.path.read_text())
        trial = report["one_request"]
        self.assertEqual(
            trial["observed_steps"], ["wait", "wait", "compute", "append", "check"]
        )
        self.assertEqual(
            trial["advice"],
            {"goal": "copy", "requires": "draft", "product": "text-statistics"},
        )
        self.assertEqual(trial["withdrawn_preview_calls"], 0)
        self.assertEqual(trial["granted_calls"], 1)
        self.assertEqual(trial["writes"], 1)
        self.assertEqual(trial["reads"], 1)
        self.assertEqual(trial["reopened"], {"files": 1, "match": True})
        arms = report["three_windows"]
        self.assertEqual(set(arms), {"frozen", "eager", "taught"})
        for arm, observations in arms.items():
            wanted = {"verified": [], "unused": [], "idle": []}
            for seq in product("-CFB", repeat=3):
                case = "".join(seq)
                if "B" in case or (
                    arm != "frozen" and "C" in case and "F" in case.split("C", 1)[1]
                ):
                    wanted["verified"].append(case)
                elif arm != "frozen" and "C" in case:
                    wanted["unused"].append(case)
                else:
                    wanted["idle"].append(case)
            self.assertEqual(observations["schedules"], wanted)
            self.assertEqual(observations["verified"], len(wanted["verified"]))
            self.assertEqual(observations["unused"], len(wanted["unused"]))
            self.assertEqual(observations["counts"], 64 - len(wanted["idle"]))


if __name__ == "__main__":
    unittest.main()
