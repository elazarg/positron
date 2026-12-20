#!/usr/bin/env python3
"""Check recorded gate behaviour against the Lean transition model.

The gate's Stage-II engine (`gate/src/transition.rs`) has an executable
reference model, `Positron.Transition.step` in `formal/`. This tool connects
the two. It *projects* a recorded transcript (JSONL, see
`harness/transcript/record.py`) into a transition trace and hands the trace to
the Lean executable `conform`, which replays it through `step` and reports the
first event where model and gate disagree.

    python3 -m tools.conformance run TRANSCRIPT [--publish ADDR[:BIAS]]
    python3 -m tools.conformance project TRANSCRIPT [-o TRACE]
    python3 -m tools.conformance check TRACE...
    python3 -m tools.conformance corpus [--write]

What is observed and what is inferred
-------------------------------------

A transcript records operator-port commands and their replies. Four things
the engine does never appear as commands:

* the deadline rollback of a provisional successor;
* an acknowledgement a successor makes for itself through `ecall`;
* a local become that succeeds, where a constructor hart activates through
  `ecall` and simply stops; and
* the moment a constructor grant's lifetime runs out.

A local call the gate *refuses* is on the wire: the caller freezes, and the
trap event carries the refusal's number in `tval` and the call's arguments in
its register snapshot. Those are projected as observed events.

The projection therefore tracks which phases are *consistent with the wire*.
Every reply narrows that set: `prepare` is accepted only in RUNNING or
PREPARED, a refused `poke` carries the phase as its NAK detail, and so on.
When a reply is impossible in the phase reached so far, the projection inserts
the hidden events that explain it and marks each one `src=inferred`. When more
than one explanation fits, it keeps all of them and lets later replies decide.
If the transcript ends with more than one explanation alive, or contains a
reply whose effect on the phase the wire does not determine, the result is
`undetermined` and no trace is produced.

An inferred deadline that conflicts with the recorded host interval makes
the projection undetermined. This includes an unexpectedly accepted mutation.
Even a compatible interval cannot establish the gate's clock. A missing
acknowledgement can still look like a local one. `formal/README.md` describes
which observations the gate supplies directly.

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from harness.become import WorldDescriptor  # noqa: E402
from harness.transcript.writer import scan  # noqa: E402

FORMAL = REPO / "formal"
TRACES = FORMAL / "traces"
MANIFEST = TRACES / "recordings.json"
CONFORM = FORMAL / ".lake" / "build" / "bin" / "conform"

FORMAT_HEADER = "positron-trace 1"

#: Exit statuses, shared with the Lean executable.
AGREE, DISAGREE, MALFORMED, UNDETERMINED = 0, 1, 2, 3

# Phase tags.  `X` is PROVISIONAL after its deadline has passed and before the
# rollback has run; the gate reports both `V` and `X` as phase code 2.
RUNNING, PREPARED, PROVISIONAL, EXPIRED, ACKNOWLEDGED = "R", "P", "V", "X", "A"
PHASE_CODE = {0: {RUNNING}, 1: {PREPARED}, 2: {PROVISIONAL, EXPIRED}, 3: {ACKNOWLEDGED}}
OPEN = {RUNNING, PREPARED}

#: NAK reasons `transition.rs` gives a transition verb (`verbs.rs::transition_nak`).
PROTOCOL_REASONS = {"bad_state", "stale", "bad_args", "hash_mismatch"}
#: Refusals caused by something the protocol model does not describe.
ENVIRONMENTAL_REASONS = {"busy", "access_fault"}

#: Verbs behind `verbs.rs::mutation_guard`: refused outside RUNNING/PREPARED.
GUARDED_VERBS = {"poke", "run", "park", "route", "tick"}


def guarded(record) -> bool:
    return record.name in GUARDED_VERBS or (
        record.name == "sysreg" and record.args.get("rw") == "w")


def confirms_provisional(record) -> bool:
    if record.ok:
        return (record.name == "sysreg" and record.args.get("rw") != "w"
                and record.args.get("csr") in ("phase", 0x7C4) and record.result == 2)
    return (guarded(record) and record.error == "bad_state"
            and (record.meta or {}).get("detail") == 2)

#: `platform::GATE_VER` from which `prepare` names the constructor and a hart
#: nobody named is refused the local become. Below it any S-mode hart that
#: presented the capability was let in.
GRANT_GATE_VER = 4
RAM_GATE_VER = 5  # reserved PLIC, RAM checks and live port ownership
RAM_WINDOW = (0x8000_0000, 0xC000_0000)
PHASE_NAMES = ("running", "prepared", "provisional", "acknowledged")
LOCAL_BECOME_MAGIC = 0x5058_4245_434F_4D45  # a7 of the PXBECOME ecall
LOCAL_ACK_MAGIC = 0x5058_4143_4B4E_4F57  # a7 of the PXACKNOW ecall
#: `verbs.rs::refusal`: the number a refused local caller freezes with, in `tval`.
NAK_REASON = {4: "bad_args", 11: "busy", 12: "access_fault", 13: "bad_state",
              14: "hash_mismatch", 15: "stale", 16: "unauthorized"}
#: The PMP world a grant binds (`transition.rs::world_of`).
PMP_CSRS = ("pmpcell", "pmpio", "pmpshared")
PMP_NUMBERS = {0x7C0: "pmpcell", 0x7C1: "pmpio", 0x7C2: "pmpshared"}
DESCRIPTOR_LEN = 112
CELL_MIN_SHIFT, CELL_MAX_SHIFT = 12, 24  # pmp.rs, transition.rs
DEADLINE_MIN_US, DEADLINE_MAX_US = 1_000, 10_000_000  # transition.rs
ECALL_FROM_U, ECALL_FROM_S = 8, 9

FACTS = ("gate_untouched", "entries_legal", "ownership_exclusive", "pages_match",
         "lower_privilege", "routes_absent", "deadline_bounded")

#: Give up rather than enumerate an unbounded number of explanations.
MAX_HYPOTHESES = 32


# --------------------------------------------------------------------------
# Structural facts, computed from the descriptor and not from the gate's reply
# --------------------------------------------------------------------------


def cell_span(setting: int) -> tuple[int, int] | None:
    """`pmp::cell_range` without its gate-overlap test: `base | log2(size)`."""
    if not 0 < setting < 1 << 64:
        return None
    shift = setting & 0x3F
    if shift < CELL_MIN_SHIFT:
        return None
    start = setting & ~0x3F
    if start & ((1 << shift) - 1):
        return None
    end = start + (1 << shift)
    if end >= 1 << 64:
        return None
    return start, end


def _overlap(left: tuple[int, int], right: tuple[int, int]) -> bool:
    return left[0] < right[1] and right[0] < left[1]


def current_gate(hello: dict | None) -> bool:
    version = (hello or {}).get("gate_ver")
    return isinstance(version, int) and version >= RAM_GATE_VER


def candidate_facts(descriptor: dict, hello: dict | None, direct_routes: bool,
                    *, local: bool) -> tuple[dict[str, bool], list[str]]:
    """The seven facts of `Candidate.valid`, and which ones are only attested.

    A fact is *computed* when the descriptor and earlier records settle it. It
    is *attested* when only the gate's own answer speaks for it; such a fact is
    reported as holding unless the refusal reason says otherwise. `pages_match`
    is always attested: the transcript does not carry the cell's bytes as the
    gate hashed them. Legacy port ownership is marked assumed by the caller.
    """
    attested = ["pages_match"]
    cells = [descriptor["cell"]]
    cells += [descriptor[name] for name in ("io_cell", "shared_cell") if descriptor.get(name)]
    spans = [cell_span(setting) for setting in cells]
    shifts_ok = all(setting & 0x3F <= CELL_MAX_SHIFT for setting in cells)
    formed = all(span is not None for span in spans) and shifts_ok

    if hello is None:
        gate_untouched = True
        attested.append("gate_untouched")
        harts = None
    else:
        gate = (hello["gate_start"], hello["gate_start"] + hello["gate_len"])
        gate_untouched = not any(span is not None and _overlap(span, gate) for span in spans)
        harts = hello.get("nharts")

    entries_legal = formed
    if formed:
        start, end = spans[0]
        capsule_addr, capsule_len = descriptor["capsule_addr"], descriptor["capsule_len"]
        entries_legal = (
            descriptor["pc"] % 4 == 0
            and descriptor["sp"] % 16 == 0
            and start <= descriptor["pc"] < end
            and start < descriptor["sp"] <= end
            and capsule_len > 0
            and start <= capsule_addr
            and capsule_addr + capsule_len <= end
            and (harts is None or hello.get("boot_hart", 0) <= descriptor["hart"]
                 < hello.get("boot_hart", 0) + harts)
        )
        if current_gate(hello):
            # Include the S claim word in the reserved span. A transition
            # cannot name even this ordinary reflex aperture.
            reserved = (((0, 0x2000_8000),) if hello.get("boot_hart") == 1 else
                        ((0, 0x10_1000), (0x0200_0000, 0x0201_0000),
                         (0x0C00_0000, 0x1000_1000)))
            ram = [spans[0]]
            if descriptor.get("shared_cell"):
                ram.append(spans[-1])
            entries_legal &= (
                all(RAM_WINDOW[0] <= lo and hi <= RAM_WINDOW[1] for lo, hi in ram)
                and not any(_overlap(span, blocked) for span in spans for blocked in reserved)
            )

    exclusive = True
    known = [span for span in spans if span is not None]
    for index, span in enumerate(known):
        if any(_overlap(span, other) for other in known[:index]):
            exclusive = False
    if exclusive and (local or current_gate(hello)):
        # A descriptor can show an internal overlap. Live ownership additionally
        # requires the gate's check on the other harts.
        attested.append("ownership_exclusive")

    facts = {
        "gate_untouched": gate_untouched,
        "entries_legal": entries_legal,
        "ownership_exclusive": exclusive,
        "pages_match": True,
        "lower_privilege": descriptor.get("priv", 1) in (0, 1),
        "routes_absent": not direct_routes,
        "deadline_bounded": DEADLINE_MIN_US <= descriptor["deadline_us"] <= DEADLINE_MAX_US,
    }
    return facts, attested


# --------------------------------------------------------------------------
# Trace events
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    """One trace line. `fields` keeps the order it is written in."""

    kind: str
    fields: tuple[tuple[str, Any], ...]
    comment: str = ""
    #: For an inferred `deadline`: (host microseconds since activate, deadline_us).
    timing: tuple[int, int] | None = None
    #: For an inferred `grant_expire`: (host microseconds since prepare, lifetime_us).
    lifetime: tuple[int, int] | None = None

    @property
    def inferred(self) -> bool:
        return dict(self.fields).get("src") == "inferred"

    def render(self) -> str:
        parts = [self.kind]
        for key, value in self.fields:
            if isinstance(value, bool):
                value = int(value)
            parts.append(f"{key}={value}")
        line = " ".join(parts)
        return f"{line}  # {self.comment}" if self.comment else line


def event(kind: str, comment: str = "", **fields: Any) -> Event:
    return Event(kind, tuple((k, v) for k, v in fields.items() if v is not None), comment)


@dataclass(frozen=True)
class Candidate:
    generation: int
    hart: int
    io_cell: int
    deadline_us: int
    t_wall: float


@dataclass(frozen=True)
class Prepared:
    """The identity `prepare` issued and the gate's grant for it.

    The gate keeps the grant until finalize, rollback or the next prepare, so
    this value stays on a hypothesis through PROVISIONAL and ACKNOWLEDGED.
    """

    generation: int
    capability: int
    grant: int | None
    seq: int = 0
    t_wall: float = 0.0
    #: None when the recording predates the constructor argument.
    lifetime_us: int | None = None
    expired: bool = False
    #: `[pmpcell, pmpio, pmpshared]` of the constructor when it was named;
    #: None where the transcript does not say.
    world: tuple = (None, None, None)


@dataclass(frozen=True)
class Hypothesis:
    """One explanation of the wire so far: a phase and the events behind it."""

    tag: str | None = None
    prepared: Prepared | None = None
    candidate: Candidate | None = None
    #: Generations of candidates this explanation has rolled back.
    discarded: frozenset = frozenset()
    #: Persistent list `(earlier, event)` so branches share their prefix.
    tail: tuple | None = None

    def add(self, *events: Event) -> "Hypothesis":
        tail = self.tail
        for item in events:
            tail = (tail, item)
        return replace(self, tail=tail)

    def events(self) -> list[Event]:
        out, tail = [], self.tail
        while tail is not None:
            tail, item = tail
            out.append(item)
        out.reverse()
        return out


@dataclass
class Projection:
    """What a transcript projects to, and how much of it was guessed."""

    source: str
    status: str  # "determined" | "undetermined" | "no-transitions"
    reasons: list[str] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    #: Which local-become contract the projection applied, and on what ground.
    rules: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    used: dict[str, int] = field(default_factory=dict)
    inferred: dict[str, int] = field(default_factory=dict)
    #: (host microseconds between activate and the evidence, deadline_us)
    rollback_timing: list[tuple[int, int]] = field(default_factory=list)
    #: (host microseconds between prepare and the refusal, lifetime_us)
    expiry_timing: list[tuple[int, int]] = field(default_factory=list)
    #: Refused local calls that tell the phase but could not be made model events.
    unprojected: int = 0
    stale_publications: int = 0
    #: How often one reply had more than one hidden explanation.
    branches: int = 0
    sha256: str = ""

    @property
    def trace(self) -> str | None:
        if self.status != "determined":
            return None
        lines = [
            f"# Projected by tools/conformance.py from {self.source}",
            f"# transcript sha256: {self.sha256}",
            "# src=observed: a port command and its reply, or a value read over the port.",
            "# src=inferred: not on the wire; the only hidden event that explains a later reply.",
        ]
        lines += [f"# Grant rule: {text}" for text in self.rules]
        if self.assumptions:
            lines.append("# Assumptions, none of them taken from the transcript itself:")
            lines += [f"#   - {text}" for text in self.assumptions]
        lines.append(FORMAT_HEADER)
        lines += [item.render() for item in self.events]
        return "\n".join(lines) + "\n"

    def report(self) -> str:
        lines = [f"{self.status.upper()} {self.source}"]
        for reason in self.reasons:
            lines.append(f"  because: {reason}")
        for text in self.rules:
            lines.append(f"  grant rule: {text}")
        if self.used:
            used = " ".join(f"{name}={count}" for name, count in sorted(self.used.items()))
            lines.append(f"  transcript records used: {used}")
        observed = sum(1 for item in self.events if not item.inferred)
        lines.append(f"  trace events: observed={observed} "
                     f"inferred={len(self.events) - observed}")
        if self.inferred:
            inferred = " ".join(f"{name}={count}" for name, count in sorted(self.inferred.items()))
            lines.append(f"  inferred events: {inferred}")
        if self.rollback_timing:
            late = sum(1 for elapsed, deadline in self.rollback_timing if elapsed >= deadline)
            margin = min(elapsed - deadline for elapsed, deadline in self.rollback_timing)
            lines.append(
                f"  inferred deadlines: {len(self.rollback_timing)} with {late} supported "
                f"by the host interval (smallest margin {margin} us). "
                "The host interval excludes the activate round trip.")
        if self.expiry_timing:
            late = sum(1 for elapsed, lifetime in self.expiry_timing if elapsed >= lifetime)
            lines.append(
                f"  inferred grant expiries: {len(self.expiry_timing)}; host clock shows the "
                f"lifetime already past for {late} (t_wall is advisory)")
        if self.unprojected:
            lines.append(f"  refused local calls not made into events (arguments not in the "
                         f"transcript; the phase is unchanged): {self.unprojected}")
        if self.branches:
            settled = ("later replies ruled out all but one" if self.status == "determined"
                       else "later replies did not settle them")
            lines.append(f"  replies with more than one hidden explanation: {self.branches} "
                         f"({settled})")
        if self.stale_publications:
            lines.append(f"  published generations not compared (stale after rollback): "
                         f"{self.stale_publications}")
        for text in self.assumptions:
            lines.append(f"  assumed: {text}")
        return "\n".join(lines)


# --------------------------------------------------------------------------
# Projection
# --------------------------------------------------------------------------


def _payload(value: Any, blobs: str) -> bytes | None:
    """Bytes of a recorded payload, or None when its blob is not on disk."""
    if not isinstance(value, dict):
        return None
    if "hex" in value:
        return bytes.fromhex(value["hex"])
    name = value.get("blob")
    if name:
        path = os.path.join(blobs, name.replace("sha256:", "") + ".bin")
        if os.path.exists(path):
            with open(path, "rb") as handle:
                return handle.read()
    return None


class Projector:
    """Turns transcript records into trace events, one record at a time."""

    def __init__(self, source: str, blobs: str, *, publish: tuple[int, int] | None = None,
                 publish_source: str = "", constructor_hart: int | None = None,
                 constructor_source: str = "") -> None:
        self.source = source
        self.blobs = blobs
        self.publish = publish
        self.current_generation = 0
        self.constructor_hart = constructor_hart
        self.hyps = [Hypothesis()]
        self.reasons: list[str] = []
        self.assumptions: list[str] = []
        self.used: dict[str, int] = {}
        self.timing: dict[int, tuple[int, int]] = {}
        self.hello: dict | None = None
        self.direct: set[int] = set()
        self.last_published: int | None = None
        self.stale_publications = 0
        self.branches = 0
        self.transitions = 0
        self.stopped = False
        self.resumed_at: int | None = None
        self.launches: dict[int, dict] = {}  # hart -> its latest PXBECOME `run`
        self.descriptors: dict[int, dict] = {}  # address -> descriptor poked there
        #: The gate that made the recording enforces constructor grants. Set
        #: at each boot from `hello`'s `gate_ver`.
        self.enforced = False
        self.rules: list[str] = []
        self.rule_grounds: set = set()
        #: First record that only a gate with grants produces: a `prepare`
        #: naming a constructor, or a frozen caller with a refusal number.
        self.grant_evidence: str | None = None
        #: prepare seq -> the hart the operator then launched with the
        #: PXBECOME arguments. Used only under the rule from before grants.
        self.grants: dict[int, int] = {}
        # Guarded mutations followed by a direct provisional observation
        # before any new identity was issued or the machine was reset.
        self.provisional_after: set[int] = set()
        #: What the transcript says each hart's PMP world is.
        self.pmp: dict[tuple[int, str], int] = {}
        self.pmp_zero = False  # unlisted entries are zero (true after boot)
        self.pmp_written: dict[tuple[int, str], int] = {}  # -> seq of last write
        self.unprojected = 0
        if publish is not None:
            self.assumptions.append(
                f"the world that is running writes its generation plus {publish[1]} to "
                f"0x{publish[0]:x} ({publish_source or 'given on the command line'})")
        if constructor_hart is not None:
            self.assumptions.append(
                f"each prepare names hart {constructor_hart} as the constructor "
                f"({constructor_source or 'given on the command line'})")

    # -- bookkeeping -------------------------------------------------------

    def _count(self, name: str) -> None:
        self.used[name] = self.used.get(name, 0) + 1

    def _undetermined(self, reason: str) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)

    def _all(self, *events: Event) -> None:
        self.hyps = [h.add(*events) for h in self.hyps]

    def _map(self, change) -> None:
        self.hyps = [change(h) for h in self.hyps]

    # -- hidden events -----------------------------------------------------

    def _hidden_steps(self, h: Hypothesis, record, via: str) -> list[Hypothesis]:
        """Everything the gate can do to the phase from `h` without a port command."""
        steps: list[Hypothesis] = []
        seq = record.seq
        if h.tag in (PROVISIONAL, EXPIRED) and seq in self.provisional_after:
            # A rollback would consume this identity. The ensuing phase
            # observation rules it out independently of the host clock.
            return []
        if h.tag == PROVISIONAL and h.candidate is not None:
            candidate = h.candidate
            elapsed = int(round((record.t_wall - candidate.t_wall) * 1_000_000))
            steps.append(replace(h, tag=EXPIRED).add(replace(event(
                "deadline", f"host elapsed {elapsed} us, deadline {candidate.deadline_us} us",
                src="inferred", via=via, seq=seq), timing=(elapsed, candidate.deadline_us))))
            steps.append(replace(h, tag=ACKNOWLEDGED).add(event(
                "ack", "local PXACKNOW by the successor's own hart",
                caller=f"hart:{candidate.hart}", generation=candidate.generation,
                gate="ok", src="inferred", via=via, seq=seq)))
        elif h.tag == EXPIRED and h.candidate is not None:
            steps.append(replace(
                h, tag=RUNNING, prepared=None, candidate=None,
                discarded=h.discarded | {h.candidate.generation},
            ).add(event("timeout", src="inferred", via=via, seq=seq)))
        elif (h.tag == PREPARED and h.prepared is not None and h.prepared.grant is not None
              and not h.prepared.expired):
            local = self._local_activation(h, record, via)
            if local is not None:
                steps.append(local)
        return steps

    def _grant_steps(self, h: Hypothesis, record, via: str) -> list[Hypothesis]:
        """The one hidden change to a grant: its lifetime runs out.

        Kept apart from `_hidden_steps`: nothing but a refused local become
        depends on it, so no other reply is ever explained by it.
        """
        prepared = h.prepared
        if (prepared is None or prepared.grant is None or prepared.expired
                or prepared.lifetime_us is None):
            return []
        elapsed = int(round((record.t_wall - prepared.t_wall) * 1_000_000))
        return [replace(h, prepared=replace(prepared, expired=True)).add(replace(event(
            "grant_expire",
            f"host elapsed {elapsed} us since prepare, lifetime {prepared.lifetime_us} us",
            src="inferred", via=via, seq=record.seq),
            lifetime=(elapsed, prepared.lifetime_us)))]

    def _local_activation(self, h: Hypothesis, record, via: str) -> Hypothesis | None:
        """A local become by the granted hart, if its descriptor is on the wire."""
        prepared = h.prepared
        launch = self.launches.get(prepared.grant)
        if launch is None or launch["capability"] != prepared.capability:
            return None
        if self._world(h) == "changed":
            return None
        descriptor = self.descriptors.get(launch["descriptor_addr"])
        if descriptor is None:
            self._undetermined(
                f"seq {record.seq}: a local become by hart {prepared.grant} would explain "
                "this reply, but the descriptor it presented is not in the transcript")
            return None
        facts, attested = candidate_facts(descriptor, self.hello, bool(self.direct), local=True)
        candidate = Candidate(descriptor["generation"], descriptor["hart"],
                              descriptor.get("io_cell", 0), descriptor["deadline_us"],
                              launch["t_wall"])
        return replace(h, tag=PROVISIONAL, candidate=candidate).add(event(
            "activate",
            f"local PXBECOME launched by the run at seq {launch['seq']}",
            caller=f"hart:{launch['hart']}", capability=launch["capability"],
            generation=descriptor["generation"], hart=descriptor["hart"],
            io=bool(descriptor.get("io_cell", 0)), **facts, attested=",".join(attested),
            gate="ok", src="inferred", via=via, seq=record.seq))

    def _explain(self, h: Hypothesis, fits, record, via: str, steps,
                 depth: int = 3) -> list[Hypothesis]:
        if fits(h):
            return [h]
        if depth == 0:
            return []
        found: list[Hypothesis] = []
        for step in steps(h, record, via):
            found += self._explain(step, fits, record, via, steps, depth - 1)
        return found

    def _require(self, allowed, record, via: str, *, grant: bool = False) -> None:
        """Keep only explanations that fit this record, adding hidden events.

        `allowed` is a set of phase tags, or a test on a hypothesis. If nothing
        fits, the explanations are left as they were. The event that follows
        then contradicts the model, and the Lean checker reports it.
        """
        if callable(allowed):
            fits = allowed
        else:
            tags = set(allowed)

            def fits(h: Hypothesis) -> bool:
                return h.tag in tags
        steps = self._grant_steps if grant else self._hidden_steps
        explained: list[Hypothesis] = []
        for h in self.hyps:
            explained += self._explain(h, fits, record, via, steps)
        if not explained:
            return
        if len(explained) > MAX_HYPOTHESES:
            self._undetermined(f"seq {record.seq}: more than {MAX_HYPOTHESES} explanations")
            explained = explained[:MAX_HYPOTHESES]
        if len(explained) > len(self.hyps):
            self.branches += 1
        if not grant and any(new is not old for new, old in zip(explained, self.hyps)):
            # A hidden activation, acknowledgement or rollback rewrote PMP worlds.
            self._forget_worlds()
        self.hyps = explained

    # -- PMP worlds, as far as the transcript shows them ---------------------

    def _pmp(self, hart: int, csr: str) -> int | None:
        return self.pmp.get((hart, csr), 0 if self.pmp_zero else None)

    def _forget_worlds(self) -> None:
        self.pmp.clear()
        self.pmp_zero = False

    def _world(self, h: Hypothesis) -> str:
        """Whether the constructor still holds the world its grant bound.

        `intact`, `changed`, or `unknown` when the operator wrote one of the
        three registers after the `prepare` and the transcript does not hold
        both the old and the new value.
        """
        prepared = h.prepared
        if prepared is None or prepared.grant is None or prepared.lifetime_us is None:
            return "intact"
        if h.candidate is not None and h.candidate.hart == prepared.grant:
            return "unknown"  # activation installed the successor's world on that hart
        status = "intact"
        for csr, before in zip(PMP_CSRS, prepared.world):
            if self.pmp_written.get((prepared.grant, csr), -1) <= prepared.seq:
                continue
            now = self._pmp(prepared.grant, csr)
            if before is None or now is None:
                status = "unknown"
            elif now != before:
                return "changed"
        return status

    # -- records -----------------------------------------------------------

    def prescan(self, records: list) -> None:
        """Collect grant evidence and observations that exclude a rollback.

        Which contract applies is decided at each boot from `hello`'s
        `gate_ver` (see `_contract`). This pass finds, for the rule from before
        grants, the hart the operator launched with the PXBECOME arguments
        after each `prepare`; and, for the fallback and for a cross-check, the
        first record that only a gate with grants produces.
        """
        prepares: dict[int, int] = {}
        mutations = []
        greeted = False
        for record in records:
            if record.dir == "evt" and record.name == "trap":
                if (record.args.get("cause") in (ECALL_FROM_U, ECALL_FROM_S)
                        and record.args.get("tval") in NAK_REASON
                        and self.grant_evidence is None):
                    self.grant_evidence = (
                        f"the caller frozen at seq {record.seq} reports a refusal number")
            if record.dir != "cmd":
                continue
            if record.ok and record.name in ("reset", "prepare"):
                mutations.clear()
            elif record.ok and guarded(record):
                mutations.append(record.seq)
            elif confirms_provisional(record):
                self.provisional_after.update(mutations)
                mutations.clear()
            if (record.name == "prepare" and record.args.get("constructor") is not None
                    and self.grant_evidence is None):
                self.grant_evidence = f"the prepare at seq {record.seq} names a constructor"
            if not record.ok:
                continue
            if record.name in ("hello", "reset") and isinstance(record.result, dict):
                greeted = True
            elif record.name == "prepare" and isinstance(record.result, dict):
                prepares[record.result.get("capability")] = record.seq
            elif record.name == "run":
                regs = record.args.get("regs") or {}
                if regs.get("a7") == LOCAL_BECOME_MAGIC and regs.get("a0") in prepares:
                    self.grants[prepares[regs["a0"]]] = record.args.get("hart")
        if not greeted:
            self._contract(None, "the recording has no hello, so nothing reports")

    def _contract(self, version, where: str) -> None:
        """Decide whether the gate enforces constructor grants.

        `version` is the `gate_ver` of the boot `where` names, or None when
        the recording does not state one.
        """
        if isinstance(version, int) and version >= GRANT_GATE_VER:
            self.enforced = True
            rule = (f"enforced: {where} reports gate version {version}, and from version "
                    f"{GRANT_GATE_VER} a prepare with no constructor gives no hart the "
                    "local become")
        elif isinstance(version, int):
            self.enforced = False
            rule = (f"not enforced: {where} reports gate version {version}, from before "
                    f"version {GRANT_GATE_VER}; a hart the operator launched with the "
                    "PXBECOME arguments is taken as the constructor")
            if self.grant_evidence is not None:
                self._undetermined(
                    f"{where} reports gate version {version}, which did not check grants, "
                    f"yet {self.grant_evidence}; which contract the gate enforced is not "
                    "determined (an unreleased build between the two would do this)")
        else:
            # Fallback: nothing states the version, so the recording's own
            # contents decide.
            self.enforced = self.grant_evidence is not None
            ground = self.grant_evidence or (
                "no prepare names a constructor and no frozen caller reports a "
                "refusal number")
            rule = (f"{'enforced' if self.enforced else 'not enforced'}: {where} a gate "
                    f"version, so the recording's contents decide; {ground}")
        # A later boot that says the same thing adds nothing to the report.
        if (self.enforced, version) not in self.rule_grounds:
            self.rule_grounds.add((self.enforced, version))
            self.rules.append(rule)

    def feed(self, record) -> None:
        if self.stopped:
            return
        if record.dir == "note":
            if record.name == "session" and record.args.get("resumed"):
                self.resumed_at = record.seq
            return
        if record.dir == "evt":
            if record.name == "trap":
                self._trap(record)
            return
        name = record.name
        if name in ("hello", "reset"):
            self._boot(record)
        elif name == "prepare":
            self._transition(record, self._prepare)
        elif name == "activate":
            self._transition(record, self._activate)
        elif name == "ack":
            self._transition(record, self._ack)
        elif name == "finalize":
            self._transition(record, self._finalize)
        elif guarded(record):
            self._mutation(record)
        elif name == "peek" and record.ok:
            self._peek(record)
        elif name == "sysreg" and record.ok:
            self._sysreg_read(record)

    def _boot(self, record) -> None:
        if not record.ok or not isinstance(record.result, dict):
            return
        fresh = record.name == "reset" or self.hyps[0].tag is None
        self.hello = record.result
        if fresh or "gate_ver" in record.result:
            version = record.result.get("gate_ver")
            where = f"the {record.name} at seq {record.seq}"
            self._contract(version, where if isinstance(version, int) else where + " does not report")
        if not fresh:
            return
        if len(self.hyps) > 1:
            self._undetermined(
                f"seq {record.seq}: the machine was reset while more than one "
                "hidden-event sequence still fitted the wire")
        self.direct.clear()
        self.current_generation = 0
        self.last_published = None
        self.launches.clear()
        self.descriptors.clear()
        self.pmp.clear()
        self.pmp_zero = True
        self.pmp_written.clear()
        self._count(record.name)
        if record.name == "reset":
            boot = event("boot", "the rig restarted the machine", src="observed", seq=record.seq)
        else:
            boot = event("boot", "first hello of the recording", src="inferred", seq=record.seq)
            text = ("the gate is in its boot state (State::new) at the first hello; "
                    "the transcript does not say how long the gate had been up")
            if text not in self.assumptions:
                self.assumptions.insert(0, text)
        self.hyps = [Hypothesis(tag=RUNNING).add(*h.events(), boot) for h in self.hyps[:1]]

    def _transition(self, record, handler) -> None:
        self.transitions += 1
        if self.hyps[0].tag is None:
            self._undetermined(
                f"seq {record.seq}: `{record.name}` precedes any hello, so the gate's "
                "state when the recording begins is unknown")
            self.stopped = True
            return
        if self.resumed_at is not None:
            self._undetermined(
                f"the transcript was resumed at seq {self.resumed_at}; whether the gate "
                "restarted in between is not recorded")
        error = None if record.ok else (record.error or "unknown")
        if error is not None and error not in PROTOCOL_REASONS | ENVIRONMENTAL_REASONS:
            self._undetermined(
                f"seq {record.seq}: `{record.name}` failed with `{error}`, which is not a "
                "gate refusal; whether the gate executed it is unknown")
            self.stopped = True
            return
        if error == "busy" and record.name == "activate":
            # `prepare`, `ack` and `finalize` answer BUSY before changing
            # anything. `activate` can also answer it after the capture has
            # been undone, or with the undo incomplete.
            self._undetermined(
                f"seq {record.seq}: `activate` was refused with `busy`; that refusal "
                "does not say whether the transition state changed")
        self._count(f"{record.name}:{'ok' if error is None else error}")
        handler(record, error)

    @staticmethod
    def _refusal(record, error: str) -> dict:
        detail = (record.meta or {}).get("detail")
        return {"gate": "refused", "reason": error,
                "detail": detail if error in ("bad_state", "stale") else None}

    def _phase_of(self, record) -> set[str] | None:
        return PHASE_CODE.get((record.meta or {}).get("detail"))

    def _admissible(self, constructor: int, lifetime: int | None) -> bool | None:
        """`transition::prepare`'s checks on a nomination; None when not on the wire."""
        harts = (self.hello or {}).get("nharts")
        if harts is not None and not 0 <= constructor < harts:
            return False
        if lifetime is not None and lifetime < DEADLINE_MIN_US:
            return False
        cell = self._pmp(constructor, "pmpcell")
        if cell is None:
            return None
        # A nonzero value is one the gate accepted in a `sysreg` write.
        return cell != 0

    def _prepare(self, record, error) -> None:
        constructor, assumed = record.args.get("constructor"), None
        lifetime = record.args.get("lifetime_us")
        if constructor is None and not self.enforced and record.seq in self.grants:
            constructor, assumed = self.grants[record.seq], "constructor"
            self.assumptions.append(
                f"the prepare at seq {record.seq} predates the constructor argument; it is "
                f"projected as naming hart {constructor}, the hart the operator then "
                "launched with the PXBECOME arguments")
        elif constructor is None and self.constructor_hart is not None:
            constructor, assumed = self.constructor_hart, "constructor"
        fields = {"constructor": "none" if constructor is None else constructor}
        named = constructor is not None and assumed is None
        admissible = self._admissible(constructor, lifetime) if named else True
        if error is None:
            self._require(OPEN, record, "prepare-accepted")
            identity = record.result
            self._all(event("prepare", **fields,
                            admissible=False if admissible is False else None, gate="ok",
                            issued_generation=identity["generation"],
                            issued_capability=identity["capability"],
                            src="observed", seq=record.seq, assumed=assumed))
            world = (tuple(self._pmp(constructor, csr) for csr in PMP_CSRS)
                     if named else (None, None, None))
            prepared = Prepared(identity["generation"], identity["capability"], constructor,
                                seq=record.seq, t_wall=record.t_wall,
                                lifetime_us=lifetime if named else None, world=world)
            self._map(lambda h: replace(h, tag=PREPARED, prepared=prepared, candidate=None))
            return
        attested = None
        if error == "bad_state" and self._phase_of(record):
            self._require(self._phase_of(record), record, "prepare-refused")
            admissible = True  # the phase is checked first; the nomination was not reached
        elif error == "bad_args":
            # After the phase check: the hart is absent or unconfined, or the
            # lifetime is under a millisecond. Nothing is allocated.
            self._require(OPEN, record, "prepare-refused")
            if admissible is None:
                admissible, attested = False, "admissible"
        self._all(event("prepare", **fields, admissible=False if admissible is False else None,
                        attested=attested, **self._refusal(record, error),
                        src="observed", seq=record.seq, assumed=assumed))

    def _activate(self, record, error) -> None:
        descriptor = record.args["descriptor"]
        facts, attested = candidate_facts(descriptor, self.hello, bool(self.direct), local=False)
        fields = dict(caller="port", capability=record.args["capability"],
                      generation=descriptor["generation"], hart=descriptor["hart"],
                      io=bool(descriptor.get("io_cell", 0)))
        if facts["ownership_exclusive"] and not current_gate(self.hello):
            fields["assumed"] = "ownership_exclusive"
            text = ("the operator established exclusive ownership for legacy port "
                    "activations. The descriptor alone cannot establish live ownership")
            if text not in self.assumptions:
                self.assumptions.append(text)
        if error is None:
            self._require({PREPARED}, record, "activate-accepted")
            self._all(event("activate", **fields, **facts, attested=",".join(attested),
                            gate="ok", src="observed", seq=record.seq))
            candidate = Candidate(descriptor["generation"], descriptor["hart"],
                                  descriptor.get("io_cell", 0), descriptor["deadline_us"],
                                  record.t_wall)
            self._map(lambda h: replace(h, tag=PROVISIONAL, candidate=candidate))
            self._forget_worlds()
            return
        abandon = False
        if error == "bad_state" and self._phase_of(record):
            self._require(self._phase_of(record), record, "activate-refused")
        elif error == "stale":
            self._require({PREPARED}, record, "activate-refused")
        elif error in ("hash_mismatch", "access_fault"):
            # The cell is hashed after the predecessor is captured. When the
            # bytes do not match, or cannot be read, `restore_predecessor`
            # drops the prepared identity before the NAK is sent.
            self._require({PREPARED}, record, "activate-refused")
            facts["pages_match"] = False
            abandon = True
        elif error == "bad_args":
            self._require({PREPARED}, record, "activate-refused")
            computed = [name for name in FACTS if name not in attested]
            if all(facts[name] for name in computed):
                self._undetermined(
                    f"seq {record.seq}: `activate` was refused with bad_args, yet every "
                    "structural fact the transcript settles holds; the cause, and whether "
                    "the prepared identity survived, are not on the wire")
                facts["entries_legal"] = False
                attested.append("entries_legal")
        if error not in ("hash_mismatch", "access_fault"):
            # A phase, identity or format check can fail before the live
            # ownership check and hash. The model still needs input values.
            assumed = [fields["assumed"]] if "assumed" in fields else []
            fields["assumed"] = ",".join(assumed + attested) or None
            attested = []
        self._all(event("activate", **fields, **facts, attested=",".join(attested) or None,
                        **self._refusal(record, error), src="observed", seq=record.seq))
        if abandon:
            self._all(event("abandon", f"{error} is reported after the capture is undone",
                            src="inferred", via=error.replace("_", "-"), seq=record.seq))
            self._map(lambda h: replace(h, tag=RUNNING, prepared=None, candidate=None))

    def _ack(self, record, error) -> None:
        fields = dict(caller="port", generation=record.args["generation"])
        if error is None:
            self._require({PROVISIONAL}, record, "ack-accepted")
            self._all(event("ack", **fields, gate="ok", src="observed", seq=record.seq))
            self._map(lambda h: replace(h, tag=ACKNOWLEDGED))
            return
        if error == "bad_state":
            detail = (record.meta or {}).get("detail")
            # Phase code 2 from `ack` means only one thing: the deadline passed.
            allowed = {EXPIRED} if detail == 2 else PHASE_CODE.get(detail)
            if allowed:
                self._require(allowed, record, "ack-refused")
        elif error == "stale":
            self._require({PROVISIONAL, EXPIRED}, record, "ack-refused")
        elif error == "bad_args":
            self._require({PROVISIONAL}, record, "ack-refused")
        self._all(event("ack", **fields, **self._refusal(record, error),
                        src="observed", seq=record.seq))

    def _finalize(self, record, error) -> None:
        fields = dict(generation=record.args["generation"])
        if error is None:
            self._require({ACKNOWLEDGED}, record, "finalize-accepted")
            self._all(event("finalize", **fields, gate="ok", src="observed", seq=record.seq))
            self.current_generation = record.args["generation"]
            self._map(lambda h: replace(h, tag=RUNNING, prepared=None, candidate=None))
            self._forget_worlds()
            return
        if error == "bad_state" and self._phase_of(record):
            self._require(self._phase_of(record), record, "finalize-refused")
        elif error == "stale":
            self._require({ACKNOWLEDGED}, record, "finalize-refused")
        self._all(event("finalize", **fields, **self._refusal(record, error),
                        src="observed", seq=record.seq))

    def _mutation(self, record) -> None:
        """A guarded verb: accepted in RUNNING/PREPARED, else NAKed with the phase."""
        if self.hyps[0].tag is None:
            return
        if record.ok:
            self._remember(record)
            self._require(OPEN, record, "mutation-accepted")
            self._count("mutation:ok")
            self._merge_mutation(record)
        elif record.error == "bad_state" and self._phase_of(record):
            self._require(self._phase_of(record), record, "mutation-refused")
            self._count("mutation:bad_state")
            self._all(event("mutate", f"{record.name} refused", gate="refused",
                            reason="bad_state", detail=record.meta["detail"],
                            src="observed", seq=record.seq))

    def _merge_mutation(self, record) -> None:
        """Fold a run of accepted mutations into one event with a count."""
        merged = []
        for h in self.hyps:
            last = h.tail[1] if h.tail else None
            fields = dict(last.fields) if last else {}
            if last and last.kind == "mutate" and fields.get("gate") == "ok":
                again = event("mutate", gate="ok", count=fields["count"] + 1,
                              src="observed", seq=fields["seq"])
                merged.append(replace(h, tail=(h.tail[0], again)))
            else:
                merged.append(h.add(event("mutate", gate="ok", count=1,
                                          src="observed", seq=record.seq)))
        self.hyps = merged

    def _remember(self, record) -> None:
        """Side information later inference needs: routes, launches, PMP worlds
        and poked descriptors."""
        if record.name == "run":
            regs = record.args.get("regs") or {}
            hart = record.args.get("hart")
            if regs.get("a7") == LOCAL_BECOME_MAGIC:
                self.launches[hart] = {
                    "seq": record.seq, "hart": hart, "capability": regs.get("a0"),
                    "descriptor_addr": regs.get("a1"), "t_wall": record.t_wall,
                }
            else:
                self.launches.pop(hart, None)
        elif record.name == "sysreg":
            self._note_pmp(record, written=True)
        elif record.name == "route":
            target = record.args.get("target") or {}
            if target.get("kind") == "direct":
                self.direct.add(record.args.get("vec"))
            else:
                self.direct.discard(record.args.get("vec"))
        elif record.name == "poke":
            data = _payload(record.args.get("data"), self.blobs)
            if self.publish is not None and data is not None:
                # A value the operator wrote there is not a world's publication.
                offset = self.publish[0] - record.args["addr"]
                if 0 <= offset and offset + 8 <= len(data):
                    word = int.from_bytes(data[offset:offset + 8], "little")
                    self.last_published = word - self.publish[1]
            if data is not None and len(data) == DESCRIPTOR_LEN:
                try:
                    self.descriptors[record.args["addr"]] = WorldDescriptor.decode(data).to_json()
                except Exception:
                    pass

    def _peek(self, record) -> None:
        """The running world's published generation, if the recording has one."""
        if self.publish is None or self.hyps[0].tag is None:
            return
        address, bias = self.publish
        offset = address - record.args.get("addr", 0)
        if offset < 0 or offset + 8 > record.args.get("length", 0):
            return
        data = _payload(record.result, self.blobs)
        if data is None or len(data) < offset + 8:
            return
        generation = int.from_bytes(data[offset:offset + 8], "little") - bias
        if generation < 0 or generation == self.last_published:
            return
        self.last_published = generation
        for h in self.hyps:
            if (h.tag == PREPARED and h.prepared.grant is not None
                    and generation == h.prepared.generation):
                # The granted constructor's successor is running: a local become.
                self._require({PROVISIONAL, EXPIRED, ACKNOWLEDGED}, record, "published-generation")
                break
        # A successor that published may already have been rolled back; the
        # bytes it wrote are in a cell the rollback does not rewind.
        stale = [h.tag in OPEN and generation in h.discarded for h in self.hyps]
        if all(stale):
            self.stale_publications += 1
            return
        self._count("peek:published-generation")
        seen = event("observe", authority=generation, src="observed", via="peek",
                     seq=record.seq, assumed="authority")
        self.hyps = [h if old else h.add(seen) for h, old in zip(self.hyps, stale)]

    def _note_pmp(self, record, *, written: bool) -> None:
        csr = record.args.get("csr")
        csr = PMP_NUMBERS.get(csr, csr)
        if csr not in PMP_CSRS:
            return
        key = (record.args.get("hart", 0), csr)
        value = record.result if isinstance(record.result, int) else record.args.get("value")
        if isinstance(value, int):
            self.pmp[key] = value
        else:
            self.pmp.pop(key, None)
        if written:
            self.pmp_written[key] = record.seq

    def _sysreg_read(self, record) -> None:
        """Read the gate's phase, handoff generation and successor's I/O grant."""
        self._note_pmp(record, written=False)
        csr = record.args.get("csr")
        if csr in ("phase", "authority", 0x7C4, 0x7C5):
            value = record.result
            if not current_gate(self.hello) or type(value) is not int or value < 0:
                self._undetermined(f"seq {record.seq}: invalid transition status {csr}={value}")
                return
            if csr in ("phase", 0x7C4):
                if value not in PHASE_CODE:
                    self._undetermined(f"seq {record.seq}: unknown gate phase {value}")
                    return
                self._require(PHASE_CODE[value], record, "phase")
                self._count("sysreg:phase")
                seen = event("observe", phase=PHASE_NAMES[value], src="observed",
                             via="sysreg", seq=record.seq)
            else:
                if value == self.current_generation:
                    self._require(OPEN, record, "authority")
                elif any(h.prepared and h.prepared.generation == value for h in self.hyps):
                    self._require({PROVISIONAL, EXPIRED, ACKNOWLEDGED}, record, "authority")
                self._count("sysreg:authority")
                seen = event("observe", authority=value, src="observed", via="sysreg",
                             seq=record.seq)
            self._all(seen)
            return
        if record.args.get("csr") in ("portdrops", 0x7C3) and isinstance(record.result, int):
            # Frames the gate cut short because nobody was reading the port.
            # A refused local call reaches the recording only as such a frame.
            self._count("sysreg:portdrops")
            if record.result:
                self._undetermined(
                    f"seq {record.seq}: the gate counts {record.result} frame(s) abandoned on "
                    "a stalled port (`portdrops`); a reply or a trap event may be missing "
                    "from the recording")
            return
        if record.args.get("csr") not in ("pmpio", 0x7C1) or not isinstance(record.result, int):
            return
        relevant = [h for h in self.hyps if h.candidate is not None and h.candidate.io_cell
                    and h.candidate.hart == record.args.get("hart")]
        if len(relevant) != len(self.hyps):
            return
        self._count("sysreg:pmpio")
        if record.result == 0:
            # Activation withholds the cell and the successor's acknowledgement
            # installs it, so zero rules out ACKNOWLEDGED. It rules out nothing
            # else: after a rollback the hart holds its predecessor's setting,
            # which may also be zero. Only a provisional explanation therefore
            # reads zero as the model's withheld effect authority.
            self._require({PROVISIONAL, EXPIRED, RUNNING, PREPARED}, record, "io-withheld")
            withheld = event("observe", effects=False, src="observed", via="pmpio",
                             seq=record.seq)
            self._map(lambda h: h if h.tag in (RUNNING, PREPARED) else h.add(withheld))
        else:
            # Local acknowledgement installs it; so does restoring a predecessor
            # that held I/O. Both explanations are kept until a reply decides.
            self._require({ACKNOWLEDGED, RUNNING, PREPARED}, record, "io-installed")
            self._all(event("observe", effects=True, src="observed", via="pmpio",
                            seq=record.seq))

    def _trap(self, record) -> None:
        """A hart frozen at an `ecall`: a local call the gate refused."""
        args = record.args
        if args.get("cause") not in (ECALL_FROM_U, ECALL_FROM_S) or self.hyps[0].tag is None:
            return
        hart = args.get("hart")
        x = (args.get("snapshot") or {}).get("x") or []
        launch = self.launches.pop(hart, None)
        call = x[17] if len(x) > 17 else (LOCAL_BECOME_MAGIC if launch else None)
        reason = NAK_REASON.get(args.get("tval"))
        if reason is None:
            # `tval` is zero: an ordinary unrouted ecall, or a refusal by a
            # gate that predates refusal numbers.
            for h in self.hyps:
                grant = h.prepared.grant if h.tag == PREPARED and h.prepared else None
                if grant is not None and hart == grant and call in (None, LOCAL_BECOME_MAGIC):
                    self._undetermined(
                        f"seq {record.seq}: hart {grant} froze at an ecall while holding the "
                        "constructor grant, so its local become was refused; the transcript "
                        "carries no reason, and whether the prepared identity survived is "
                        "not on the wire")
                    return
            return
        if call == LOCAL_BECOME_MAGIC and args.get("cause") == ECALL_FROM_S:
            if len(x) > 12:
                capability, address, length = x[10], x[11], x[12]
            else:
                capability, address, length = (launch["capability"], launch["descriptor_addr"],
                                               DESCRIPTOR_LEN)
            self._refused_become(record, hart, reason, capability, address, length)
            return
        if call == LOCAL_ACK_MAGIC and len(x) > 10:
            self._refused_ack(record, hart, reason, x[10])
            return
        # A call whose arguments are not on the wire. `ack_local` changes
        # nothing when it refuses. A refused become can only change the phase
        # from PREPARED, and only with one of the reasons below.
        if reason in ("bad_args", "busy", "access_fault", "hash_mismatch") and any(
                h.tag == PREPARED for h in self.hyps) and call != LOCAL_ACK_MAGIC:
            self._undetermined(
                f"seq {record.seq}: hart {hart} froze at an ecall with `{reason}`, and the "
                "event does not show which gate call it made")
        self.unprojected += 1
        self._count(f"local-call-refused:{reason}")

    def _refused_ack(self, record, hart: int, reason: str, generation: int) -> None:
        """Project a refused `PXACKNOW`. `ack_local` never changes the phase."""
        self.transitions += 1
        self._count(f"local-ack:{reason}")
        via = f"local-ack-{reason.replace('_', '-')}"
        if reason == "stale":
            self._require({PROVISIONAL, EXPIRED}, record, via)
        elif reason == "bad_args":
            # The wrong hart, or the right hart outside the world activation gave it.
            self._require({PROVISIONAL}, record, via)
        elif reason == "bad_state":
            # Not provisional, or provisional with the deadline already past.
            self._require({RUNNING, PREPARED, EXPIRED, ACKNOWLEDGED}, record, via)

        def refused(h: Hypothesis) -> Hypothesis:
            own = h.candidate is not None and h.candidate.hart == hart
            displaced = reason == "bad_args" and own
            return h.add(event(
                "ack", f"hart {hart} froze at its PXACKNOW ecall",
                caller=f"hart:{hart}:displaced" if displaced else f"hart:{hart}",
                generation=generation, gate="refused", reason=reason,
                src="observed", via="trap", seq=record.seq))

        self._map(refused)

    def _refused_become(self, record, hart: int, reason: str, capability: int,
                        address: int, length: int) -> None:
        """Project a refused `PXBECOME`, in the order `activate_local` checks."""
        self.transitions += 1
        self._count(f"become:{reason}")
        descriptor = self.descriptors.get(address) if length == DESCRIPTOR_LEN else None

        def names(h: Hypothesis) -> bool:
            return h.prepared is not None and h.prepared.grant == hart

        def held(h: Hypothesis) -> bool:  # the grant check passes
            return names(h) and self._world(h) != "changed"

        def mismatched(h: Hypothesis) -> bool:  # a STALE that is not expiry
            return h.tag == PREPARED and (
                capability != h.prepared.capability
                or (descriptor is not None
                    and descriptor["generation"] != h.prepared.generation))

        via = f"become-{reason.replace('_', '-')}"
        abandon = False
        if reason == "unauthorized":
            # Wrong hart, changed world, or no grant at all (RUNNING, or a
            # remote-only prepare). Nothing was read and nothing changed.
            self._require(lambda h: not names(h) or self._world(h) != "intact", record, via)
        elif reason == "stale":
            # An expired grant, checked before anything else; or, in PREPARED,
            # a capability or generation that is not the prepared one.
            if descriptor is None and any(
                    names(h) and not h.prepared.expired and h.tag == PREPARED
                    and capability == h.prepared.capability for h in self.hyps):
                self._undetermined(
                    f"seq {record.seq}: hart {hart} was refused with `stale` and the "
                    "descriptor it presented is not in the transcript, so an expired grant "
                    "cannot be told from a wrong generation")
            self._require(lambda h: held(h) and (h.prepared.expired or mismatched(h)),
                          record, via, grant=True)
        elif reason == "bad_state":
            self._require(lambda h: held(h) and not h.prepared.expired
                          and h.tag in (PROVISIONAL, EXPIRED, ACKNOWLEDGED), record, via)
        elif reason == "hash_mismatch":
            # Reported only after `restore_predecessor` has dropped the identity.
            self._require(lambda h: held(h) and not h.prepared.expired and h.tag == PREPARED,
                          record, via)
            abandon = True
        else:
            self._require(lambda h: held(h) and not h.prepared.expired, record, via)
        if descriptor is None:
            # The refusal still tells the phase; the model event needs the
            # candidate, which the transcript does not hold.
            self.unprojected += 1
            if reason not in ("unauthorized", "stale", "bad_state"):
                self._undetermined(
                    f"seq {record.seq}: hart {hart}'s local become was refused with "
                    f"`{reason}` and the descriptor it presented is not in the transcript")
            return
        facts, attested = candidate_facts(descriptor, self.hello, bool(self.direct), local=True)
        if descriptor["hart"] == hart:
            facts["entries_legal"] = False  # `validate`: a caller cannot replace itself
        if reason == "hash_mismatch":
            facts["pages_match"] = False
        elif reason == "bad_args":
            computed = [name for name in FACTS if name not in attested]
            if all(facts[name] for name in computed):
                # Before capture (ownership, validation) the identity survives;
                # after it (staging the successor's PMP world) it does not.
                self._undetermined(
                    f"seq {record.seq}: hart {hart}'s local become was refused with bad_args, "
                    "yet every structural fact the transcript settles holds; the cause, and "
                    "whether the prepared identity survived, are not on the wire")
                facts["ownership_exclusive"] = False
        elif reason in ("busy", "access_fault"):
            # Before the capture, after it was undone, or with the undo incomplete.
            self._undetermined(
                f"seq {record.seq}: hart {hart}'s local become was refused with `{reason}`; "
                "that refusal does not say whether the transition state changed")

        assumed = []
        if reason != "hash_mismatch":
            assumed, attested = attested, []

        def refused(h: Hypothesis) -> Hypothesis:
            world = self._world(h) if names(h) else "intact"
            displaced = world == "changed" or (world == "unknown" and reason == "unauthorized")
            marks = attested + (["world"] if displaced and world == "unknown" else [])
            return h.add(event(
                "activate", f"hart {hart} froze at its PXBECOME ecall",
                caller=f"hart:{hart}:displaced" if displaced else f"hart:{hart}",
                capability=capability, generation=descriptor["generation"],
                hart=descriptor["hart"], io=bool(descriptor.get("io_cell", 0)), **facts,
                assumed=",".join(assumed) or None, attested=",".join(marks) or None,
                gate="refused", reason=reason,
                src="observed", via="trap", seq=record.seq))

        self._map(refused)
        if abandon:
            self._all(event("abandon", "hash_mismatch is reported after the capture is undone",
                            src="inferred", via="hash-mismatch", seq=record.seq))
            self._map(lambda h: replace(h, tag=RUNNING, prepared=None, candidate=None))
            self._forget_worlds()

    # -- result ------------------------------------------------------------

    def finish(self, digest: str) -> Projection:
        result = Projection(self.source, "determined", sha256=digest, rules=self.rules,
                            assumptions=self.assumptions, used=self.used,
                            stale_publications=self.stale_publications,
                            branches=self.branches, unprojected=self.unprojected)
        if self.transitions == 0:
            result.status = "no-transitions"
            return result
        if len(self.hyps) > 1:
            endings = sorted({self._ending(h) for h in self.hyps})
            self._undetermined(
                f"{len(self.hyps)} different hidden-event sequences fit the wire "
                f"({'; '.join(endings)})")
        result.reasons = self.reasons
        result.events = self.hyps[0].events()
        for item in result.events:
            if item.inferred:
                result.inferred[item.kind] = result.inferred.get(item.kind, 0) + 1
            if item.timing is not None:
                result.rollback_timing.append(item.timing)
                elapsed, deadline = item.timing
                if elapsed < deadline:
                    fields = dict(item.fields)
                    self._undetermined(
                        f"seq {fields['seq']}: {fields['via']} needs an inferred deadline "
                        f"of {deadline} us after only {elapsed} us on the host. "
                        "The recording cannot distinguish an early exit or unfenced "
                        "mutation from clock and transport uncertainty")
            if item.lifetime is not None:
                result.expiry_timing.append(item.lifetime)
        if self.reasons:
            result.status = "undetermined"
        return result

    @staticmethod
    def _ending(h: Hypothesis) -> str:
        inferred = [item.kind for item in h.events() if item.inferred and item.kind != "boot"]
        return "ending " + " ".join(inferred[-3:]) if inferred else "no hidden event"


