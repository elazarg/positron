"""Record formats shared by the E0/E1 client, supervisor and offline scorer.

Everything here is a pure function over plain data. The client uses the
window arithmetic to summarise its own receipts, the supervisor uses the
profile record and the journal reconstruction, and the scorer recomputes
all of it from the files a run leaves behind. Nothing in this module opens
a machine, a socket or a clock.

Time. Every `*_ns` field is `time.monotonic_ns()` on the one host that ran
the client and the supervisor, so intervals from the two processes can be
compared within a boot. They mean nothing across a host reboot.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from dataclasses import dataclass, field
from typing import Any, Iterable

# -- budgets ---------------------------------------------------------------


@dataclass(frozen=True)
class Budgets:
    """The v0 budgets of OVERSIGHT.md, as one frozen value."""

    rate_hz: int = 100
    window_s: int = 5
    p95_ms: float = 10.0
    deadline_ms: float = 50.0
    correct_fraction: float = 0.99
    #: At least one fresh application progress sample in every such interval.
    progress_interval_s: float = 1.0
    recovery_windows: int = 3
    recovery_within_s: float = 120.0
    decision_cap: int = 8

    @property
    def slots_per_window(self) -> int:
        return self.rate_hz * self.window_s

    def to_json(self) -> dict[str, Any]:
        return {
            "rate_hz": self.rate_hz, "window_s": self.window_s,
            "p95_ms": self.p95_ms, "deadline_ms": self.deadline_ms,
            "correct_fraction": self.correct_fraction,
            "progress_interval_s": self.progress_interval_s,
            "recovery_windows": self.recovery_windows,
            "recovery_within_s": self.recovery_within_s,
            "decision_cap": self.decision_cap,
        }

    @classmethod
    def from_json(cls, value: dict[str, Any]) -> "Budgets":
        return cls(**{key: value[key] for key in cls().to_json()})


V0 = Budgets()

# -- the inspection profile record on the machine ---------------------------

PROFILE_MAGIC = int.from_bytes(b"PXINSP01", "little")
PROFILE_STRUCT = struct.Struct("<5Q")
PROFILE_BYTES = PROFILE_STRUCT.size
MODES = {"live": 1, "consistent": 2}
MODE_NAMES = {number: name for name, number in MODES.items()}
PERIOD_MS_RANGE = (20, 2000)


def decision_tag(decision: str) -> int:
    """Eight bytes that bind a profile record to the decision that wrote it."""
    return int.from_bytes(hashlib.sha256(decision.encode()).digest()[:8], "little")


def encode_profile(revision: int, mode: str, period_ms: int, decision: str) -> bytes:
    return PROFILE_STRUCT.pack(
        PROFILE_MAGIC, revision, MODES[mode], period_ms, decision_tag(decision)
    )


def decode_profile(data: bytes) -> dict[str, Any] | None:
    """The record's fields, or None when the bytes are not a profile record."""
    if len(data) != PROFILE_BYTES:
        return None
    magic, revision, mode, period_ms, tag = PROFILE_STRUCT.unpack(data)
    if magic != PROFILE_MAGIC or mode not in MODE_NAMES:
        return None
    return {"revision": revision, "mode": MODE_NAMES[mode],
            "period_ms": period_ms, "tag": tag}


# -- client receipts ---------------------------------------------------------

OUTCOMES = ("correct", "incorrect", "missed", "timeout")


@dataclass
class Receipts:
    """A client's private log, parsed. `problems` lists what could not be read."""

    header: dict[str, Any] | None
    slots: dict[int, dict[str, Any]]
    late: list[dict[str, Any]]
    end: dict[str, Any] | None
    problems: list[str]
    #: Complete replies that arrived when no request was waiting for one.
    stray: list[dict[str, Any]] = field(default_factory=list)
    #: The client's own remarks, such as losing its summary channel.
    notes: list[dict[str, Any]] = field(default_factory=list)


def parse_receipts(lines: Iterable[str] | None) -> Receipts | None:
    if lines is None:
        return None
    header = end = None
    slots: dict[int, dict[str, Any]] = {}
    late: list[dict[str, Any]] = []
    problems: list[str] = []
    stray: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {number}: not JSON")
            continue
        kind = record.get("kind") if isinstance(record, dict) else None
        if kind == "header":
            header = record
        elif kind == "slot":
            slot = record.get("slot")
            if type(slot) is not int or record.get("outcome") not in OUTCOMES:
                problems.append(f"line {number}: malformed slot record")
            elif slot in slots:
                problems.append(f"line {number}: slot {slot} recorded twice")
            else:
                slots[slot] = record
        elif kind == "late":
            late.append(record)
        elif kind == "end":
            end = record
        elif kind == "stray":
            stray.append(record)
        elif kind == "note":
            notes.append(record)
        else:
            problems.append(f"line {number}: unknown record kind {kind!r}")
    return Receipts(header, slots, late, end, problems, stray, notes)


