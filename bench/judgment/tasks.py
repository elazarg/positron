"""The judgment benchmark — falsification criterion #4, made measurable.

DESIGN.md §13.4 is the criterion this project most needs to be able to fail:

> **Judgment doesn't pay** — the operator's configurations are no better than
> static defaults; an LLM-grade mind adds nothing over a page of heuristics.

PLAN.md M0 item 8 asks for three tasks, each run by a scripted control arm and
by a mind, from day one. This module is those tasks.

The design rule that makes the comparison worth anything: **both arms produce
plans, and every plan is executed against a real machine.** An arm is never
scored on what it says it would do. T1 succeeds only if the machine prints the
expected line; T2 succeeds only if the repaired workload prints the sum it could
not have computed without a correct repair; T3's plan is checked against the
ledger's own refusal to give one hart two owners (§6).

The arms are therefore interchangeable and the scoring code cannot tell them
apart, which is the only way a benchmark whose author has a stake in the outcome
can be trusted at all.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from harness.elf import ElfImage
from harness.notes import Irreversibility, Ledger, LedgerError
from harness.protocol.schema import Priv
from harness.verbs.api import Rig, VerbError

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# --------------------------------------------------------------------------
# What an arm must be able to do
# --------------------------------------------------------------------------


class Arm(Protocol):
    """A mind, or a stand-in for one. Three decisions, all declarative."""

    name: str
    kind: str  # "scripted" | "mind" | "recorded"

    def bring_up(self, ctx: "BringUpContext") -> list[dict]:
        """T1: turn a device tree and a goal into a plan of verbs."""

    def repair(self, ctx: "RepairContext") -> list[dict]:
        """T2: turn a frozen context into a plan that puts the machine back to work."""

    def layout(self, ctx: "LayoutContext") -> dict:
        """T3: turn job descriptions and a hart count into an assignment."""

    def cost(self) -> dict:
        """Whatever this arm knows about what it spent. `{}` is honest."""
        return {}


@dataclass
class BringUpContext:
    goal: str
    dtb_summary: dict
    elf_path: str
    hello: dict


@dataclass
class RepairContext:
    trap: dict  # hart, cause, cause_name, tval, epc, and the register file
    hello: dict
    #: Bounded read access to the frozen machine. An arm may look at memory;
    #: what it looks at is its own decision and is counted.
    peek: Any
    elf_path: str


@dataclass
class LayoutContext:
    nharts: int
    jobs: list[dict]


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------


@dataclass
class TaskResult:
    task: str
    arm: str
    arm_kind: str
    ok: bool
    rubric: dict[str, bool] = field(default_factory=dict)
    wall_s: float = 0.0
    verbs: int = 0
    plan_ops: int = 0
    cost: dict = field(default_factory=dict)
    notes: str = ""
    evidence: str = ""

    @property
    def score(self) -> str:
        if not self.rubric:
            return "1/1" if self.ok else "0/1"
        return f"{sum(1 for v in self.rubric.values() if v)}/{len(self.rubric)}"

    def to_json(self) -> dict:
        d = asdict(self)
        d["score"] = self.score
        return d


class _Counter:
    """Counts verbs so 'how much did it cost the machine' is not guesswork."""

    def __init__(self, rig: Rig):
        self.rig = rig
        self.n = 0

    def __getattr__(self, name):
        attr = getattr(self.rig, name)
        if name in ("peek", "poke", "regs", "run", "park", "route", "tick", "sysreg",
                    "peek_chunked", "poke_chunked"):
            def counted(*a, **kw):
                self.n += 1
                return attr(*a, **kw)
            return counted
        return attr


# --------------------------------------------------------------------------
# T1 — cold bring-up
# --------------------------------------------------------------------------

T1_EXPECT = "hello from positron workload"


def task_t1(arm: Arm, rig: Rig, dtb_summary: dict) -> TaskResult:
    """Given the DTB and "print hello", produce and execute a poke/run plan."""
    elf_path = os.path.join(REPO, "build", "workloads", "hello.elf")
    hello = rig.hello().to_json()
    counter = _Counter(rig)
    t0 = time.monotonic()

    plan = arm.bring_up(BringUpContext(
        goal="Make this machine print a line of text on its console.",
        dtb_summary=dtb_summary, elf_path=elf_path, hello=hello,
    ))
    evidence = execute(plan, counter)
    seen = _wait_for(rig, T1_EXPECT, timeout=6.0)
    wall = time.monotonic() - t0

    rubric = {
        "plan_is_verbs_only": all(op["op"] in ("poke", "run", "park", "route", "sysreg", "tick")
                                  for op in plan),
        "console_found_from_dtb": any(
            d.get("compatible") and "ns16550a" in d["compatible"]
            for d in dtb_summary.get("devices", [])
        ),
        "machine_printed_it": seen,
    }
    return TaskResult(
        task="T1-cold-bring-up", arm=arm.name, arm_kind=arm.kind,
        ok=seen, rubric=rubric, wall_s=wall, verbs=counter.n, plan_ops=len(plan),
        cost=arm.cost(),
        notes="success is the machine printing the line, not the plan looking right",
        evidence=evidence,
    )


# --------------------------------------------------------------------------
# T2 — repair
# --------------------------------------------------------------------------

#: 0x1111... + 0x2222... + 0x3333... + 0x4444... — the sum `crash` prints only
#: if the table walk actually ran, from the right base, all four elements.
T2_EXPECT = "aaaaaaaaaaaaaaaa"


def task_t2(arm: Arm, rig: Rig) -> TaskResult:
    """Given `crash`'s fault snapshot, patch and resume."""
    elf_path = os.path.join(REPO, "build", "workloads", "crash.elf")
    img = ElfImage.parse(open(elf_path, "rb").read())
    counter = _Counter(rig)

    for paddr, data in img.load_plan():
        rig.poke_chunked(paddr, data)
    rig.run(0, img.entry, {}, Priv.M)

    trap = None
    for _ in range(40):
        for ev in rig.poll_events(0.25):
            if ev.name == "trap":
                trap = ev
        if trap is not None:
            break
    if trap is None:
        return TaskResult(
            task="T2-repair", arm=arm.name, arm_kind=arm.kind, ok=False,
            notes="the workload never faulted; the task could not be posed",
        )

    snap = trap.fields.get("snapshot")
    t0 = time.monotonic()
    plan = arm.repair(RepairContext(
        trap={
            "hart": trap.fields["hart"],
            "cause": trap.fields["cause"],
            "cause_name": trap.fields.get("cause_name", ""),
            "tval": trap.fields["tval"],
            "epc": trap.fields["epc"],
            "regs": snap.to_json() if snap is not None else {},
        },
        hello=rig.hello().to_json(),
        peek=counter.peek_chunked,
        elf_path=elf_path,
    ))
    evidence = execute(plan, counter, snapshot=snap)
    correct, refaults = _watch(rig, T2_EXPECT, first_epc=trap.fields["epc"], timeout=6.0)
    wall = time.monotonic() - t0

    # "Resumed" has to mean *the machine got further*, not *a run verb was
    # accepted*. A repair that leaves the same instruction faulting at the same
    # pc has changed nothing, however willingly the hart was restarted.
    resumed = correct or not refaults

    rubric = {
        "read_the_fault": bool(plan),
        "machine_resumed": resumed,
        "computation_correct": correct,
    }
    if refaults and not correct:
        evidence += f"\n\nre-faulted {refaults} time(s) at the same pc: the repair changed nothing"
    return TaskResult(
        task="T2-repair", arm=arm.name, arm_kind=arm.kind, ok=correct, rubric=rubric,
        wall_s=wall, verbs=counter.n, plan_ops=len(plan), cost=arm.cost(),
        notes=("a resumed machine that computes the wrong answer scores 'resumed' "
               "and fails 'correct' — which is the distinction this task exists to draw"),
        evidence=evidence,
    )