def project(path: str | os.PathLike, *, publish: tuple[int, int] | None = None,
            publish_source: str = "", constructor_hart: int | None = None,
            constructor_source: str = "", source: str | None = None) -> Projection:
    """Project one transcript. Never guesses: see `Projection.status`."""
    path = os.fspath(path)
    if source is None:
        try:
            source = os.path.relpath(path, REPO)
        except ValueError:
            source = path
        if source.startswith(".."):
            source = path
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    scanned = scan(path)
    projector = Projector(source, path + ".blobs", publish=publish,
                          publish_source=publish_source, constructor_hart=constructor_hart,
                          constructor_source=constructor_source)
    if scanned.corrupt:
        projector._undetermined(
            f"{scanned.corrupt} record(s) are unreadable; a transition command may be missing")
    if scanned.truncated or scanned.gaps or scanned.seal_state == "open":
        projector._undetermined(
            "the transcript has a gap or an unverified ending. A transition may be missing")
    expected = None
    for record in scanned.records:
        if expected is not None and record.seq != expected:
            projector._undetermined(
                f"sequence numbers jump from {expected - 1} to {record.seq}; "
                "a transition command may be missing")
        expected = record.seq + 1
    projector.prescan(scanned.records)
    for record in scanned.records:
        projector.feed(record)
    return projector.finish(digest)


