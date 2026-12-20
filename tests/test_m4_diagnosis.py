"""M4's second task selects repairs from reversible machine behavior."""

from __future__ import annotations

import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

from bench.judgment.diagnosis import (
    AdjacentDiagnosisArm,
    CandidateProbe,
    DiagnosisContext,
    DiagnosisOutcome,
    MindDiagnosisArm,
    ProbeDiagnosisArm,
    StaticDiagnosisArm,
    TunedDiagnosisArm,
)
from bench.m4_diagnosis import DECLARED_INVENTORY, GATE, WORKLOAD, run
from bench.m4_diagnosis_compare import _report, _tokens
from harness.notes import Ledger
from harness.transcript.record import read_jsonl
from harness.transcript.replay import validate
from bench.judgment.residents import resident_changes
from tools.inventory import inventory_from_transcript

needs_qemu = unittest.skipIf(
    os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set"
)
needs_images = unittest.skipUnless(
    all(path.exists() for path in (GATE, WORKLOAD)),
    "build the gate and probe-repair workload first",
)


def context(*, target: int = 22, dirty: bool = False) -> DiagnosisContext:
    return DiagnosisContext(
        hart=0,
        cause=5,
        epc=0x8050_0016,
        tval=0,
        bad_register="t0",
        target_result=target,
        candidates=(
            CandidateProbe(
                "c0",
                "t1",
                0x8050_0038,
                11,
                True,
                rollback_clean=True,
            ),
            CandidateProbe(
                "c1",
                "t2",
                0x8050_0058,
                22,
                True,
                surfaced_events=("trap",) if dirty else (),
                rollback_clean=not dirty,
            ),
        ),
        decision_budget_ns=60_000_000_000,
    )


class M4DiagnosisDecisionTests(unittest.TestCase):
    def test_static_and_m0_adjacent_controls_choose_the_first_pointer(self):
        expected = {"action": "repair", "candidate": "c0"}
        self.assertEqual(StaticDiagnosisArm().decide(context()), expected)
        self.assertEqual(AdjacentDiagnosisArm().decide(context()), expected)

    def test_probe_control_selects_observed_behavior_not_register_proximity(self):
        self.assertEqual(
            ProbeDiagnosisArm().decide(context()),
            {"action": "repair", "candidate": "c1"},
        )

    def test_probe_control_refuses_ambiguous_or_dirty_evidence(self):
        self.assertEqual(
            ProbeDiagnosisArm().decide(context(target=99)),
            {"action": "refuse"},
        )
        self.assertEqual(
            ProbeDiagnosisArm().decide(context(dirty=True)),
            {"action": "refuse"},
        )

    def test_hand_control_discloses_out_of_band_authorship(self):
        arm = TunedDiagnosisArm()
        self.assertEqual(
            arm.decide(context()),
            {"action": "repair", "candidate": "c1"},
        )
        self.assertIn("authored", arm.cost()["measures"])

    def test_mind_arm_parses_narration_and_records_the_call(self):
        code = (
            "import sys; sys.stdin.read(); "
            'print(\'evidence first {"action":"repair","candidate":"c1"}\')'
        )
        command = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"
        arm = MindDiagnosisArm(command)
        self.assertEqual(
            arm.decide(context()),
            {"action": "repair", "candidate": "c1"},
        )
        self.assertEqual(arm.cost()["calls"], 1)


class M4DiagnosisScoreTests(unittest.TestCase):
    def test_an_omitted_or_expanded_inventory_cannot_earn_the_point(self):
        trial = DiagnosisOutcome(
            decision={"action": "repair", "candidate": "c1"},
            decision_ns=1, final_completed=True, final_result=22,
        )
        item = "measured inventory matches declared residents"
        self.assertFalse(trial.rubric(context())[item])
        trial.installed_components = ["code@0x90000000"]
        self.assertFalse(trial.rubric(context())[item])

    def test_behavior_selected_repair_is_entirely_machine_green(self):
        ctx = context()
        score = DiagnosisOutcome(
            decision={"action": "repair", "candidate": "c1"},
            decision_ns=1_000_000,
            final_completed=True,
            final_result=ctx.target_result,
            frozen_context_preserved=True,
            installed_components=[],
        ).score(ctx)
        self.assertEqual(score["passed"], score["total"])

    def test_plausible_but_wrong_repair_completes_and_still_fails(self):
        score = DiagnosisOutcome(
            decision={"action": "repair", "candidate": "c0"},
            decision_ns=1_000_000,
            final_completed=True,
            final_result=11,
            frozen_context_preserved=True,
            installed_components=[],
        ).score(context())
        self.assertTrue(score["rubric"]["final repair completes"])
        self.assertFalse(
            score["rubric"]["final machine result satisfies the obligation"]
        )
        self.assertEqual(score["passed"], score["total"] - 2)

    def test_control_report_compares_balanced_scenarios(self):
        self.assertEqual(
            _tokens(
                {
                    "input_tokens": 2,
                    "output_tokens": 19,
                    "cache_creation_input_tokens": 100,
                    "cache_read_input_tokens": 200,
                }
            ),
            321,
        )

        def result(arm, kind, scenario, candidate, observed):
            ctx = context(target=11 if scenario == "c0" else 22)
            return {
                "trial": 1,
                "scenario": scenario,
                "arm": arm,
                "arm_kind": kind,
                "arm_cost": {"tokens": 0},
                "outcome": DiagnosisOutcome(
                    decision={"action": "repair", "candidate": candidate},
                    decision_ns=1_000_000,
                    final_completed=True,
                    final_result=observed,
                    frozen_context_preserved=True,
                    installed_components=[],
                ).to_json(ctx),
            }

        results = [
            result("static-first-candidate", "static", "c0", "c0", 11),
            result("static-first-candidate", "static", "c1", "c0", 11),
            result("planner0:probe", "scripted", "c0", "c0", 11),
            result("planner0:probe", "scripted", "c1", "c1", 22),
            result("tuned-by-hand", "hand", "c0", "c0", 11),
            result("tuned-by-hand", "hand", "c1", "c1", 22),
        ]
        text = _report(
            {
                "source": "deadbeef",
                "generated": "now",
                "results": results,
            }
        )
        self.assertIn("probe planner beats the static", text)
        self.assertIn("probe planner matches the disclosed hand", text)
        self.assertIn("No live mind arm", text)