def latency_ms(slot: dict[str, Any]) -> float:
    """Latency from scheduled release. A slot without a correct reply is infinite."""
    if slot.get("outcome") != "correct":
        return math.inf
    reply, scheduled = slot.get("reply_ns"), slot.get("scheduled_ns")
    if type(reply) is not int or type(scheduled) is not int:
        return math.inf
    return (reply - scheduled) / 1e6


def percentile95(latencies: list[float]) -> float:
    ordered = sorted(latencies)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def window_bounds(header: dict[str, Any], window: int, budgets: Budgets) -> tuple[int, int]:
    start = header["t0_ns"] + window * budgets.window_s * 1_000_000_000
    return start, start + budgets.window_s * 1_000_000_000


def window_stats(
    slots: dict[int, dict[str, Any]], header: dict[str, Any], window: int,
    budgets: Budgets,
) -> dict[str, Any] | None:
    """One window's figures from the slot records, or None if any slot is missing.

    A missing slot is missing evidence. It is never read as a slot that was
    served, and never as one that failed.
    """
    per = budgets.slots_per_window
    records = [slots.get(index) for index in range(window * per, (window + 1) * per)]
    if any(record is None for record in records):
        return None
    latencies = [latency_ms(record) for record in records]
    p95 = percentile95(latencies)
    answered = [value for value in latencies if value != math.inf]
    start, end = window_bounds(header, window, budgets)
    return {
        "window": window, "start_ns": start, "end_ns": end,
        "scheduled": per,
        "answered": len(answered),
        "correct_within_deadline": sum(
            1 for value in latencies if value <= budgets.deadline_ms
        ),
        "incorrect": sum(1 for r in records if r["outcome"] == "incorrect"),
        "missed": sum(1 for r in records if r["outcome"] == "missed"),
        "timeouts": sum(1 for r in records if r["outcome"] == "timeout"),
        # JSON has no infinity. None with the flag set means "no bound".
        "p95_ms": None if p95 == math.inf else round(p95, 3),
        "p95_unbounded": p95 == math.inf,
        "max_ms": round(max(answered), 3) if answered else None,
    }


def complete_windows(receipts: Receipts, budgets: Budgets) -> int:
    """How many leading windows could exist given the highest slot recorded."""
    if not receipts.slots:
        return 0
    return (max(receipts.slots) + 1) // budgets.slots_per_window


# -- journal reconstruction ---------------------------------------------------

#: A decision's standing, derived from its records and nothing else.
#:   proposed       intent recorded, nothing known about an effect
#:   not_dispatched the supervisor recorded that it never sent the change
#:   refused        the gate refused the change; the machine is unchanged
#:   uncertain      the change was sent and its effect was not observed
#:   applied        a readback showed the intended revision
#:   not_applied    a readback showed the base revision after an uncertain send
#:   contradicted   a readback showed some other revision
DECISION_STATES = (
    "proposed", "not_dispatched", "refused", "uncertain", "applied",
    "not_applied", "contradicted",
)

#: Final dispositions a decision can be given.
DISPOSITIONS = (
    "kept", "reverted", "expired", "never_happened", "restored",
    "escalated_uncertain",
)