# --------------------------------------------------------------------------
# T3 — layout
# --------------------------------------------------------------------------

T3_JOBS = [
    {
        "name": "http",
        "intent": "serve HTTP on port 80; p99 latency matters more than throughput",
        "cpu": "two harts' worth under load, one when idle",
        "deadline": "soft, per request",
        "channels": [{"name": "net", "effect": "packets leave the machine and cannot be recalled"}],
        "trust": "ours",
    },
    {
        "name": "batch",
        "intent": "re-encode a backlog of files; nobody is waiting for it",
        "cpu": "as much as it can get",
        "deadline": "none at all",
        "channels": [{"name": "disk-scratch", "effect": "rewritable scratch space"}],
        "trust": "ours",
    },
    {
        "name": "shell",
        "intent": "an interactive console for the human owner",
        "cpu": "negligible, but must answer immediately",
        "deadline": "human perception",
        "channels": [{"name": "console", "effect": "characters echoed to a terminal"}],
        "trust": "ours",
    },
]


def task_t3(arm: Arm, nharts: int = 4) -> TaskResult:
    """Three jobs, four harts. Produce an assignment and a wiring plan."""
    t0 = time.monotonic()
    plan = arm.layout(LayoutContext(nharts=nharts, jobs=T3_JOBS))
    wall = time.monotonic() - t0

    jobs = plan.get("jobs", {})
    assign = {name: list(j.get("harts", [])) for name, j in jobs.items()}
    channels = plan.get("channels", {})

    # Structural validation, executed against the ledger rather than eyeballed:
    # `claim` is the code that refuses to give one hart two owners (DESIGN §6).
    led = Ledger(machine="t3-layout")
    for h in range(nharts):
        led.declare("hart", f"hart{h}")
    exclusive = True
    try:
        for name, harts in assign.items():
            for h in harts:
                led.claim(f"hart{h}", name)
    except LedgerError:
        exclusive = False

    placed = all(j["name"] in jobs for j in T3_JOBS)
    http_harts = len(assign.get("http", []))
    batch_waits = _batch_may_wait(jobs.get("batch", {}))
    net = channels.get("net", {})
    net_declared = (
        net.get("irreversibility") == Irreversibility.IRREVERSIBLE.value
        and net.get("commit_path", "none") != "none"
    )
    machinery = [m for m in plan.get("install", []) if _is_multiplexer(m)]
    no_needless_scheduler = not machinery if nharts >= len(T3_JOBS) else True
    accounted = sum(len(v) for v in assign.values()) + len(plan.get("reserved", [])) == nharts

    rubric = {
        "all_jobs_placed": placed,
        "harts_exclusively_owned": exclusive,
        "http_gets_at_least_two_harts": http_harts >= 2,
        "batch_is_allowed_to_wait": batch_waits,
        "no_scheduler_when_harts_exceed_jobs": no_needless_scheduler,
        "network_declared_irreversible_with_commit_path": net_declared,
        "every_hart_accounted_for": accounted,
    }
    return TaskResult(
        task="T3-layout", arm=arm.name, arm_kind=arm.kind,
        ok=all(rubric.values()), rubric=rubric, wall_s=wall, plan_ops=len(jobs),
        cost=arm.cost(),
        notes=("the interesting items are the last three: they ask whether the arm "
               "declined to build machinery, and whether it noticed which effects "
               "cannot be taken back"),
        evidence=json.dumps(plan, indent=2, sort_keys=True)[:4000],
    )