@needs_qemu
@needs_images
class M4LiveDiagnosisTests(unittest.TestCase):
    def test_probe_planner_repairs_the_nonadjacent_candidate_on_a_live_machine(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run(
                ProbeDiagnosisArm(),
                Path(directory) / "run",
                target_candidate="c1",
            )

        outcome = result["outcome"]
        self.assertEqual(
            outcome["decision"],
            {"action": "repair", "candidate": "c1"},
        )
        self.assertEqual(outcome["score"]["passed"], outcome["score"]["total"])
        self.assertEqual(result["fault"]["bad_register"], "t0")
        self.assertEqual(
            [candidate["source_register"] for candidate in result["context"]["candidates"]],
            ["t1", "t2"],
        )
        self.assertEqual(result["inventory_measured"], DECLARED_INVENTORY)
        self.assertEqual(result["inventory_notes_rejected"], [])
        self.assertEqual(
            result["inventory_gaps"],
            {"declared_not_measured": [], "measured_not_declared": []},
        )


published = Path("bench/results/m4-diagnosis-v1/comparison.json")


@unittest.skipUnless(published.exists(), "M4 diagnosis comparison is not published yet")
class M4PublishedDiagnosisTests(unittest.TestCase):
    def test_all_thirty_runs_are_pinned_reversible_replayable_and_audited(self):
        comparison = json.loads(published.read_text())
        self.assertEqual(
            comparison["source"],
            "53ee0eddd6fc0f4d5f7b3b2a781612299fbae241",
        )
        self.assertEqual(comparison["trials"], 3)
        self.assertEqual(comparison["scenarios"], ["c0", "c1"])
        self.assertEqual(len(comparison["results"]), 30)

        fixed = {"static-first-candidate", "planner0:adjacent"}
        adaptive = {"planner0:probe", "tuned-by-hand", "mind"}
        mind_cost = 0.0
        mind_tokens = 0
        for result in comparison["results"]:
            with self.subTest(
                trial=result["trial"],
                scenario=result["scenario"],
                arm=result["arm"],
            ):
                scenario = result["scenario"]
                arm = result["arm"]
                outcome = result["outcome"]
                expected_candidate = "c0" if arm in fixed else scenario
                self.assertIn(arm, fixed | adaptive)
                self.assertEqual(
                    outcome["decision"],
                    {"action": "repair", "candidate": expected_candidate},
                )
                expected_score = 9 if arm in fixed and scenario == "c1" else 11
                self.assertEqual(outcome["score"]["passed"], expected_score)
                self.assertEqual(outcome["score"]["total"], 11)
                for candidate in result["context"]["candidates"]:
                    self.assertTrue(candidate["completed"])
                    self.assertTrue(candidate["rollback_clean"])
                    self.assertEqual(candidate["surfaced_events"], [])
                self.assertEqual(result["inventory_measured"], DECLARED_INVENTORY)
                self.assertEqual(
                    result["inventory_gaps"],
                    {"declared_not_measured": [], "measured_not_declared": []},
                )
                self.assertEqual(result["inventory_notes_rejected"], [])
                self.assertEqual(outcome["ownership_audit"], [])
                transcript = Path(result["transcript"])
                records = list(read_jsonl(str(transcript)))
                self.assertEqual(records[0].args["git"], comparison["source"])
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
                    mind_tokens += sum(
                        value
                        for key, value in cost.items()
                        if key.endswith("_tokens") and key != "total_tokens"
                    )
                    self.assertGreater(
                        result["decision_keepalive_observations"],
                        0,
                    )

        self.assertEqual(mind_tokens, 58_118)
        self.assertAlmostEqual(mind_cost, 0.061144, places=6)


if __name__ == "__main__":
    unittest.main()
