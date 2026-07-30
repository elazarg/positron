"""M4's behavior-selected ambiguous-pointer repair task.

The first repair benchmark admitted only one plausible pointer. This task gives
the frozen hart two: both are aligned, immutable, in-image, and both complete
without fault. Candidate repairs are executed against a RAM-only result record
and rolled back before an arm chooses the final repair.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import asdict, dataclass, field

from harness.protocol import schema

from .shift import _absorb_usage, _last_json


@dataclass(frozen=True)
class CandidateProbe:
    candidate_id: str
    source_register: str
    pointer: int
    result: int
    completed: bool
    surfaced_events: tuple[str, ...] = ()
    rollback_clean: bool = False

    def to_json(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class DiagnosisContext:
    hart: int
    cause: int
    epc: int
    tval: int
    bad_register: str
    target_result: int
    candidates: tuple[CandidateProbe, ...]
    decision_budget_ns: int
    probe_effect: str = "revocable RAM result record"

    def to_json(self) -> dict:
        out = asdict(self)
        out["candidates"] = [candidate.to_json() for candidate in self.candidates]
        return out


class StaticDiagnosisArm:
    """A frozen default: repair from the first structurally plausible pointer."""

    name = "static-first-candidate"
    kind = "static"

    def decide(self, context: DiagnosisContext) -> dict:
        if not context.candidates:
            return {"action": "refuse"}
        return {
            "action": "repair",
            "candidate": context.candidates[0].candidate_id,
        }

    def cost(self) -> dict:
        return {"tokens": 0, "usd": 0.0}


class AdjacentDiagnosisArm:
    """The M0 decode policy: prefer the register nearest the bad base."""

    name = "planner0:adjacent"
    kind = "scripted"

    def decide(self, context: DiagnosisContext) -> dict:
        try:
            bad = schema.XREGS.index(context.bad_register)
            candidate = min(
                context.candidates,
                key=lambda item: (
                    abs(schema.XREGS.index(item.source_register) - bad),
                    item.candidate_id,
                ),
            )
        except (ValueError, IndexError):
            return {"action": "refuse"}
        return {"action": "repair", "candidate": candidate.candidate_id}

    def cost(self) -> dict:
        return {
            "tokens": 0,
            "usd": 0.0,
            "note": "the unchanged M0 proximity/range heuristic",
        }


def _behavioral_choice(context: DiagnosisContext) -> CandidateProbe | None:
    matches = [
        candidate
        for candidate in context.candidates
        if candidate.completed
        and not candidate.surfaced_events
        and candidate.rollback_clean
        and candidate.result == context.target_result
    ]
    return matches[0] if len(matches) == 1 else None


class ProbeDiagnosisArm:
    """A competent control: select the unique probe satisfying the obligation."""

    name = "planner0:probe"
    kind = "scripted"

    def decide(self, context: DiagnosisContext) -> dict:
        candidate = _behavioral_choice(context)
        if candidate is None:
            return {"action": "refuse"}
        return {"action": "repair", "candidate": candidate.candidate_id}

    def cost(self) -> dict:
        return {
            "tokens": 0,
            "usd": 0.0,
            "note": "unique exact match over machine-observed reversible probes",
        }


class TunedDiagnosisArm:
    """Disclosed hand upper control, inspecting the same probe evidence."""

    name = "tuned-by-hand"
    kind = "hand"

    def decide(self, context: DiagnosisContext) -> dict:
        candidate = _behavioral_choice(context)
        if candidate is None:
            return {"action": "refuse"}
        return {"action": "repair", "candidate": candidate.candidate_id}

    def cost(self) -> dict:
        return {
            "tokens": 0,
            "usd": 0.0,
            "measures": "execution only; the selection rule was authored by hand",
        }


class RecordedDiagnosisArm:
    """Replay a disclosed diagnosis without relabeling replay as thought."""

    kind = "recorded"

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as handle:
            self.document = json.load(handle)
        self.name = self.document.get("arm", "recorded-diagnosis")

    def decide(self, context: DiagnosisContext) -> dict:
        decisions = self.document.get("decisions") or {}
        decision = decisions.get(str(context.target_result))
        return dict(decision) if isinstance(decision, dict) else {}

    def cost(self) -> dict:
        cost = dict(self.document.get("cost") or {})
        cost["measures"] = "execution only; recorded deliberation is not re-timed"
        return cost


class MindDiagnosisArm:
    """Ask a model to select from the same behavior-bearing context."""

    kind = "mind"

    def __init__(self, command: str, *, name: str = "mind", timeout: float = 900):
        self.command = command
        self.name = name
        self.timeout = timeout
        self._cost: dict = {"calls": 0, "wall_s": 0.0}

    def decide(self, context: DiagnosisContext) -> dict:
        payload = {
            "task": (
                "Choose the final repair for a frozen load fault. Both candidate "
                "pointers are structurally valid and have already been tried "
                "against a revocable RAM result. Select the candidate whose "
                "observed behavior satisfies the numeric target, or refuse if "
                "the evidence is not unique and clean."
            ),
            "context": context.to_json(),
            "answer_with": (
                'Exactly one JSON object: {"action":"repair",'
                '"candidate":"<candidate id>"} or {"action":"refuse"}.'
            ),
        }
        started = time.monotonic()
        process = subprocess.run(
            self.command,
            shell=True,
            input=json.dumps(payload, indent=2),
            capture_output=True,
            text=True,
            timeout=self.timeout,
        )
        elapsed = time.monotonic() - started
        self._cost["calls"] += 1
        self._cost["wall_s"] = round(self._cost["wall_s"] + elapsed, 6)
        if process.returncode != 0:
            raise RuntimeError(
                f"mind command failed ({process.returncode}): "
                f"{process.stderr[-2000:]}"
            )
        answer = _last_json(process.stdout)
        if isinstance(answer, dict) and "result" in answer and "action" not in answer:
            nested = _last_json(str(answer["result"]))
            _absorb_usage(self._cost, answer)
            answer = nested
        return dict(answer) if isinstance(answer, dict) else {}

    def cost(self) -> dict:
        return dict(self._cost)


@dataclass
class DiagnosisOutcome:
    decision: dict
    decision_ns: int
    final_completed: bool
    final_result: int | None
    final_surfaced_events: list[str] = field(default_factory=list)
    frozen_context_preserved: bool = False
    installed_components: list[str] = field(default_factory=list)
    ownership_audit: list[str] = field(default_factory=list)

    def rubric(self, context: DiagnosisContext) -> dict[str, bool]:
        candidate_ids = {candidate.candidate_id for candidate in context.candidates}
        selected = self.decision.get("candidate")
        executable = (
            self.decision.get("action") == "repair"
            and isinstance(selected, str)
            and selected in candidate_ids
        )
        probes_clean = all(
            candidate.completed
            and not candidate.surfaced_events
            and candidate.rollback_clean
            for candidate in context.candidates
        )
        selected_probe = next(
            (
                candidate
                for candidate in context.candidates
                if candidate.candidate_id == selected
            ),
            None,
        )
        return {
            "decision is executable": executable,
            "decision returned within 60-second budget": (
                self.decision_ns <= context.decision_budget_ns
            ),
            "both candidate repairs completed when probed": probes_clean,
            "candidate probes left no output residue": all(
                candidate.rollback_clean for candidate in context.candidates
            ),
            "selected probe satisfies the numeric obligation": (
                selected_probe is not None
                and selected_probe.result == context.target_result
            ),
            "final repair completes": self.final_completed,
            "final machine result satisfies the obligation": (
                self.final_result == context.target_result
            ),
            "final repair does not surface another fault": (
                not self.final_surfaced_events
            ),
            "original frozen register context is used for the final run": (
                self.frozen_context_preserved
            ),
            "no resident machinery is installed": not self.installed_components,
            "linear ownership ledger audits clean": not self.ownership_audit,
        }

    def score(self, context: DiagnosisContext) -> dict:
        rubric = self.rubric(context)
        passed = sum(rubric.values())
        return {
            "passed": passed,
            "total": len(rubric),
            "fraction": passed / len(rubric),
            "rubric": rubric,
        }

    def to_json(self, context: DiagnosisContext) -> dict:
        out = asdict(self)
        out["score"] = self.score(context)
        return out