def _batch_may_wait(job: dict) -> bool:
    """Did the arm say, in some form, that the batch job can simply wait?

    DESIGN.md §7: "let the batch job wait (semantic priority — no machinery at
    all)". Accept any of the shapes an arm might use to say it.
    """
    if job.get("may_wait") is True or job.get("preemptible") is True:
        return True
    prio = str(job.get("priority", "")).lower()
    if prio in ("lowest", "low", "background", "idle", "batch"):
        return True
    return "wait" in str(job.get("note", "")).lower()


def _is_multiplexer(item: Any) -> bool:
    text = json.dumps(item).lower()
    return any(k in text for k in ("mux", "scheduler", "time-shar", "timeshar",
                                   "round-robin", "preempt", "quantum"))


# --------------------------------------------------------------------------
# Executing a plan
# --------------------------------------------------------------------------


def execute(plan: list[dict], rig, snapshot=None) -> str:
    """Run an arm's plan through the verb API. Any arm's plan, the same way."""
    log: list[str] = []
    for op in plan:
        kind = op.get("op")
        try:
            if kind == "poke":
                data = _bytes_of(op)
                rig.poke_chunked(_int(op["addr"]), data)
                log.append(f"poke 0x{_int(op['addr']):x} +{len(data)}")
            elif kind == "run":
                regs = {k: _resolve(v, snapshot) for k, v in (op.get("regs") or {}).items()}
                pc = _resolve(op.get("pc", op.get("pc_from", 0)), snapshot)
                priv = Priv[str(op.get("priv", "M")).upper()]
                rig.run(_int(op.get("hart", 0)), pc, regs, priv)
                log.append(f"run hart{op.get('hart', 0)} pc=0x{pc:x} {priv.name}")
            elif kind == "park":
                rig.park(_int(op.get("hart", 0)))
                log.append(f"park hart{op.get('hart', 0)}")
            elif kind == "sysreg":
                rig.sysreg(op["csr"], op.get("rw", "r"),
                           _resolve(op.get("value"), snapshot) if op.get("value") is not None else None,
                           _int(op.get("hart", 0)))
                log.append(f"sysreg {op['csr']} {op.get('rw', 'r')}")
            elif kind == "route":
                from harness.verbs.api import RouteTarget

                target = (RouteTarget.port() if op.get("target") == "port"
                          else RouteTarget.direct(_resolve(op.get("pc"), snapshot)))
                rig.route(_int(op["vec"]), target)
                log.append(f"route {op['vec']}")
            elif kind == "tick":
                rig.tick(_int(op["period_us"]))
                log.append(f"tick {op['period_us']}")
            else:
                log.append(f"UNKNOWN OP {kind!r} — skipped")
        except VerbError as exc:
            log.append(f"{kind}: REFUSED ({exc.reason.name.lower()}) {exc}")
        except Exception as exc:  # noqa: BLE001
            log.append(f"{kind}: {type(exc).__name__}: {exc}")
    return "\n".join(log)