# --------------------------------------------------------------------------
# Running the Lean checker
# --------------------------------------------------------------------------


class CheckerUnavailable(RuntimeError):
    """`lake` is not installed, or the checker did not build."""


def build_checker() -> Path:
    """Build `formal/`'s `conform` executable and return its path."""
    lake = shutil.which("lake")
    if lake is None:
        raise CheckerUnavailable(
            "lake is not on PATH; install elan (formal/lean-toolchain pins the version)")
    built = subprocess.run([lake, "build", "conform"], cwd=FORMAL, capture_output=True,
                           text=True, check=False)
    if built.returncode != 0 or not CONFORM.exists():
        raise CheckerUnavailable(
            "`lake build conform` failed:\n" + built.stdout + built.stderr)
    return CONFORM


@dataclass(frozen=True)
class Verdict:
    status: int
    text: str

    @property
    def agrees(self) -> bool:
        return self.status == AGREE


def check(trace: str | os.PathLike, checker: Path | None = None) -> Verdict:
    """Replay one trace through the Lean model."""
    checker = checker or build_checker()
    shown = os.path.abspath(os.fspath(trace))
    if shown.startswith(str(REPO) + os.sep):
        shown = os.path.relpath(shown, REPO)
    ran = subprocess.run([str(checker), shown], cwd=REPO, capture_output=True, text=True,
                         check=False)
    return Verdict(ran.returncode, (ran.stdout + ran.stderr).strip())


