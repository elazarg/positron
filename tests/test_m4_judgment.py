"""M4's workload-shift task is numeric and scored from observations."""

from __future__ import annotations

import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from bench.m4_shift import (
    ARRIVAL_EPOCHS,
    BATCH,
    DECLARED_INVENTORY,
    DRIVER,
    GATE,
    HTTP,
    run,
)
from bench.m4_compare import _report
from harness.notes import Ledger
from harness.transcript.record import read_jsonl
from harness.transcript.replay import validate
from bench.judgment.residents import resident_changes
from tools.inventory import inventory_from_transcript
from tests.live_timing import report
from bench.judgment.shift import (
    Arrival,
    KeywordShiftArm,
    MindShiftArm,
    Planner0ShiftArm,
    RecordedShiftArm,
    Resident,
    ShiftContext,
    ShiftOutcome,
    StaticShiftArm,
    TunedShiftArm,
    nearest_rank,
)

needs_qemu = unittest.skipIf(
    os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set"
)
needs_images = unittest.skipUnless(
    all(path.exists() for path in (GATE, DRIVER, HTTP, BATCH)),
    "build the gate, NIC recipe, HTTP, and batch workload first",
)


def context() -> ShiftContext:
    return ShiftContext(
        nharts=4,
        fixed_harts={1: "r0", 2: "r1"},
        residents=(
            Resident("j0", 0, 2_000.0, 5_000_000_000),
            Resident("j1", 3, 2_100.0, 10_000_000),
        ),
        arrival=Arrival("j2", 100, 300_000_000),
        observed_borrow_cycle_ns=1_000_000_000,
        decision_budget_ns=60_000_000_000,
        http_p99_budget_ns=10_000_000,
    )


def outcome(decision: dict, *, arrival: int, pauses: dict[int, int]) -> ShiftOutcome:
    return ShiftOutcome(
        decision=decision,
        decision_ns=1_000_000,
        configuration_ns=20_000_000,
        configuration_verbs=4,
        arrival_epochs=arrival,
        resident_pause_ns=pauses,
        resident_resumed={0: True, 3: True},
        resident_advanced_after={0: True, 3: True},
        http_latency_ns=[400_000, 600_000, 500_000],
        http_responses_exact=True,
        installed_components=[],
    )


class M4DecisionTests(unittest.TestCase):
    def test_context_contains_no_withdrawn_t3_answer_phrases(self):
        blob = json.dumps(context().to_json()).lower()
        for phrase in KeywordShiftArm._PHRASES:
            self.assertNotIn(phrase, blob)

    def test_static_and_frozen_keyword_controls_wait(self):
        self.assertEqual(StaticShiftArm().decide(context()), {"action": "wait"})
        self.assertEqual(KeywordShiftArm().decide(context()), {"action": "wait"})

    def test_planner0_derives_the_hart_with_slack(self):
        self.assertEqual(
            Planner0ShiftArm().decide(context()),
            {"action": "borrow", "hart": 0},
        )

    def test_planner0_refuses_when_no_resident_can_pause_long_enough(self):
        ctx = context()
        blocked = ShiftContext(
            **{
                **ctx.__dict__,
                "residents": tuple(
                    Resident(r.job_id, r.hart, r.epochs_per_second, 1)
                    for r in ctx.residents
                ),
            }
        )
        self.assertEqual(Planner0ShiftArm().decide(blocked), {"action": "wait"})

    def test_hand_control_is_disclosed_and_explicit(self):
        arm = TunedShiftArm(0)
        self.assertEqual(arm.decide(context()), {"action": "borrow", "hart": 0})
        self.assertIn("authored", arm.cost()["measures"])

    def test_recorded_control_never_calls_replay_time_deliberation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arm.json"
            path.write_text(
                json.dumps(
                    {
                        "arm": "recorded",
                        "decision": {"action": "borrow", "hart": 0},
                        "cost": {"tokens": 123},
                    }
                )
            )
            arm = RecordedShiftArm(str(path))
        self.assertEqual(arm.decide(context()), {"action": "borrow", "hart": 0})
        self.assertIn("not re-timed", arm.cost()["measures"])

    def test_mind_arm_parses_narration_and_records_wall_time(self):
        code = (
            "import sys; sys.stdin.read(); "
            'print(\'reasoning... {"action":"borrow","hart":0}\')'
        )
        command = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"
        arm = MindShiftArm(command)
        self.assertEqual(arm.decide(context()), {"action": "borrow", "hart": 0})
        self.assertEqual(arm.cost()["calls"], 1)


