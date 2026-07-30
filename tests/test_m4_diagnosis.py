"""M4's second task selects repairs from reversible machine behavior."""

from __future__ import annotations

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

needs_qemu = unittest.skipIf(
    os.environ.get("MAXWELL_NO_QEMU"), "MAXWELL_NO_QEMU is set"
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
    def test_behavior_selected_repair_is_entirely_machine_green(self):
        ctx = context()
        score = DiagnosisOutcome(
            decision={"action": "repair", "candidate": "c1"},
            decision_ns=1_000_000,
            final_completed=True,
            final_result=ctx.target_result,
            frozen_context_preserved=True,
        ).score(ctx)
        self.assertEqual(score["passed"], score["total"])

    def test_plausible_but_wrong_repair_completes_and_still_fails(self):
        score = DiagnosisOutcome(
            decision={"action": "repair", "candidate": "c0"},
            decision_ns=1_000_000,
            final_completed=True,
            final_result=11,
            frozen_context_preserved=True,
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


if __name__ == "__main__":
    unittest.main()
