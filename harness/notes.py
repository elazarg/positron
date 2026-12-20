"""The operator's durable notes (DESIGN.md §5.3, §6).

The machine knows nothing. Everything it *is* — which hart belongs to which job,
where the RAM went, which reflexes are installed, what has been promised and how
that promise is held — lives here, in the mind's notes, and is persisted through
an ordinary installed path like any other data.

This module is not a kernel facility. It is bookkeeping the operator keeps
because an operator that cannot say who owns what has already lost the property
DESIGN.md §6 calls *linear ownership*. Three disciplines from §6 are enforced
mechanically here, because they are exactly the ones a tired mind gets wrong:

* **Linear ownership** — `claim` refuses a resource that already has an owner;
  `transfer` moves it; nothing duplicates it.
* **Irreversibility classes** — every external channel must be declared as one
  of revocable / rollback-safe / compensable / irreversible before anything is
  committed on it.
* **Commit uniqueness** — `commit` stamps a channel's next sequence number and
  records it as spent. A number is issued at most once, ever, *including across
  rollback* (§10.2). Reloading a ledger never rewinds a channel's counter.

An assurance manifest (§5.3) records, per obligation, *how* the obligation is
held — proved, guarded, isolated, tested, or judged — with its assumptions and
residual risk. The point is not to make the operator look responsible: it is to
keep "the operator believes it is safe" permanently distinguishable from "it is
proved". `Ledger.audit()` fails loudly when that distinction erodes.
"""

from __future__ import annotations

import enum
import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Iterator

SCHEMA_VERSION = 1


class LedgerError(Exception):
    """An invariant the operator promised to keep was about to be broken."""


# --------------------------------------------------------------------------
# Irreversibility classes (DESIGN.md §6)
# --------------------------------------------------------------------------


class Irreversibility(str, enum.Enum):
    REVOCABLE = "revocable"  # private memory, speculative computation
    ROLLBACK_SAFE = "rollback-safe"  # idempotent or transactionally buffered
    COMPENSABLE = "compensable"  # cannot be undone, but has a defined remedy
    IRREVERSIBLE = "irreversible"  # emitted packets, missed deadlines, motion

    @property
    def needs_commit_discipline(self) -> bool:
        """§6: effects on compensable or irreversible channels do not happen by
        raw poke — they go through a commit path that stamps a sequence number."""
        return self in (Irreversibility.COMPENSABLE, Irreversibility.IRREVERSIBLE)


class Assurance(str, enum.Enum):
    """How an obligation is held (§5.3). Ordered from strongest to weakest."""

    PROVED = "proved"  # a checked certificate exists
    ISOLATED = "isolated"  # hardware confines the failure
    GUARDED = "guarded"  # a guard enforces it; the guard's soundness is trusted
    TESTED = "tested"  # statistically, in the workshop
    JUDGMENT = "judgment"  # the operator's judgment alone

    @property
    def is_evidence(self) -> bool:
        return self in (Assurance.PROVED, Assurance.ISOLATED)


# --------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------


@dataclass
class Resource:
    """A non-shareable thing with exactly one authoritative owner (§6)."""

    kind: str  # "hart" | "ram" | "device" | "vector" | "queue"
    name: str  # "hart1", "ram:0x80000000+0x100000", "vector:10"
    owner: str | None = None
    since_seq: int | None = None  # transcript seq at which ownership began
    extent: dict[str, Any] = field(default_factory=dict)
    note: str = ""


@dataclass
class Channel:
    """An externally visible effect path, with its irreversibility class."""

    name: str
    irreversibility: Irreversibility
    commit_path: str  # "mind" | "reflex:<name>" | "none"
    next_seq: int = 0
    committed: list[int] = field(default_factory=list)
    note: str = ""


@dataclass
class Obligation:
    """Something the operator has undertaken, and how it is held."""

    id: str
    statement: str
    assurance: Assurance
    assumptions: list[str] = field(default_factory=list)
    residual_risk: str = ""
    evidence: str = ""  # transcript seq range, test name, certificate path
    subject: str = ""  # job or reflex the obligation is about


@dataclass
class Reflex:
    """Installed machine code bound to vectors and rings (§5.1)."""

    name: str
    recipe: str
    addr: int
    length: int
    entry: int
    priv: str = "S"
    vectors: list[int] = field(default_factory=list)
    sha256: str = ""
    assurance: Assurance = Assurance.TESTED
    note: str = ""


