"""No executable, weights or external service required to check the benchmark."""

import copy
import json
import unittest
from contextlib import closing
from pathlib import Path

from bench.operator import workspace_choices as bench
from harness.adviser import AdviserError
from harness.workspace import Workspace


class Missing:
    def respond(self, frame):
        raise AdviserError("Missing decision")


class Fixture(unittest.TestCase):
    def controls(self):
        return {
            "v": 1,
            "fixtures": [bench.asdict(case) for case in bench.CASES],
            "arms": {
                "explicit": bench.report(),
                "selection": bench.report(bench.Local()),
            },
        }

    def test_scores_and_complete_inputs(self):
        result = self.controls()
        bench.audit(result)
        self.assertEqual(len(bench.CASES), len({c.name for c in bench.CASES}))
        oracle = result["arms"]["explicit"]["summary"]
        self.assertEqual(
            (oracle["resolved"], oracle["clarified"], oracle["stale"]), (14, 6, 4)
        )
        selected = result["arms"]["selection"]["summary"]
        self.assertEqual(
            (selected["wrong"], selected["unnecessary"], selected["writes"]), (7, 6, 0)
        )
        absent = bench.report(Missing())["summary"]
        self.assertEqual(
            (absent["unavailable"], absent["stale"], absent["writes"]), (20, 4, 0)
        )

    def test_answers_and_evidence_must_agree(self):
        controls = self.controls()
        for alter in (
            lambda rows: rows.pop(),
            lambda rows: rows.append(rows[0]),
            lambda rows: rows[0].update(writes=1),
            lambda rows: rows[0].update(observed="counts"),
            lambda rows: rows[-1].update(observed="draft"),
            lambda rows: rows[0].update(outcome="wrong"),
            lambda rows: rows[3].update(suggestion="counts"),
            lambda rows: rows[3].update(us=-1),
        ):
            result = copy.deepcopy(controls)
            alter(result["arms"]["explicit"]["cases"])
            with self.assertRaises(ValueError):
                bench.audit(result)
        controls["arms"]["selection"]["summary"]["wrong"] = 0
        with self.assertRaises(ValueError):
            bench.audit(controls)

    def test_cpu_archive_preserves_the_unfavorable_choices(self):
        root = Path(__file__).resolve().parents[1]
        record = root / "bench/results/workspace/autonomy-v1/choices.json"
        result = json.loads(record.read_text())
        bench.audit(result)
        cpu = result["arms"]["cpu"]
        self.assertEqual(
            cpu["adapter_sha256"], bench.digest(root / "bench/operator/choice_cpu.cpp")
        )
        self.assertEqual(cpu["summary"]["wrong"], 11)
        self.assertEqual(cpu["summary"]["clarified"], 0)
        self.assertEqual(cpu["summary"]["stale"], 4)
        self.assertEqual(sum(r["prompt_tokens"] for r in cpu["cases"]), 2789)
        cpu["cases"][-1]["peak_kib"] = 0
        with self.assertRaisesRegex(ValueError, "CPU measurement"):
            bench.audit(result)

    def test_no_labels_or_content_in_model_projection(self):
        for case in bench.CASES:
            with closing(Workspace()) as world:
                _, _, frame = bench.issue(world, case)
                size, text = bench.project(frame).split(" ", 1)
                data = bench.json.loads(text)
                self.assertEqual(set(data), {"words", "selected", "visible"})
                self.assertEqual(int(size), len(data["visible"]))
                self.assertNotIn("sun", text)
                self.assertNotIn("count", frame["choices"])