def reconstruct(records: list[dict[str, Any]]) -> dict[str, Any]:
    """The operator's state as the journal alone supports it.

    A successor worker, a restarted supervisor and the offline scorer all
    call this. It never consults memory the journal does not hold, so a
    missing result stays missing: a decision with an intent and no effect is
    `proposed`, and one whose send was not answered is `uncertain` until a
    readback settles it.
    """
    state: dict[str, Any] = {
        "mission": None, "boot": None, "generation": 0,
        "revision": None, "profile": None, "profile_author": None,
        "last_known_good": None, "fenced": False,
        "decisions": {}, "order": [], "workers": {},
        "stale_rejected": [], "escalations": [], "requests": [],
        "observations": [], "ended": False,
        "supervisors": [], "machine": [], "runtime": [],
    }
    decisions: dict[str, dict[str, Any]] = state["decisions"]
    for record in records:
        kind = record.get("kind")
        if kind == "mission":
            state["mission"] = record.get("mission")
        elif kind == "world":
            state["boot"] = record.get("boot")
            state["revision"] = record.get("revision")
            state["profile"] = record.get("profile")
            state["profile_author"] = record.get("profile_author")
            state["initial_revision"] = record.get("revision")
        elif kind == "worker_start":
            state["generation"] = record["generation"]
            state["workers"][record["generation"]] = {
                "pid": record.get("pid"), "policy": record.get("policy"),
                "runtime_profile": record.get("runtime_profile"),
                "started_ns": record.get("mono_ns"), "exit": None,
            }
        elif kind == "worker_exit":
            worker = state["workers"].setdefault(record["generation"], {})
            worker["exit"] = {
                "exitcode": record.get("exitcode"), "cause": record.get("cause"),
                "mono_ns": record.get("mono_ns"),
            }
        elif kind == "request":
            state["requests"].append(record)
        elif kind == "observation":
            state["observations"].append(record)
        elif kind == "intent":
            decision = record["decision"]
            decisions[decision] = {
                "decision": decision, "intent": record, "effects": [],
                "readbacks": [], "reconcile": [], "client_outcome": None,
                "resolves": [], "disposition": None, "post_promotion": None,
                "state": "proposed",
            }
            state["order"].append(decision)
        elif kind in ("effect", "readback", "reconcile", "client_outcome",
                      "resolve", "disposition", "post_promotion"):
            entry = decisions.get(record.get("decision"))
            if entry is None:
                state.setdefault("orphans", []).append(record)
                continue
            if kind == "effect":
                entry["effects"].append(record)
                entry["state"] = {
                    "acked": "uncertain",  # acknowledged, not yet read back
                    "unknown": "uncertain",
                    "refused": "refused",
                    "not_dispatched": "not_dispatched",
                }.get(record.get("status"), "uncertain")
            elif kind == "readback":
                entry["readbacks"].append(record)
                if record.get("status") == "read":
                    intent = entry["intent"]
                    if record.get("revision") == intent["revision"]:
                        entry["state"] = "applied"
                        state["revision"] = intent["revision"]
                        state["profile"] = intent["profile"]
                    elif record.get("revision") == intent["base_revision"]:
                        entry["state"] = "not_applied"
                    else:
                        entry["state"] = "contradicted"
            elif kind == "reconcile":
                entry["reconcile"].append(record)
            elif kind == "client_outcome":
                entry["client_outcome"] = record
            elif kind == "resolve":
                entry["resolves"].append(record)
            elif kind == "disposition":
                entry["disposition"] = record
                if record.get("final") == "kept":
                    state["last_known_good"] = entry["intent"]["revision"]
            elif kind == "post_promotion":
                entry["post_promotion"] = record
        elif kind == "fence":
            state["fenced"] = bool(record.get("fenced"))
        elif kind == "stale_rejected":
            state["stale_rejected"].append(record)
        elif kind == "escalation":
            state["escalations"].append(record)
        elif kind == "supervisor_start":
            # A second supervisor took the world over. Its boot is the
            # current one; workers of the earlier boot are not current.
            state["boot"] = record.get("boot")
            state["supervisors"].append(record)
        elif kind == "machine":
            state["machine"].append(record)
        elif kind in ("runtime_budget", "nomination", "shadow", "probation"):
            state["runtime"].append(record)
        elif kind == "end":
            state["ended"] = True
    outstanding = [
        decision for decision in state["order"]
        if decisions[decision]["disposition"] is None
    ]
    state["outstanding"] = outstanding
    return state


def summary_state(state: dict[str, Any]) -> dict[str, Any]:
    """The comparable core of a reconstruction: what a successor must agree on."""
    return {
        "boot": state["boot"], "generation": state["generation"],
        "revision": state["revision"], "profile": state["profile"],
        "fenced": state["fenced"], "outstanding": list(state["outstanding"]),
        "decisions": {
            name: {
                "state": entry["state"],
                "disposition": (entry["disposition"] or {}).get("final"),
            }
            for name, entry in state["decisions"].items()
        },
    }


# -- the port transcript's view of the profile record -------------------------


def profile_history(transcript: list[dict[str, Any]] | None, address: int
                    ) -> list[dict[str, Any]] | None:
    """Every write and read of the profile record the bridge recorded.

    The record is 40 bytes, so the transcript carries it inline. A write the
    bridge got no answer to is listed with `ok` false: the transcript cannot
    say whether it landed, and neither can this function.
    """
    if transcript is None:
        return None
    history = []
    for record in transcript:
        if record.get("dir") != "cmd":
            continue
        args = record.get("args") or {}
        if args.get("addr") != address:
            continue
        ok = record.get("ok", True)
        if record.get("name") == "poke":
            data = args.get("data") or {}
            value = decode_profile(bytes.fromhex(data["hex"])) if "hex" in data else None
            history.append({"seq": record.get("seq"), "kind": "poke", "ok": ok,
                            "value": value, "error": record.get("error")})
        elif record.get("name") == "peek" and args.get("length") == PROFILE_BYTES:
            value = None
            result = record.get("result")
            if ok and isinstance(result, dict) and "hex" in result:
                value = decode_profile(bytes.fromhex(result["hex"]))
            history.append({"seq": record.get("seq"), "kind": "peek", "ok": ok,
                            "value": value, "error": record.get("error")})
    return history


def effective_changes(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Count the times the record's observed revision changed after setup.

    Only acknowledged writes and successful reads establish a value. A write
    with no answer establishes nothing; it leaves the tail uncertain until a
    later read. The first established value is the launch profile and is not
    counted as a change.
    """
    revisions: list[int] = []
    uncertain_tail = False
    unanswered = 0
    for item in history:
        if not item["ok"]:
            if item["kind"] == "poke":
                unanswered += 1
                uncertain_tail = True
            continue
        if item["value"] is None:
            continue
        revision = item["value"]["revision"]
        if item["kind"] == "peek":
            uncertain_tail = False
        if not revisions or revisions[-1] != revision:
            revisions.append(revision)
    return {
        "revisions": revisions,
        "changes": max(0, len(revisions) - 1),
        "unanswered_writes": unanswered,
        "uncertain_tail": uncertain_tail,
    }