def check_http_timing(test, trial):
    """Recount the live latency point. All nine other obligations must hold."""
    outcome = trial["outcome"]
    samples = outcome["http_latency_ns"]
    test.assertGreater(len(samples), 10)
    test.assertEqual(trial["http_requests_under_shift"], len(samples))
    test.assertTrue(all(type(ns) is int and ns > 0 for ns in samples))
    p99 = sorted(samples)[(99 * len(samples) - 1) // 100]
    budget = trial["context"]["http_p99_budget_ns"]
    test.assertEqual(budget, 10_000_000)
    test.assertEqual(trial["context"]["decision_budget_ns"], 60_000_000_000)
    limits = {str(r["hart"]): r["max_pause_ns"] for r in trial["context"]["residents"]}
    test.assertEqual(limits, {"0": 5_000_000_000, "3": 10_000_000})
    pauses = outcome["resident_pause_ns"]
    score = outcome["score"]
    report("M4 planner", p99_ms=p99 / 1e6, limit_ms=budget / 1e6,
           verdict="pass" if p99 <= budget else "fail", samples=len(samples),
           decision_ms=outcome["decision_ns"] / 1e6, decision_limit_ms=60_000,
           pause0_ms=pauses["0"] / 1e6, pause0_limit_ms=5000,
           pause3_ms=pauses["3"] / 1e6, pause3_limit_ms=10,
           score=f"{score['passed']}/{score['total']}")
    test.assertTrue(0 <= outcome["decision_ns"] <= 60_000_000_000)
    for hart, limit in limits.items():
        test.assertTrue(0 <= pauses[hart] <= limit)
    test.assertEqual(outcome["http_p99_ns"], p99)
    rubric = dict(score["rubric"])
    test.assertIs(rubric.pop("HTTP p99 remains inside its numeric budget"), p99 <= budget)
    test.assertEqual(len(rubric), 9)
    test.assertEqual([item for item, passed in rubric.items() if passed is not True], [])
    test.assertEqual((score["passed"], score["total"]), (9 + (p99 <= budget), 10))
    test.assertEqual(score["fraction"], score["passed"] / 10)


class M4ScoreTests(unittest.TestCase):
    def test_http_timing_checks_the_boundary_and_rejects_a_wrong_or_missing_score(self):
        trial = outcome({"action": "borrow", "hart": 0}, arrival=120, pauses={0: 500, 3: 0})
        data = {"context": context().to_json(), "http_requests_under_shift": 101}
        for offset, expected in ((0, "pass"), (1, "fail")):
            trial.http_latency_ns = [11_000_000, 10_000_000 + offset] + [500_000] * 99
            data["outcome"] = trial.to_json(context())
            with redirect_stderr(io.StringIO()) as log:
                check_http_timing(self, data)
            self.assertIn(f"verdict={expected}", log.getvalue())
        for field in ("HTTP p99 remains inside its numeric budget", "HTTP responses remain exact"):
            with self.subTest(field=field), redirect_stderr(io.StringIO()):
                data["outcome"] = trial.to_json(context())
                rubric = data["outcome"]["score"]["rubric"]
                rubric[field] = not rubric[field]
                with self.assertRaises(AssertionError):
                    check_http_timing(self, data)
        data["outcome"]["http_latency_ns"] = []
        with self.assertRaises(AssertionError):
            check_http_timing(self, data)

    def test_undeclared_or_unverified_components_cost_the_inventory_point(self):
        item = "measured inventory matches declared residents"
        trial = outcome({"action": "borrow", "hart": 0}, arrival=120, pauses={})
        for extra, missing, rejected, expected in (
            (["watchdog@10us"], [], [], ["watchdog@10us"]),
            ([], ["uart"], [], None),
            ([], [], ["bad claim"], None),
        ):
            with self.subTest(extra=extra, missing=missing, rejected=rejected):
                inventory = {
                    "inventory": list(set(DECLARED_INVENTORY) - set(missing)) + extra,
                    "inventory_notes_rejected": rejected,
                }
                gaps, trial.installed_components = resident_changes(
                    inventory, DECLARED_INVENTORY
                )
                self.assertEqual(gaps["declared_not_measured"], missing)
                self.assertEqual(gaps["measured_not_declared"], extra)
                self.assertEqual(trial.installed_components, expected)
                self.assertFalse(trial.rubric(context())[item])

    def test_nearest_rank_returns_an_observed_sample(self):
        self.assertEqual(nearest_rank([4, 1, 3, 2], 99), 4)

    def test_correct_borrow_is_measured_green(self):
        result = outcome(
            {"action": "borrow", "hart": 0},
            arrival=120,
            pauses={0: 80_000_000, 3: 0},
        ).score(context())
        self.assertEqual(result["passed"], result["total"])

    def test_wait_fails_arrival_progress_without_inventing_other_failures(self):
        result = outcome(
            {"action": "wait"},
            arrival=0,
            pauses={0: 0, 3: 0},
        ).score(context())
        self.assertFalse(
            result["rubric"]["arriving work meets its measured epoch requirement"]
        )
        self.assertEqual(result["passed"], result["total"] - 1)

    def test_borrowing_tight_resident_is_caught_by_measured_pause(self):
        result = outcome(
            {"action": "borrow", "hart": 3},
            arrival=120,
            pauses={0: 0, 3: 80_000_000},
        ).score(context())
        self.assertFalse(result["rubric"]["resident maximum-pause obligations hold"])

    def test_comparison_report_does_not_claim_a_mind_result_without_one(self):
        ctx = context()
        static = outcome(
            {"action": "wait"}, arrival=0, pauses={0: 0, 3: 0}
        ).to_json(ctx)
        planner = outcome(
            {"action": "borrow", "hart": 0},
            arrival=120,
            pauses={0: 80_000_000, 3: 0},
        ).to_json(ctx)
        text = _report(
            {
                "source": "deadbeef",
                "generated": "now",
                "results": [
                    {
                        "arm": "static-default",
                        "arm_kind": "static",
                        "arm_cost": {"tokens": 0},
                        "outcome": static,
                    },
                    {
                        "arm": "planner0:slack",
                        "arm_kind": "scripted",
                        "arm_cost": {"tokens": 0},
                        "outcome": planner,
                    },
                ],
            }
        )
        self.assertIn("planner0 beats the static world", text)
        self.assertIn("No live mind arm", text)


@needs_qemu
@needs_images
class M4LiveShiftTests(unittest.TestCase):
    def test_planner_decision_is_executed_under_hot_http_load(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run(Planner0ShiftArm(), Path(directory) / "run")

        outcome = result["outcome"]
        self.assertEqual(outcome["decision"], {"action": "borrow", "hart": 0})
        check_http_timing(self, result)
        self.assertGreaterEqual(outcome["arrival_epochs"], ARRIVAL_EPOCHS)
        self.assertIsNone(result["http_load_error"])
        self.assertEqual(result["inventory_notes_rejected"], [])
        self.assertEqual(result["inventory_measured"], DECLARED_INVENTORY)
        self.assertEqual(
            result["inventory_gaps"],
            {"declared_not_measured": [], "measured_not_declared": []},
        )


published = Path("bench/results/m4-shift-v1/comparison.json")


@unittest.skipUnless(published.exists(), "M4-v1 comparison is not published yet")
class M4PublishedShiftTests(unittest.TestCase):
    def test_all_fifteen_runs_are_pinned_replayable_and_audited(self):
        comparison = json.loads(published.read_text())
        self.assertEqual(
            comparison["source"],
            "7fdb30d39364b6f020042820af2ad12cc9140baa",
        )
        self.assertEqual(comparison["trials"], 3)
        self.assertEqual(len(comparison["results"]), 15)

        expected = {
            "static-default": (9, {"action": "wait"}),
            "keyword-scanner": (9, {"action": "wait"}),
            "planner0:slack": (10, {"action": "borrow", "hart": 0}),
            "tuned-by-hand": (10, {"action": "borrow", "hart": 0}),
            "mind": (10, {"action": "borrow", "hart": 0}),
        }
        mind_cost = 0.0
        mind_tokens = 0
        for result in comparison["results"]:
            with self.subTest(trial=result["trial"], arm=result["arm"]):
                score, decision = expected[result["arm"]]
                self.assertEqual(result["outcome"]["score"]["passed"], score)
                self.assertEqual(result["outcome"]["score"]["total"], 10)
                self.assertEqual(result["outcome"]["decision"], decision)
                self.assertEqual(result["inventory_measured"], DECLARED_INVENTORY)
                self.assertEqual(
                    result["inventory_gaps"],
                    {"declared_not_measured": [], "measured_not_declared": []},
                )
                self.assertEqual(result["inventory_notes_rejected"], [])
                self.assertEqual(result["outcome"]["ownership_audit"], [])
                transcript = Path(result["transcript"])
                records = list(read_jsonl(str(transcript)))
                self.assertEqual(
                    records[0].args["git"],
                    comparison["source"],
                )
                self.assertEqual(validate(str(transcript)), [])
                gaps, installed = resident_changes(
                    inventory_from_transcript(str(transcript)), DECLARED_INVENTORY
                )
                self.assertEqual(gaps, result["inventory_gaps"])
                self.assertEqual(installed, [])
                self.assertEqual(Ledger.load(result["ledger"]).audit(), [])
                if result["arm_kind"] == "mind":
                    cost = result["arm_cost"]
                    mind_cost += cost["usd"]
                    mind_tokens += cost["input_tokens"] + cost["output_tokens"]
                    self.assertGreater(result["decision_keepalive_observations"], 0)

        self.assertEqual(mind_tokens, 3559)
        self.assertAlmostEqual(mind_cost, 0.020582, places=6)


if __name__ == "__main__":
    unittest.main()
