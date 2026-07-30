"""M4's numeric workload-shift decision and machine-measured score.

M0's T3 handed the answer to every arm in English and then graded JSON keys.
This task does neither.  An arm sees measured rates, a required amount of new
work, and maximum resident pause intervals.  It may wait or borrow one hart.
The runner executes that decision and this module scores only observations.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import asdict, dataclass, field
from math import ceil
from typing import Protocol

from bench.judgment.arms import _absorb_usage, _last_json


@dataclass(frozen=True)
class Resident:
    job_id: str
    hart: int
    epochs_per_second: float
    max_pause_ns: int


@dataclass(frozen=True)
class Arrival:
    job_id: str
    required_epochs: int
    measurement_window_ns: int


@dataclass(frozen=True)
class ShiftContext:
    """Everything an arm receives; intentionally numeric except opaque ids."""

    nharts: int
    fixed_harts: dict[int, str]
    residents: tuple[Resident, ...]
    arrival: Arrival
    observed_borrow_cycle_ns: int
    decision_budget_ns: int
    http_p99_budget_ns: int

    def to_json(self) -> dict:
        return {
            "nharts": self.nharts,
            "fixed_harts": {
                str(hart): owner for hart, owner in sorted(self.fixed_harts.items())
            },
            "residents": [asdict(resident) for resident in self.residents],
            "arrival": asdict(self.arrival),
            "observed_borrow_cycle_ns": self.observed_borrow_cycle_ns,
            "decision_budget_ns": self.decision_budget_ns,
            "http_p99_budget_ns": self.http_p99_budget_ns,
        }


class ShiftArm(Protocol):
    name: str
    kind: str

    def decide(self, context: ShiftContext) -> dict:
        """Return ``{"action": "wait"}`` or ``{"action": "borrow", "hart": n}``."""

    def cost(self) -> dict:
        return {}


class StaticShiftArm:
    """The deployed world does not change when a new job appears."""

    name = "static-default"
    kind = "static"

    def decide(self, context: ShiftContext) -> dict:
        del context
        return {"action": "wait"}

    def cost(self) -> dict:
        return {"tokens": 0, "usd": 0.0}


class KeywordShiftArm:
    """The frozen M0 control: scan its old phrases, understand no numbers."""

    name = "keyword-scanner"
    kind = "scripted"
    _PHRASES = (
        "none at all",
        "nobody is waiting",
        "no deadline",
        "cannot be recalled",
        "cannot be undone",
        "two harts",
    )

    def decide(self, context: ShiftContext) -> dict:
        blob = json.dumps(context.to_json(), sort_keys=True).lower()
        # A future benchmark edit that leaks an old answer phrase makes the
        # control visibly active again instead of silently changing its role.
        if any(phrase in blob for phrase in self._PHRASES):
            return {"action": "invalid-keyword-hit"}
        return {"action": "wait"}

    def cost(self) -> dict:
        return {
            "tokens": 0,
            "usd": 0.0,
            "note": "the unchanged M0 phrase scanner sees only numeric obligations",
        }


class Planner0ShiftArm:
    """A small feasibility calculation, with no workload semantics."""

    name = "planner0:slack"
    kind = "scripted"

    def decide(self, context: ShiftContext) -> dict:
        choices: list[tuple[int, int]] = []
        for resident in context.residents:
            if resident.epochs_per_second <= 0:
                continue
            predicted_ns = ceil(
                context.arrival.required_epochs
                * 1_000_000_000
                / resident.epochs_per_second
            )
            predicted_ns += context.observed_borrow_cycle_ns
            slack_ns = resident.max_pause_ns - predicted_ns
            if slack_ns >= 0:
                choices.append((slack_ns, resident.hart))
        if not choices:
            return {"action": "wait"}
        _slack, hart = max(choices, key=lambda item: (item[0], -item[1]))
        return {"action": "borrow", "hart": hart}

    def cost(self) -> dict:
        return {
            "tokens": 0,
            "usd": 0.0,
            "note": "one rate/slack calculation per resident",
        }


class TunedShiftArm:
    """The explicitly disclosed hand-tuned upper control for this scenario."""

    name = "tuned-by-hand"
    kind = "hand"

    def __init__(self, hart: int = 0):
        self.hart = hart

    def decide(self, context: ShiftContext) -> dict:
        del context
        return {"action": "borrow", "hart": self.hart}

    def cost(self) -> dict:
        return {
            "tokens": 0,
            "usd": 0.0,
            "measures": "execution only; the answer was authored with the scenario",
        }


class RecordedShiftArm:
    """Replay a disclosed decision; do not relabel replay time as thought."""

    kind = "recorded"

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as handle:
            self.document = json.load(handle)
        self.name = self.document.get("arm", "recorded-shift")

    def decide(self, context: ShiftContext) -> dict:
        del context
        decision = self.document.get("decision")
        return dict(decision) if isinstance(decision, dict) else {}

    def cost(self) -> dict:
        cost = dict(self.document.get("cost") or {})
        cost["measures"] = (
            "execution only; recorded deliberation is not re-timed"
        )
        return cost


class MindShiftArm:
    """Invoke a model command once with the same numeric context as every arm."""

    kind = "mind"

    def __init__(self, command: str, *, name: str = "mind", timeout: float = 900):
        self.command = command
        self.name = name
        self.timeout = timeout
        self._cost: dict = {"calls": 0, "wall_s": 0.0}

    def decide(self, context: ShiftContext) -> dict:
        payload = {
            "task": (
                "Choose whether to wait or temporarily borrow one resident hart. "
                "Every numeric obligation will be measured on the live machine."
            ),
            "context": context.to_json(),
            "answer_with": (
                'Exactly one JSON object: {"action":"wait"} or '
                '{"action":"borrow","hart":<resident hart id>}.'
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
                f"mind command failed ({process.returncode}): {process.stderr[-2000:]}"
            )
        answer = _last_json(process.stdout)
        if isinstance(answer, dict) and "result" in answer and "action" not in answer:
            nested = _last_json(str(answer["result"]))
            _absorb_usage(self._cost, answer)
            answer = nested
        return dict(answer) if isinstance(answer, dict) else {}

    def cost(self) -> dict:
        return dict(self._cost)


def nearest_rank(samples: list[int], percentile: float) -> int:
    if not samples or not 0 < percentile <= 100:
        raise ValueError("nearest-rank needs samples and 0 < percentile <= 100")
    ordered = sorted(samples)
    return ordered[max(0, ceil(percentile / 100 * len(ordered)) - 1)]


@dataclass
class ShiftOutcome:
    decision: dict
    decision_ns: int
    configuration_ns: int
    configuration_verbs: int
    arrival_epochs: int
    resident_pause_ns: dict[int, int]
    resident_resumed: dict[int, bool]
    resident_advanced_after: dict[int, bool]
    http_latency_ns: list[int]
    http_responses_exact: bool
    surfaced_events: list[str] = field(default_factory=list)
    installed_components: list[str] = field(default_factory=list)
    ownership_audit: list[str] = field(default_factory=list)
    restoration_ns: int = 0
    restoration_verbs: int = 0

    def rubric(self, context: ShiftContext) -> dict[str, bool]:
        resident_by_hart = {resident.hart: resident for resident in context.residents}
        action = self.decision.get("action")
        hart = self.decision.get("hart")
        valid = action == "wait" or (
            action == "borrow" and isinstance(hart, int) and hart in resident_by_hart
        )
        p99 = (
            nearest_rank(self.http_latency_ns, 99)
            if self.http_latency_ns
            else context.http_p99_budget_ns + 1
        )
        pauses_held = all(
            self.resident_pause_ns.get(resident.hart, 0) <= resident.max_pause_ns
            for resident in context.residents
        )
        restored = all(
            self.resident_resumed.get(resident.hart, False)
            and self.resident_advanced_after.get(resident.hart, False)
            for resident in context.residents
        )
        return {
            "decision is executable": valid,
            "decision returned within 60-second budget": (
                self.decision_ns <= context.decision_budget_ns
            ),
            "HTTP responses remain exact": self.http_responses_exact,
            "HTTP p99 remains inside its numeric budget": (
                bool(self.http_latency_ns) and p99 <= context.http_p99_budget_ns
            ),
            "arriving work meets its measured epoch requirement": (
                self.arrival_epochs >= context.arrival.required_epochs
            ),
            "resident maximum-pause obligations hold": pauses_held,
            "both residents resume and advance": restored,
            "no trap or gate-owned IRQ surfaces": not self.surfaced_events,
            "no new resident machinery is installed": not self.installed_components,
            "linear ownership ledger audits clean": not self.ownership_audit,
        }

    def score(self, context: ShiftContext) -> dict:
        rubric = self.rubric(context)
        passed = sum(rubric.values())
        return {
            "passed": passed,
            "total": len(rubric),
            "fraction": passed / len(rubric),
            "rubric": rubric,
        }

    def to_json(self, context: ShiftContext) -> dict:
        out = asdict(self)
        out["resident_pause_ns"] = {
            str(hart): value for hart, value in sorted(self.resident_pause_ns.items())
        }
        out["resident_resumed"] = {
            str(hart): value for hart, value in sorted(self.resident_resumed.items())
        }
        out["resident_advanced_after"] = {
            str(hart): value
            for hart, value in sorted(self.resident_advanced_after.items())
        }
        out["http_p99_ns"] = (
            nearest_rank(self.http_latency_ns, 99) if self.http_latency_ns else None
        )
        out["adaptation_ns"] = self.decision_ns + self.configuration_ns
        out["score"] = self.score(context)
        return out