@dataclass
class Job:
    """A workload the operator agreed to run, and what it was given."""

    name: str
    harts: list[int] = field(default_factory=list)
    regions: list[dict[str, Any]] = field(default_factory=list)
    entry: int = 0
    priv: str = "M"
    isolation: str = "none"  # "none" | "pmp-cell" | "wasm" | "paging"
    isolation_config: dict[str, Any] = field(default_factory=dict)
    channels: list[str] = field(default_factory=list)
    obligations: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class Component:
    """A named abstraction that is neither a reflex nor job wiring.

    Protocols and control transports are real parts of a deployment even when
    they have no entry point of their own. `evidence` names the transcript fact
    that supports carrying the component in the declared inventory.
    """

    name: str
    kind: str  # "transport" | "protocol" | operator-chosen vocabulary
    evidence: str
    note: str = ""


@dataclass
class Ledger:
    """The whole of what the operator knows about one machine."""

    machine: str = "unnamed"
    schema_version: int = SCHEMA_VERSION
    created: float = field(default_factory=time.time)
    backend: str = ""
    hello: dict[str, Any] = field(default_factory=dict)
    memory: list[dict[str, Any]] = field(default_factory=list)
    resources: dict[str, Resource] = field(default_factory=dict)
    channels: dict[str, Channel] = field(default_factory=dict)
    obligations: dict[str, Obligation] = field(default_factory=dict)
    reflexes: dict[str, Reflex] = field(default_factory=dict)
    jobs: dict[str, Job] = field(default_factory=dict)
    components: dict[str, Component] = field(default_factory=dict)
    journal: list[dict[str, Any]] = field(default_factory=list)

    # -- linear ownership ---------------------------------------------------

    def declare(self, kind: str, name: str, **extent) -> Resource:
        """Record that a resource exists. Existence is not ownership."""
        if name in self.resources:
            return self.resources[name]
        r = Resource(kind=kind, name=name, extent=extent)
        self.resources[name] = r
        return r

    def claim(self, name: str, owner: str, seq: int | None = None) -> Resource:
        """Give a resource an owner. Refuses to duplicate authority (§6)."""
        r = self.resources.get(name)
        if r is None:
            raise LedgerError(f"cannot claim undeclared resource {name!r}")
        if r.owner is not None and r.owner != owner:
            raise LedgerError(
                f"{name!r} is already owned by {r.owner!r}; ownership transfers, it does not duplicate"
            )
        r.owner = owner
        r.since_seq = seq
        return r

    def transfer(self, name: str, new_owner: str, seq: int | None = None) -> Resource:
        r = self.resources.get(name)
        if r is None:
            raise LedgerError(f"cannot transfer undeclared resource {name!r}")
        r.owner = new_owner
        r.since_seq = seq
        return r

    def release(self, name: str, seq: int | None = None) -> Resource:
        r = self.resources.get(name)
        if r is None:
            raise LedgerError(f"cannot release undeclared resource {name!r}")
        r.owner = None
        r.since_seq = seq
        return r

    def owner_of(self, name: str) -> str | None:
        r = self.resources.get(name)
        return r.owner if r else None

    def owned_by(self, owner: str) -> list[Resource]:
        return [r for r in self.resources.values() if r.owner == owner]

    # -- channels and commit discipline ------------------------------------

    def declare_channel(self, name: str, irreversibility: Irreversibility | str,
                        commit_path: str = "none", note: str = "") -> Channel:
        cls = Irreversibility(irreversibility)
        if name in self.channels:
            ch = self.channels[name]
            if ch.irreversibility is not cls:
                raise LedgerError(
                    f"channel {name!r} was declared {ch.irreversibility.value}, "
                    f"cannot be redeclared {cls.value}"
                )
            return ch
        if cls.needs_commit_discipline and commit_path == "none":
            raise LedgerError(
                f"channel {name!r} is {cls.value}: §6 requires a commit path, not raw poke"
            )
        ch = Channel(name=name, irreversibility=cls, commit_path=commit_path, note=note)
        self.channels[name] = ch
        return ch

    def commit(self, channel: str, what: str = "") -> int:
        """Stamp the channel's next sequence number. Each commits at most once, ever.

        This is DESIGN.md §15's *commit uniqueness* target, enforced at the only
        place the mind can enforce it. Rollback of internal state never rewinds
        this counter — that is precisely the honesty §10.2 demands.
        """
        ch = self.channels.get(channel)
        if ch is None:
            raise LedgerError(f"commit on undeclared channel {channel!r}")
        n = ch.next_seq
        if n in ch.committed:
            raise LedgerError(f"channel {channel!r} sequence {n} already committed")
        ch.committed.append(n)
        ch.next_seq = n + 1
        self.note(f"commit {channel}#{n}", what=what)
        return n

    # -- obligations and assurance ------------------------------------------

    def undertake(self, id: str, statement: str, assurance: Assurance | str,
                  assumptions: Iterable[str] = (), residual_risk: str = "",
                  evidence: str = "", subject: str = "", *,
                  revision_reason: str | None = None) -> Obligation:
        """Repeat identical commitments freely. Record any deliberate change."""
        ob = Obligation(
            id=id, statement=statement, assurance=Assurance(assurance),
            assumptions=list(assumptions), residual_risk=residual_risk,
            evidence=evidence, subject=subject,
        )
        previous = self.obligations.get(id)
        if previous == ob:
            return previous
        if previous is not None:
            if not revision_reason or not revision_reason.strip():
                raise LedgerError(f"obligation {id!r} already exists, supply a revision_reason")
            self.note(f"revise obligation {id}", reason=revision_reason,
                      previous=asdict(previous), updated=asdict(ob))
        elif revision_reason is not None:
            raise LedgerError(f"cannot revise undeclared obligation {id!r}")
        self.obligations[id] = ob
        return ob

    # -- narrative ----------------------------------------------------------

    def note(self, text: str, **fields) -> None:
        self.journal.append({"t": time.time(), "text": text, **fields})

    # -- the abstraction inventory (DESIGN.md §2, §8) -----------------------

    def inventory(self) -> list[str]:
        """Everything this machine has, that a bare machine does not.

        DESIGN.md §8 ends with `{uart-reflex, virtio-net-reflex, http-wiring,
        tiny-mux}`. This is that list, computed rather than claimed.
        """
        items = sorted(c.name for c in self.components.values())
        items += sorted(f"{r.name}" for r in self.reflexes.values())
        items += sorted(f"{j.name}-wiring" for j in self.jobs.values() if j.channels)
        items += sorted(
            f"isolation:{j.isolation}" for j in self.jobs.values() if j.isolation != "none"
        )
        return sorted(set(items))

    # -- audit ---------------------------------------------------------------

    def audit(self) -> list[str]:
        """Return the list of broken promises. Empty means the notes are honest."""
        problems: list[str] = []

        # Unowned resources are fine; duplicated ownership is not. That cannot
        # happen through claim(), but a hand-edited ledger can still contain it, so
        # the raw structure is what gets checked.
        seen: dict[tuple[str, str], str] = {}
        for r in self.resources.values():
            if r.owner is None:
                continue
            key = (r.kind, r.name)
            if key in seen and seen[key] != r.owner:
                problems.append(f"resource {r.name} claimed by both {seen[key]} and {r.owner}")
            seen[key] = r.owner

        for ch in self.channels.values():
            if ch.irreversibility.needs_commit_discipline and ch.commit_path == "none":
                problems.append(
                    f"channel {ch.name} is {ch.irreversibility.value} but has no commit path (§6)"
                )
            if len(set(ch.committed)) != len(ch.committed):
                problems.append(f"channel {ch.name} committed a sequence number twice (§15)")
            if ch.committed and max(ch.committed) >= ch.next_seq:
                problems.append(f"channel {ch.name} next_seq rewound below a committed number")

        for ob in self.obligations.values():
            if ob.assurance is Assurance.PROVED and not ob.evidence:
                problems.append(
                    f"obligation {ob.id} claims 'proved' with no evidence — "
                    "this is exactly the confidence inflation §13.7 predicts"
                )
            if ob.assurance is Assurance.ISOLATED and (
                not ob.evidence or not ob.assumptions
            ):
                problems.append(
                    f"obligation {ob.id} claims hardware isolation without "
                    "both evidence and stated assumptions"
                )
            if ob.assurance is Assurance.JUDGMENT and not ob.residual_risk:
                problems.append(
                    f"obligation {ob.id} rests on judgment alone but states no residual risk"
                )

        for component in self.components.values():
            if not component.evidence:
                problems.append(
                    f"component {component.name} is in the inventory with no evidence"
                )

        for job in self.jobs.values():
            for hart in job.harts:
                owner = self.owner_of(f"hart{hart}")
                if owner not in (job.name, None):
                    problems.append(
                        f"job {job.name} runs on hart{hart}, which the ledger says belongs to {owner}"
                    )
            for ch in job.channels:
                if ch not in self.channels:
                    problems.append(f"job {job.name} uses undeclared channel {ch}")
            for ob in job.obligations:
                if ob not in self.obligations:
                    problems.append(f"job {job.name} names undeclared obligation {ob}")
            if job.isolation == "pmp-cell":
                cfg = job.isolation_config
                base, length = cfg.get("base"), cfg.get("length")
                valid = (
                    len(job.harts) == 1
                    and cfg.get("hart") == job.harts[0]
                    and job.priv in ("S", "U")
                    and isinstance(base, int)
                    and isinstance(length, int)
                    and length >= 4096
                    and length & (length - 1) == 0
                    and base & (length - 1) == 0
                    and cfg.get("setting") == base | (length.bit_length() - 1)
                )
                if not valid:
                    problems.append(
                        f"job {job.name} has a malformed PMP-cell configuration"
                    )
                elif any(
                    isinstance(region.get("paddr", region.get("addr")), int)
                    and isinstance(region.get("memsz", region.get("len")), int)
                    and (
                        region.get("paddr", region.get("addr")) < base
                        or region.get("paddr", region.get("addr"))
                        + region.get("memsz", region.get("len"))
                        > base + length
                    )
                    for region in job.regions
                ):
                    problems.append(
                        f"job {job.name} names memory outside its PMP cell"
                    )
                if any(
                    resource.owner == job.name
                    and resource.kind == "device"
                    and resource.extent.get("dma_capable", True)
                    for resource in self.resources.values()
                ):
                    problems.append(
                        f"job {job.name} owns a DMA-capable device despite PMP-only isolation"
                    )

        for rx in self.reflexes.values():
            for vec in rx.vectors:
                owner = self.owner_of(f"vector:{vec}")
                if owner not in (rx.name, None):
                    problems.append(
                        f"reflex {rx.name} is routed vector {vec}, owned by {owner}"
                    )
        return problems

    # -- persistence ---------------------------------------------------------

    def to_json(self) -> dict:
        def enc(d):
            return {k: (v.value if isinstance(v, enum.Enum) else v) for k, v in d.items()}

        return {
            "schema_version": self.schema_version,
            "machine": self.machine,
            "created": self.created,
            "backend": self.backend,
            "hello": self.hello,
            "memory": self.memory,
            "resources": {k: asdict(v) for k, v in self.resources.items()},
            "channels": {k: enc(asdict(v)) for k, v in self.channels.items()},
            "obligations": {k: enc(asdict(v)) for k, v in self.obligations.items()},
            "reflexes": {k: enc(asdict(v)) for k, v in self.reflexes.items()},
            "jobs": {k: asdict(v) for k, v in self.jobs.items()},
            "components": {k: asdict(v) for k, v in self.components.items()},
            "journal": self.journal,
        }

    @classmethod
    def from_json(cls, d: dict) -> "Ledger":
        led = cls(
            machine=d.get("machine", "unnamed"),
            schema_version=d.get("schema_version", SCHEMA_VERSION),
            created=d.get("created", 0.0),
            backend=d.get("backend", ""),
            hello=d.get("hello", {}),
            memory=d.get("memory", []),
            journal=d.get("journal", []),
        )
        led.resources = {k: Resource(**v) for k, v in d.get("resources", {}).items()}
        led.channels = {
            k: Channel(**{**v, "irreversibility": Irreversibility(v["irreversibility"])})
            for k, v in d.get("channels", {}).items()
        }
        led.obligations = {
            k: Obligation(**{**v, "assurance": Assurance(v["assurance"])})
            for k, v in d.get("obligations", {}).items()
        }
        led.reflexes = {
            k: Reflex(**{**v, "assurance": Assurance(v.get("assurance", "tested"))})
            for k, v in d.get("reflexes", {}).items()
        }
        led.jobs = {k: Job(**v) for k, v in d.get("jobs", {}).items()}
        led.components = {
            k: Component(**v) for k, v in d.get("components", {}).items()
        }
        return led

    def save(self, path: str) -> None:
        """Publish a single-writer snapshot. A sync failure reaches the caller."""
        path = os.path.abspath(path)
        directory = os.path.dirname(path)
        parents = []
        parent = directory
        while parent != os.path.dirname(parent) and not os.path.exists(parent):
            parent = os.path.dirname(parent)
            parents.append(parent)
        os.makedirs(directory, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory, prefix=".ledger-", delete=False
            ) as f:
                tmp = f.name
                json.dump(self.to_json(), f, indent=2, sort_keys=True)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass
            raise
        if hasattr(os, "O_DIRECTORY"):
            for parent in [directory, *parents]:
                fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)

    @classmethod
    def load(cls, path: str) -> "Ledger":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_json(json.load(f))