# --------------------------------------------------------------------------
# The committed corpus
# --------------------------------------------------------------------------


def load_manifest() -> list[dict]:
    with open(MANIFEST, "r", encoding="utf-8") as handle:
        return json.load(handle)["recordings"]


def project_entry(entry: dict) -> Projection:
    publish = entry.get("publish")
    constructor = entry.get("constructor")
    return project(
        REPO / entry["transcript"],
        publish=(int(publish["addr"], 0), publish.get("bias", 0)) if publish else None,
        publish_source=publish.get("source", "") if publish else "",
        constructor_hart=constructor["hart"] if constructor else None,
        constructor_source=constructor.get("source", "") if constructor else "",
        source=entry["transcript"],
    )


def handwritten() -> list[tuple[Path, int]]:
    """Hand-written traces and the exit status each must produce.

    The file name carries the expectation: `reject-*.trace` must disagree with
    the model, everything else must agree.
    """
    out = []
    for path in sorted((TRACES / "handwritten").glob("*.trace")):
        out.append((path, DISAGREE if path.name.startswith("reject-") else AGREE))
    return out


def corpus(write: bool) -> int:
    checker = build_checker()
    failures = 0
    for entry in load_manifest():
        projection = project_entry(entry)
        print(projection.report())
        want = entry.get("status", "determined")
        if projection.status != want:
            print(f"  FAIL: expected projection status {want}")
            failures += 1
            continue
        if projection.status != "determined":
            continue
        trace = REPO / entry["trace"]
        if write:
            trace.parent.mkdir(parents=True, exist_ok=True)
            trace.write_text(projection.trace, encoding="utf-8")
        elif not trace.exists() or trace.read_text(encoding="utf-8") != projection.trace:
            print(f"  FAIL: {entry['trace']} is not what the transcript projects to; "
                  "run `python3 -m tools.conformance corpus --write` and review the diff")
            failures += 1
            continue
        verdict = check(trace, checker)
        print("  " + verdict.text.replace("\n", "\n  "))
        failures += not verdict.agrees
    for path, want in handwritten():
        verdict = check(path, checker)
        print(verdict.text)
        if verdict.status != want:
            print(f"  FAIL: expected exit status {want}, got {verdict.status}")
            failures += 1
    print(f"{'FAIL' if failures else 'OK'}: {failures} unexpected result(s)")
    return 1 if failures else 0


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def _publish(text: str) -> tuple[int, int]:
    address, _, bias = text.partition(":")
    return int(address, 0), int(bias, 0) if bias else 0


