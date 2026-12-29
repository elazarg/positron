"""Replay the observations in the control language report without a model."""

import json
import unittest
from pathlib import Path

from bench.control_language import scope

DATA = Path(__file__).resolve().parents[1] / "bench/results/control-language"


class Evidence(unittest.TestCase):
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
