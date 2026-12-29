"""Replay the observations in the control language report without a model."""

import json
import unittest
from pathlib import Path

from bench.control_language import reads, scope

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
