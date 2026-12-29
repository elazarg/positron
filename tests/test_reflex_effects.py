"""Interventions, read feedback and safety on arbitrarily long streams."""

import csv
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from itertools import product
from pathlib import Path
from statistics import median

from bench.reflex_lab import controllers, device, effect_score, feedback, guest
from bench.reflex_lab import effect_audit as audit
from bench.reflex_lab.__main__ import experiment

RESULTS = guest.ROOT / "bench/results/reflex-lab/effects-9432cafd"
COMPACT = RESULTS.with_name("effects-5145e15b")


def decisions(table):
    return [[int(table >> k & 1)] * 2 for k in range(12)]


def host(*args):
    return subprocess.check_output(
        [
            "cargo",
            "run",
            "--quiet",
            "--release",
            "--locked",
            "--manifest-path",
            "workloads/reflex-lab/Cargo.toml",
            "--example",
            "effects",
            "--",
            *args,
        ],
        cwd=guest.ROOT,
    )


class Effects(unittest.TestCase):
    def test_only_an_intervention_can_distinguish_the_original_slots(self):
        for q in range(32):
            old = controllers.probe(controllers.CHALLENGES["mute"], q)
            self.assertEqual(old, feedback.probe(106, q))
            self.assertEqual(old, feedback.probe(74, q))
        for q in range(64):
            self.assertEqual(feedback.probe("stretch", q), feedback.probe(74, q))
            self.assertEqual(feedback.probe("streak", q), feedback.probe(106, q))
        self.assertEqual([feedback.probe(74, q) for q in (5, 37)], [1, 0])
        self.assertEqual([feedback.probe(106, q) for q in (5, 37)], [1, 1])
        self.assertEqual([feedback.probe(74, q) for q in (4, 36)], [1, 1])
        for m in feedback.PAIR:
            self.assertEqual(feedback.probe(m, 51), 0)
            self.assertEqual(feedback.probe(m, 55), 3)

    def test_more_service_can_break_the_deadline(self):
        before, after = (
            feedback.replay(98, 0, 1, decisions(table), (0,), 1)
            for table in (0xAAA, 0xAAB)
        )
        self.assertEqual(before["delivered"], [[0, 1]])
        self.assertEqual(after["delivered"], [[0, 2]])
        self.assertNotEqual(before["wire"], after["wire"])
        self.assertEqual(after["late"], [0])
        self.assertNotIn(0xAAB, audit.legal(98, 0, 1))

    def test_primed_streams_cannot_prove_safety_from_reset(self):
        # Always read except on an initially high signal. An empty
        # priming read enters an endless run of unconditional requests.
        table = 0xF7D
        self.assertEqual(feedback.patterns(42, 0, 1, decisions(table))["failed"], 0)
        self.assertNotIn(table, audit.legal(42, 0, 1))

    def test_hidden_completion_does_not_change_the_controller(self):
        for table in (0xFFF, 0xAAA, 0x03F):
            blind, visible = (
                feedback.replay(74, 1, ack, decisions(table), (0, 1, 2), 3)
                for ack in (0, 1)
            )
            self.assertEqual(set(blind.pop("completions")), {"0"})
            self.assertIn("1", visible.pop("completions"))
            self.assertEqual(blind, visible)

    def test_costs_and_failures_include_priming_and_both_phases(self):
        for m in (0, 5, 22, 42, 66, 74, 113, 127):
            for slack, ack in product(range(2), repeat=2):
                legal = audit.legal(m, slack, ack)
                for table in (0xFFF, 0xAAA, 0x69A, audit.best((m,), slack, ack)[1]):
                    result = feedback.patterns(m, slack, ack, decisions(table))
                    if table in legal:
                        self.assertEqual(result["failed"], 0)
                        self.assertEqual(result["services"], legal[table])
                    if table == 0xAAA:
                        self.assertEqual(
                            result["services"], audit.services((m & 63) * 65)
                        )
                    if table == 0xFFF:
                        self.assertEqual(result["services"], 13 * 512)

    @unittest.skipUnless(shutil.which("cargo"), "Requires Cargo")
    def test_all_2097152_table_outcomes(self):
        matrix = host("--matrix")
        offset = 0
        for slack, ack, m in product(range(2), range(2), feedback.FAMILY):
            legal = audit.legal(m, slack, ack)
            expected = tuple(legal.get(i, 65535) for i in audit.TABLES)
            actual = struct.unpack_from("<4096H", matrix, offset)
            if actual != expected:
                i = next(i for i in audit.TABLES if actual[i] != expected[i])
                self.fail(
                    f"slack {slack}, ack {ack}, model {m}, table {i:#05x}, {actual[i]} vs {expected[i]}"
                )
            offset += 8192
        self.assertEqual(offset, len(matrix))

    @unittest.skipUnless(shutil.which("cargo"), "Requires Cargo")
    def test_compact_search_preserves_the_cost_and_table_in_every_belief(self):
        # The Rust comparison rejects even a different tie on the same cost.
        output = host("--candidates")
        self.assertEqual(output, (COMPACT / "candidates.csv").read_bytes())
        rows = list(csv.DictReader(output.decode().splitlines()))
        self.assertEqual(
            [tuple(map(int, r.values())) for r in rows],
            [
                (0, 0, 2187, 256, 9, 9, 0, 0),
                (0, 1, 2187, 4096, 45, 31, 0, 0),
                (1, 0, 2187, 256, 12, 12, 661, 661),
                (1, 1, 2187, 4096, 48, 34, 601, 601),
            ],
        )

    def test_smaller_search_changes_only_the_planner_and_stack(self):
        original, compact = [
            json.loads((path / "run.json").read_bytes()) for path in (RESULTS, COMPACT)
        ]
        self.assertEqual(
            {
                k
                for k in original.keys() | compact.keys()
                if original.get(k) != compact.get(k)
            },
            {"checker", "stack_changed_bytes_from_top"},
        )
        planners = {"original": original, "compact": compact}
        times = {name: [] for name in planners}
        boots = json.loads((COMPACT / "boots.json").read_bytes())
        self.assertEqual(len(boots), 12)
        for i, boot in enumerate(boots):
            pair, index = divmod(i, 2)
            name = ("original", "compact")[index ^ (pair % 2)]
            self.assertEqual((boot["pair"], boot["planner"]), (pair, name))
            for key in ("checker", "stack_changed_bytes_from_top"):
                self.assertEqual(boot[key], planners[name][key])
            tasks = list(product((0, 1), repeat=2))
            self.assertEqual(
                [(r["slack"], r["feedback"]) for r in boot["runs"]],
                tasks[::-1] if pair % 2 else tasks,
            )
            self.assertTrue(all(r["ns"] > 0 for r in boot["runs"]))
            times[name].append(sum(r["ns"] for r in boot["runs"]))
        self.assertEqual(
            [round(median(samples) / 1e6, 1) for samples in times.values()],
            [632.1, 37.7],
        )

    @unittest.skipUnless(shutil.which("cargo"), "Requires Cargo")
    def test_all_budgets_and_fixed_questions(self):
        output = host().decode()
        self.assertEqual(output, (RESULTS / "host.csv").read_text())
        rows = list(csv.DictReader(output.splitlines()))
        for actual, expected in zip(rows, audit.sweep()["curves"], strict=True):
            fixed = expected["fixed"]
            self.assertEqual(
                actual, {k: str(v) for k, v in expected.items() if k != "fixed"}
            )
            self.assertLessEqual(expected["services"], fixed["services"])
            self.assertLessEqual(len(fixed["questions"]), expected["budget"])
            if not expected["intervene"]:
                self.assertTrue(all(q < 32 for q in fixed["questions"]))

    def test_recorded_decisions_and_service(self):
        run = json.loads((RESULTS / "run.json").read_text())
        out = io.StringIO()
        effect_score.write(run, out)
        self.assertEqual(out.getvalue(), (RESULTS / "comparison.csv").read_text())
        for group in csv.DictReader(out.getvalue().splitlines()):
            for k in ("withheld", "fixture_failed", "failed", "wrong"):
                self.assertEqual(int(group[k]), 0)
            self.assertEqual(int(group["ambiguous"]), 128)
            self.assertEqual(int(group["streams"]), 65536)

    def test_reject_changed_answers_and_duplicate_attachments(self):
        for field in ("probe", "result", "duplicate", "refusal"):
            with self.subTest(field=field):
                run = json.loads((RESULTS / "run.json").read_text())
                r = run["trials"][0]
                if field == "probe":
                    r["selection"]["probes"][0][1] ^= 1
                elif field == "result":
                    r["native"]["completions"] = ""
                elif field == "duplicate":
                    run["trials"][1] = r
                else:
                    run["refusals"]["missing"]["probes"][0][1] = 0
                with self.assertRaises(ValueError):
                    effect_score.check_trials(run)

    def test_hidden_losses_match_successful_observations(self):
        # Post-run diagnostic. For each failure exhibit a successful run
        # that looks exactly the same at the handler's interface.
        run = json.loads((RESULTS / "run.json").read_text())

        def check(settings, failure, length, phase):
            sources = tuple(tag for tag, _ in failure["delivered"])
            success = feedback.replay(*settings, sources, length, phase)
            self.assertTrue(failure["missed"])
            self.assertTrue(success["ok"])
            for field in ("wire", "requests", "completions", "delivered"):
                self.assertEqual(failure[field], success[field])

        fixtures = short = 0
        for r in run["trials"]:
            model = r["model"]
            if model not in feedback.EXTRAS:
                continue
            counterpart = {"stretch": 74, "streak": 106}[model]
            slack, ack = r["slack"], r["feedback"]
            self.assertEqual(
                r["selection"], audit.select(counterpart, slack, ack, r["intervene"])
            )
            table = r["selection"]["table"]
            transitions = run["programs"][str(table)]["transitions"]

            settings = (counterpart, slack, ack, transitions)
            if not r["native"]["ok"]:
                check(settings, r["native"], 16, 0)
                fixtures += 1
            failures = 0
            for mask, phase in product(range(256), range(2)):
                sources = tuple(i for i in range(8) if mask & (1 << i))
                replay = feedback.replay(
                    model, slack, ack, transitions, sources, 8, phase
                )
                if not replay["ok"]:
                    check(settings, replay, 8, phase)
                    failures += 1
            self.assertEqual(failures, r["replay"]["failed"])
            short += failures
        self.assertEqual((fixtures, short), (6, 1424))

    @unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
    @unittest.skipUnless(
        guest.GATE.exists() and guest.IMAGE.exists() and shutil.which("cargo"),
        "Build gate and reflex-lab first",
    )
    def test_two_slots_on_the_guest(self):
        with tempfile.TemporaryDirectory() as folder:
            run = experiment(Path(folder), checker="effects", pair=True)
        effect_score.check_trials(run, pair=True)
        self.assertLess(run["checker"]["bytes"], 8192)
        self.assertEqual(len(run["trials"]), 16)
        self.assertEqual(set(run["refusals"]), {"missing", "impossible"})
        for r in run["trials"]:
            self.assertTrue(r["native"]["ok"])
            self.assertEqual(r["native"]["events"], device.expected_events("thinkpad"))
            self.assertEqual(r["replay"]["failed"], 0)
            if not r["feedback"]:
                self.assertEqual(set(r["native"]["completions"]), {"0"})
            if not r["intervene"]:
                self.assertIsNone(r["selection"]["witness"])
            if r["model"] == 74 and r["intervene"] and r["feedback"]:
                self.assertEqual(r["selection"]["witness"], [5, 1, 0])
                self.assertEqual(r["observed"], [1, 0])
        pair = next(r for r in run["trials"] if r.get("observed"))
        pair["observed"][0] ^= 1
        with self.assertRaisesRegex(ValueError, "Observation"):
            effect_score.check_trials(run, pair=True)
        pair["observed"][0] ^= 1
        table = run["trials"][0]["selection"]["table"]
        run["programs"][str(table)]["transitions"][0][1] ^= 1
        with self.assertRaisesRegex(ValueError, "Transitions"):
            effect_score.check_trials(run, pair=True)
