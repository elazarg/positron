"""Compare the RV64 planner's read vocabulary with the independent host model."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from bench.control_language import reads
from bench.readback import audit, revision

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("cargo"), "Rust host example requires Cargo")
class Decisions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        output = subprocess.check_output(
            [
                "cargo",
                "run",
                "--quiet",
                "--locked",
                "--manifest-path",
                "workloads/reflex-lab/Cargo.toml",
                "--example",
                "readback",
                "--",
                "--decisions",
            ],
            cwd=ROOT,
            text=True,
        )
        cls.lines = output.splitlines()
        cls.tables = reads.checked(cls.lines)

    def test_sample_one_size_per_interval(self):
        for low in reads.SIZES:
            for unit in audit.QUESTIONS:
                spans = {
                    audit.rounded(size, unit) for size in range(low, low + audit.BLOCK)
                }
                self.assertEqual(len(spans), 1)

    def test_reject_missing_extra_or_inconsistent_predictions(self):
        for lines in (
            self.lines[:-1],
            self.lines + self.lines[-1:],
            self.lines[1:],
            self.lines[:1] + ["1,1,1,0,1,0"] + self.lines[2:],
        ):
            with self.assertRaises(ValueError):
                reads.checked(lines)

    def test_all_fallbacks_are_the_distinct_usable_spans_in_order(self):
        for size, table in self.tables.items():
            for prior in reads.PRIORS:
                first, spans, _ = reads.describe(table, prior)
                expected = tuple(sorted(audit.actions(prior, size) - {0}))
                self.assertEqual(spans, expected)
                self.assertEqual(first, spans[0] if spans else 0)

    def test_a_command_cannot_replace_its_predictions(self):
        unknown = revision.candidates(0, 0)
        declared = revision.candidates(512, 512)
        retained = self.tables[1][declared].charged
        self.assertEqual(
            reads.INITIAL,
            {unknown, *(revision.candidates(512, 512 * n) for n in audit.QUESTIONS)},
        )
        table = self.tables[1]
        a, b, c = (reads.describe(table, m) for m in (unknown, declared, retained))
        self.assertEqual(a[0], b[0])
        self.assertEqual(a[1], (512, 1024, 2048, 4096))
        self.assertEqual(b[:2], c[:2])
        self.assertEqual(b[2], ((512, False, True),))
        self.assertEqual(c[2], ((512, False, False),))
        self.assertEqual(
            reads.describe(self.tables[3585], 1), reads.describe(self.tables[3585], 8)
        )
        self.assertNotEqual(reads.describe(table, 1), reads.describe(table, 8))

    def test_counts_for_general_and_adapter_specific_questions(self):
        result = reads.summarize(self.tables)
        self.assertEqual(
            result["all_sizes"],
            {"priors": 511, "first": 5, "fallbacks": 16, "predictions": 276},
        )
        self.assertEqual(
            result["bands"][0]["adapter"],
            {"priors": 12, "first": 4, "fallbacks": 7, "predictions": 12},
        )
        self.assertEqual(
            result["bands"][-1]["adapter"],
            {"priors": 10, "first": 1, "fallbacks": 1, "predictions": 3},
        )

    def test_every_recorded_model_read_agrees_with_the_table(self):
        trial = json.loads(
            (ROOT / "bench/results/readback/210e97df/trial.json").read_bytes()
        )
        total = 0
        for case in trial["modeled"]:
            table = self.tables[case["size"]]
            reachable = reads.reachable(table)
            for attempt in case["attempts"]:
                for row in attempt["reads"]:
                    self.assertIn(row["prior"], reachable)
                    self.assertEqual(
                        table[row["prior"]], (row["requested"], *row["groups"])
                    )
                    total += 1
        self.assertEqual(total, 164)