def _projection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("transcript")
    parser.add_argument(
        "--publish", type=_publish, metavar="ADDR[:BIAS]",
        help="address where the running world writes its generation plus BIAS "
             "(an assumption about the workload, not a fact in the transcript)")
    parser.add_argument(
        "--constructor-hart", type=int, metavar="HART",
        help="project each prepare as naming this hart as the local constructor "
             "(an assumption, for recordings that predate the prepare argument)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check recorded gate transitions against the Lean model.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="project a transcript and check the trace")
    _projection_arguments(run)
    run.add_argument("-o", "--output", help="also keep the trace here")
    only = commands.add_parser("project", help="project a transcript to a trace")
    _projection_arguments(only)
    only.add_argument("-o", "--output", help="write the trace here instead of stdout")
    checking = commands.add_parser("check", help="replay traces through the Lean model")
    checking.add_argument("traces", nargs="+")
    whole = commands.add_parser(
        "corpus", help="re-project every committed recording and check every committed trace")
    whole.add_argument("--write", action="store_true",
                       help="rewrite the projected traces under formal/traces/recordings/")
    args = parser.parse_args(argv)

    try:
        if args.command == "corpus":
            return corpus(args.write)
        if args.command == "check":
            checker = build_checker()
            status = AGREE
            for trace in args.traces:
                verdict = check(trace, checker)
                print(verdict.text)
                status = status or verdict.status
            return status

        projection = project(args.transcript, publish=args.publish,
                             constructor_hart=args.constructor_hart)
        print(projection.report(), file=sys.stderr)
        if projection.status == "no-transitions":
            return AGREE
        if projection.status != "determined":
            return UNDETERMINED
        if args.command == "project":
            if args.output:
                Path(args.output).write_text(projection.trace, encoding="utf-8")
            else:
                sys.stdout.write(projection.trace)
            return AGREE
        output = Path(args.output) if args.output else None
        if output is None:
            import tempfile
            with tempfile.TemporaryDirectory() as scratch:
                trace = Path(scratch) / "projected.trace"
                trace.write_text(projection.trace, encoding="utf-8")
                verdict = check(trace)
        else:
            output.write_text(projection.trace, encoding="utf-8")
            verdict = check(output)
        print(verdict.text)
        return verdict.status
    except CheckerUnavailable as error:
        print(f"conformance: {error}", file=sys.stderr)
        return MALFORMED


if __name__ == "__main__":
    raise SystemExit(main())