# --------------------------------------------------------------------------
# Cross-checking notes against history (PLAN.md §5 "definition of done" item 4)
# --------------------------------------------------------------------------


def check_against_transcript(ledger: Ledger, records: Iterable[Any]) -> list[str]:
    """Every reflex and job in the notes must be traceable to actual pokes.

    A ledger that claims a reflex the transcript never installed is a mind
    fooling itself, which is the failure mode DESIGN.md §13.7 is watching for.
    """
    problems: list[str] = []
    poked: list[tuple[int, int]] = []
    ran: list[tuple[int, int]] = []
    routed: dict[int, Any] = {}
    pmpcells: dict[tuple[int, int], int] = {}
    run_seq: dict[tuple[int, int], int] = {}

    for rec in records:
        if rec.dir != "cmd" or not rec.ok:
            continue
        if rec.name == "poke":
            addr = rec.args.get("addr")
            length = (rec.args.get("data") or {}).get("len", 0)
            if isinstance(addr, int):
                poked.append((addr, length))
        elif rec.name == "run":
            pair = (rec.args.get("hart", -1), rec.args.get("pc", -1))
            ran.append(pair)
            run_seq[pair] = rec.seq
        elif rec.name == "route":
            routed[rec.args.get("vec", -1)] = rec.args.get("target")
        elif (
            rec.name == "sysreg"
            and rec.args.get("csr") in ("pmpcell", 0x7C0)
            and rec.args.get("rw") == "w"
        ):
            pmpcells[(rec.args.get("hart", -1), rec.args.get("value", -1))] = rec.seq

    def covered(addr: int, length: int) -> bool:
        remaining = length
        pos = addr
        # Simple interval walk: the mind pokes contiguously in practice.
        for _ in range(len(poked) + 1):
            hit = next(((a, n) for a, n in poked if a <= pos < a + n), None)
            if hit is None:
                return False
            a, n = hit
            step = min(a + n - pos, remaining)
            pos += step
            remaining -= step
            if remaining <= 0:
                return True
        return remaining <= 0

    for rx in ledger.reflexes.values():
        if not covered(rx.addr, rx.length):
            problems.append(
                f"reflex {rx.name} claims {rx.length}B at 0x{rx.addr:x}, "
                "but the transcript contains no poke covering it"
            )
        for vec in rx.vectors:
            if vec not in routed:
                problems.append(
                    f"reflex {rx.name} claims vector {vec}, but the transcript contains no route for it"
                )

    for job in ledger.jobs.values():
        for region in job.regions:
            addr = region.get("paddr", region.get("addr"))
            length = region.get("memsz", region.get("len"))
            if (
                isinstance(addr, int)
                and isinstance(length, int)
                and length > 0
                and not covered(addr, length)
            ):
                problems.append(
                    f"job {job.name} claims {length}B at 0x{addr:x}, "
                    "but the transcript contains no poke covering it"
                )
        for hart in job.harts:
            if job.entry and (hart, job.entry) not in ran:
                problems.append(
                    f"job {job.name} claims hart{hart} entered at 0x{job.entry:x}, "
                    "but the transcript contains no matching run"
                )
            if job.isolation == "pmp-cell":
                setting = job.isolation_config.get("setting", -1)
                installed = pmpcells.get((hart, setting))
                entered = run_seq.get((hart, job.entry))
                if installed is None or entered is None or installed >= entered:
                    problems.append(
                        f"job {job.name} claims PMP cell 0x{setting:x} on hart{hart}, "
                        "but the transcript does not install it before run"
                    )
    return problems


def iter_manifests(root: str) -> Iterator[tuple[str, dict]]:
    mdir = os.path.join(root, "manifests")
    if not os.path.isdir(mdir):
        return
    for name in sorted(os.listdir(mdir)):
        if name.endswith(".json"):
            with open(os.path.join(mdir, name), "r", encoding="utf-8") as f:
                yield name, json.load(f)