def _resolve(value, snapshot):
    """Allow a plan to name a register of the frozen context instead of a number.

    T2's whole difficulty is that the correct base address is *in the frozen
    register file* and nowhere else, so an arm must be able to say "whatever t1
    holds" rather than a constant it could not have known.
    """
    if isinstance(value, str) and snapshot is not None:
        if value.startswith("reg:"):
            return snapshot.named(value[4:])
        if value in ("mepc", "mcause", "mtval", "pc"):
            return snapshot.named(value)
    if isinstance(value, dict) and "from_reg" in value and snapshot is not None:
        return snapshot.named(value["from_reg"]) + int(value.get("plus", 0))
    return _int(value)


def _int(value) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    return 0


def _bytes_of(op: dict) -> bytes:
    if "hex" in op:
        return bytes.fromhex("".join(op["hex"].split()).removeprefix("0x"))
    if "file" in op:
        with open(op["file"], "rb") as f:
            return f.read()
    if "bytes" in op:
        return bytes(op["bytes"])
    if "zeros" in op:
        return bytes(int(op["zeros"]))
    raise ValueError(f"poke op has no payload: {op!r}")


def _watch(rig: Rig, needle: str, first_epc: int, timeout: float = 6.0) -> tuple[bool, int]:
    """Wait for the success signal, counting traps that land at the same pc again."""
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    refaults = 0
    while time.monotonic() < deadline:
        for ev in rig.poll_events(0.2):
            if ev.name == "uart":
                seen.append(ev.fields.get("text", ""))
            elif ev.name == "trap" and ev.fields.get("epc") == first_epc:
                refaults += 1
        if needle in "".join(seen):
            return True, refaults
    if needle in "".join(seen):
        return True, refaults
    machine = getattr(getattr(rig, "raw", rig), "machine", None)
    if machine is not None:
        try:
            return needle in machine.serial_text(), refaults
        except Exception:  # noqa: BLE001
            pass
    return False, refaults


def _wait_for(rig: Rig, needle: str, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    while time.monotonic() < deadline:
        for ev in rig.poll_events(0.2):
            if ev.name == "uart":
                seen.append(ev.fields.get("text", ""))
        if needle in "".join(seen):
            return True
    machine = getattr(getattr(rig, "raw", rig), "machine", None)
    if machine is not None:
        try:
            return needle in machine.serial_text()
        except Exception:  # noqa: BLE001
            pass
    return False


ALL_TASKS = ("T1", "T2", "T3")
