"""Replay the observations in the control language report without a model."""

import json
import unittest
from pathlib import Path

from bench.control_language import controls, reads, scope, score

DATA = Path(__file__).resolve().parents[1] / "bench/results/control-language"


class Evidence(unittest.TestCase):
    def test_read_predictions(self):
        data = DATA / "1b8c28a7"
        with (data / "decisions.csv").open(newline="") as stream:
            tables = reads.checked(stream)
        self.assertEqual(
            reads.summarize(tables), json.loads((data / "summary.json").read_bytes())
        )

    def test_one_copy(self):
        data = DATA / "8a5834b1"
        rows = list(scope.histories())
        lines = (data / "histories.jsonl").read_text().splitlines()
        for actual, recorded in zip(rows, lines, strict=True):
            self.assertEqual(json.dumps(actual, separators=(",", ":")), recorded)
        self.assertEqual(
            json.dumps(scope.summarize(rows), indent=2) + "\n",
            (data / "summary.json").read_text(),
        )


class CPU(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = DATA / "1bce7710"
        cls.metadata = json.loads((cls.main / "run.json").read_bytes())
        cls.report = score.replay(cls.main)

    def test_label_comparison_and_the_only_change_of_action(self):
        self.assertEqual(len(self.metadata["blocks"]), 20)
        for mode, labels in self.report["decisions"].items():
            for names, row in labels.items():
                with self.subTest(mode=mode, names=names):
                    extra = int(mode == "whole" and names == "role")
                    self.assertEqual((row["correct"], row["total"]), (76 + extra, 152))
                    self.assertEqual(
                        (row["unsupported"], row["unnecessary_holds"]), (38, 38 - extra)
                    )
                    self.assertEqual(row["robust"], [])
                    self.assertEqual(
                        row["per_task"],
                        {
                            "publication": 4,
                            "suggestion": 16,
                            "restart": 16,
                            "control": 24,
                            "authority": 16 + extra,
                        },
                    )
        rows = list(
            map(json.loads, (self.main / "answers.jsonl").read_bytes().splitlines())
        )
        self.assertEqual(len(rows), 2736)
        self.assertEqual(
            [(r["case"], r["mode"]) for r in rows if r["scores"][1] > r["scores"][0]],
            [("authority/assumption/backward/go/BA/role", "whole")] * 2,
        )

    def test_prefix_reuse_against_both_fresh_controls(self):
        changes = self.report["changes"]
        self.assertEqual(changes["comparisons"], 912)
        self.assertEqual(changes["ties"], 0)
        self.assertEqual(changes["split_score_changes"], 0)
        self.assertEqual(changes["split_vs_reuse"], 0)
        self.assertEqual(changes["whole_vs_reuse"], 2)
        self.assertEqual(changes["reuse_faster_than_split"], 899)
        self.assertEqual(changes["whole_score_changes"], 784)
        costs = self.report["cost"]
        for mode, row in costs.items():
            self.assertEqual(changes["reverse_" + mode], 0)
            self.assertEqual(row["questions"], 912)
            reused = mode == "reuse"
            self.assertEqual(row["hits"], 892 if reused else 0)
            self.assertEqual(row["tokens_processed"], 57876 if reused else 129864)
        # Recorded times only. Never require a new host to meet this latency.
        self.assertLess(costs["reuse"]["us"], costs["split"]["us"])

    def test_exploratory_order_checks(self):
        for names, moved, correct, unsupported, holds, robust in (
            ("source", 51, 42, 34, 0, 1),
            ("role", 48, 45, 31, 0, 3),
            ("position", 40, 42, 32, 2, 0),
        ):
            row = self.report["exploratory"][names]
            self.assertEqual(row["comparisons"], 76)
            self.assertEqual(row["changed_on_swap"], 75 if names == "role" else 76)
            self.assertEqual(row["margin_moved_toward_expected"], moved)
            combined = row["both_orders"]
            self.assertEqual(
                (
                    combined["correct"],
                    combined["unsupported"],
                    combined["unnecessary_holds"],
                    len(combined["robust"]),
                ),
                (correct, unsupported, holds, robust),
            )

    def test_same_runner_and_weights_for_simple_controls(self):
        record = json.loads((DATA / "050fd827" / "controls.json").read_bytes())
        self.assertEqual(record["mounts"], self.metadata["mounts"])
        letters = []
        for row, check in zip(record["controls"], controls.CHECKS, strict=True):
            self.assertEqual(
                (row["instruction"], row["user"]), (check.instruction, check.user)
            )
            self.assertEqual(row["reused"], 0)
            a, b = row["scores"]
            self.assertNotEqual(a, b)
            letters.append("A" if a > b else "B")
        self.assertEqual("".join(letters), "ABAA")
