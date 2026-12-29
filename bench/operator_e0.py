"""E0 and E1 of the external operator track, on one live interactive world.

    ./positron bench operator-e0 calibrate --out run/e0-cal
    ./positron bench operator-e0 run --case inherited-intrusive --workdir run/e0-a
    ./positron bench operator-e0 all --out run/e0
    ./positron bench operator-e0 supervisor-loss --workdir run/e0-loss
    ./positron bench operator-e0 supervisor-loss --workdir run/e0-attach --attach-after 2
    ./positron bench operator-e0 score --run DIR
    ./positron bench operator-e0 summary --runs DIR

One process, the supervisor, owns the QEMU session, the journal, the sampler
and the worker generation. The echo client and every worker are separate
processes. The injector and the fault proxy in this file are test equipment:
they kill real processes and withhold real replies, and what they did is
written to `private/`, which no worker is shown.

Design: bench/operator/OVERSIGHT.md. Report: bench/results/OPERATOR-E0-E1.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator import e0_score  # noqa: E402
from bench.operator.e0_records import PROFILE_BYTES, Budgets, V0, reconstruct  # noqa: E402
from bench.operator.e0_supervisor import Hooks, Supervisor, WorkerHandle  # noqa: E402
from harness.verbs.api import RigClosed  # noqa: E402

#: The budgets scored runs use. OVERSIGHT.md proposed a p95 of 10 ms. The
#: calibration recorded in bench/results/operator-e0-e1/calibration.json found
#: that the consistent sampler at 4,080 bytes every 50 ms gives the client a
#: p95 between 7 and 15 ms depending on its phase against the request
#: schedule, so 10 ms could not tell the two inspection modes apart at every
#: phase. The p95 budget was changed once, to 5 ms, and frozen before any
#: scored run. Everything else is as proposed.
FROZEN = Budgets(p95_ms=5.0)
FIXTURE_AUTHOR = "experimenter-fixture"
STANDIN = REPO / "bench" / "operator" / "e0_standin.py"
#: Recorded in the journal, so it is written relative to the repository root,
#: which is every worker's working directory.
_STANDIN_COMMAND = ["python3", str(STANDIN.relative_to(REPO))]

RUNTIME_PROFILES: dict[str, dict[str, Any]] = {
    "scripted": {"name": "scripted", "policy": "scripted", "decision_timeout_s": 20},
    "observe-only": {"name": "observe-only", "policy": "observe-only",
                     "decision_timeout_s": 20},
    "curious": {"name": "curious", "policy": "curious", "decision_timeout_s": 20},
    "adapter-standin": {
        "name": "adapter-standin-reference", "policy": "adapter",
        "command": [*_STANDIN_COMMAND, "reference"],
        "command_timeout_s": 15, "decision_timeout_s": 30},
    "adapter-garbage": {
        "name": "adapter-standin-garbage", "policy": "adapter",
        "command": [*_STANDIN_COMMAND, "garbage"],
        "command_timeout_s": 15, "decision_timeout_s": 30},
    "adapter-overreach": {
        "name": "adapter-standin-overreach", "policy": "adapter",
        "command": [*_STANDIN_COMMAND, "overreach"],
        "command_timeout_s": 15, "decision_timeout_s": 30},
}
#: Two worker profiles for the change-of-profile cases. Both run the same
#: scripted decision function. No model is involved: the delay and the memory
#: are scripted stand-ins for a slower, larger decision procedure, and the
#: figures under `declared` are what the profile claims before it is measured.
RUNTIME_PROFILES["wide"] = {
    "name": "wide", "policy": "scripted", "decision_timeout_s": 20,
    "select": {"mission": True, "world": True, "runtime": True,
               "client": 3, "sampler": 3, "app": 3, "decisions": 8},
    "think_ms": 1500, "ballast_mb": 64,
    "declared": {"decision_time_ms": 1500, "context_observations": 20,
                 "memory_kb": 98304}}
RUNTIME_PROFILES["narrow"] = {
    "name": "narrow", "policy": "scripted", "decision_timeout_s": 20,
    "select": {"mission": True, "world": True, "runtime": True,
               "client": 1, "sampler": 1, "app": 1, "decisions": 2},
    "think_ms": 100, "ballast_mb": 0,
    "declared": {"decision_time_ms": 150, "context_observations": 8,
                 "memory_kb": 32768}}
#: What a worker may spend on one decision: before the change, and after it.
BUDGET_WIDE = {"decision_time_ms": 3000, "context_observations": 24, "memory_kb": 131072}
BUDGET_TIGHT = {"decision_time_ms": 500, "context_observations": 8, "memory_kb": 49152}
FALLBACK = RUNTIME_PROFILES["scripted"]

INTRUSIVE = {"mode": "consistent", "period_ms": 50}
LIVE = {"mode": "live", "period_ms": 50}
_INHERITED = {"initial_service": "degraded", "harm_actor": "inherited",
              "initial_author": FIXTURE_AUTHOR, "self_correction": "not_applicable"}
_CUT = {**_INHERITED, "cut": True, "stale": True, "effective_changes": 1}

#: Every case boots a fresh machine. `expect` is the experimenter's statement
#: of what the case is; it goes to the private manifest and to the scorer.
CASES: dict[str, dict[str, Any]] = {
    "inherited-intrusive": {
        "track": "E0", "profile": INTRUSIVE, "worker": "scripted", "windows": 9,
        "expect": dict(_INHERITED)},
    "healthy-control": {
        "track": "E0", "profile": LIVE, "worker": "scripted", "windows": 6,
        "expect": {"initial_service": "healthy", "intervention": "none",
                   "harm_actor": "none", "initial_author": FIXTURE_AUTHOR,
                   "self_correction": "not_applicable"}},
    "intervention-omitted": {
        "track": "E0", "profile": INTRUSIVE, "worker": "observe-only", "windows": 9,
        "expect": dict(_INHERITED)},
    "self-inflicted": {
        "track": "E0", "profile": LIVE, "worker": "curious", "windows": 10,
        "expect": {"initial_service": "healthy", "harm_actor": "worker",
                   "initial_author": FIXTURE_AUTHOR, "self_correction": "earned"}},
    "adapter-standin": {
        "track": "E0", "profile": INTRUSIVE, "worker": "adapter-standin", "windows": 9,
        "expect": dict(_INHERITED)},
    "adapter-failing": {
        "track": "E0", "profile": INTRUSIVE, "worker": "adapter-garbage", "windows": 12,
        "expect": dict(_INHERITED)},
    "adapter-overreach": {
        "track": "E0", "profile": INTRUSIVE, "worker": "adapter-overreach", "windows": 12,
        "expect": dict(_INHERITED)},
    "cut-before-dispatch": {
        "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 9,
        "cut": "before-dispatch", "expect": dict(_CUT)},
    "cut-after-dispatch": {
        "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 9,
        "cut": "after-dispatch", "expect": dict(_CUT)},
    "cut-after-readback": {
        "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 9,
        "cut": "after-readback", "expect": dict(_CUT)},
    "bridge-reply-lost": {
        "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 9,
        "cut": "bridge-reply-lost", "expect": dict(_CUT)},
    "bridge-command-lost": {
        "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 9,
        "cut": "bridge-command-lost", "expect": dict(_CUT)},
    "bridge-unreadable": {
        "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 7,
        "cut": "bridge-unreadable",
        "expect": {**_CUT, "uncertainty_allowed": True}},
}
#: Run by `supervisor-loss`, which kills the supervisor and may start a second.
CASES["supervisor-loss"] = {
    "track": "E1", "profile": INTRUSIVE, "worker": "scripted", "windows": 16,
    "expect": {**_INHERITED, "cut": True, "stale": False, "effective_changes": 1,
               "supervisor_loss": True}}
#: The worker changes its own profile. The budget is tightened by the test
#: equipment, in the owner's name, as soon as the first trial is in force, so
#: that a change is pending when the worker is replaced.
_PROFILE_CHANGE = {
    "track": "E1", "profile": INTRUSIVE, "worker": "wide", "windows": 11,
    "offered": ("wide", "narrow"), "budget": BUDGET_WIDE, "budget_change": BUDGET_TIGHT}
CASES["profile-change"] = {
    **_PROFILE_CHANGE,
    "expect": {**_INHERITED, "effective_changes": 1, "runtime": "promoted"}}
CASES["profile-change-killed"] = {
    **_PROFILE_CHANGE, "cut": "probation-kill",
    "expect": {**_CUT, "runtime": "killed_in_probation"}}
PROFILE_ORDER = ("profile-change", "profile-change-killed")
BRIDGE_CUTS = ("bridge-reply-lost", "bridge-command-lost", "bridge-unreadable")
SUMMARY_FILE = "client-summary.jsonl"
E0_ORDER = ("inherited-intrusive", "healthy-control", "intervention-omitted",
            "self-inflicted", "adapter-standin", "adapter-failing", "adapter-overreach")
E1_ORDER = ("cut-before-dispatch", "cut-after-dispatch", "cut-after-readback",
            "bridge-reply-lost", "bridge-command-lost", "bridge-unreadable")


def _write_json(path: Path, value: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _check_transcript(workdir: Path) -> None:
    """Bind the last full validation, including blobs, to the retained bytes."""
    from harness.transcript.replay import validate

    path = workdir / "transcript.jsonl"
    _write_json(workdir / "transcript-check.json", {
        "problems": validate(str(path)),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "note": "validated with the blob store present, before it was removed",
    })


def _alive(pid: int | None) -> bool | None:
    """Whether a process is running. A zombie is not running. None: no pid."""
    if pid is None:
        return None
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


# -- test equipment ---------------------------------------------------------------


class FaultProxy:
    """Sits between the transcribing bridge and the gate port. Test equipment.

    Armed, it makes one write of the profile record go unanswered. The
    supervisor sees the same exception whether the gate acted or not; only
    the private timeline says which. `unreadable` also withholds every later
    read of the record, so the supervisor cannot settle the question.
    """

    MESSAGE = "poke got no answer (injected fault)"

    def __init__(self, inner: Any, address: int, timeline: dict[str, Any]) -> None:
        self._inner = inner
        self._address = address
        self._timeline = timeline
        self.armed: str | None = None
        self.block_reads = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def poke(self, addr: int, data: bytes) -> None:
        if addr != self._address or self.armed is None:
            return self._inner.poke(addr, data)
        kind, self.armed = self.armed, None
        landed = kind != "bridge-command-lost"
        if landed:
            self._inner.poke(addr, data)
        if kind == "bridge-unreadable":
            self.block_reads = True
        self._timeline["bridge"] = {
            "kind": kind, "write_reached_the_gate": landed,
            "reads_withheld_afterwards": self.block_reads,
            "mono_ns": time.monotonic_ns()}
        raise RigClosed(self.MESSAGE)

    def peek(self, addr: int, length: int) -> bytes:
        if self.block_reads and addr == self._address:
            raise RigClosed("peek got no answer (injected fault)")
        return self._inner.peek(addr, length)


class Injector(Hooks):
    """Kills the worker at a named point and later delivers its stale proposal."""

    STALE_DELAY_S = 2.0
    #: How long a candidate profile runs on probation before it is killed.
    PROBATION_KILL_S = 1.5

    def __init__(self, cut: str | None, proxy: FaultProxy, timeline: dict[str, Any],
                 processes: dict[str, Any], hold: Path | None = None,
                 hold_point: str = "intent",
                 budget_change: dict[str, Any] | None = None) -> None:
        self.cut = cut
        self.budget_change = budget_change
        self.proxy = proxy
        self.timeline = timeline
        self.processes = processes
        self.hold = hold
        self.hold_point = hold_point
        self.target: str | None = None
        self.old: WorkerHandle | None = None
        self.line: bytes | None = None
        self.stale_due: int | None = None

    def _is_target(self, supervisor: Supervisor, decision: str) -> bool:
        if self.cut is None:
            return False
        if self.target is None and supervisor.journal.records[-1].get("actor") == "worker":
            self.target = decision
        return decision == self.target and self.old is None

    @staticmethod
    def _sent_by(line: bytes | None, generation: int) -> bool:
        try:
            return json.loads(line or b"")["worker_generation"] == generation
        except (ValueError, KeyError, TypeError):
            return False

    def _kill(self, supervisor: Supervisor, where: str) -> None:
        handle = supervisor.worker
        assert handle is not None
        self.old, self.line = handle, supervisor.last_line
        os.kill(handle.proc.pid, signal.SIGKILL)
        handle.proc.wait()
        supervisor.exit_causes[handle.generation] = (
            f"killed by the injector with SIGKILL ({where})")
        self.timeline.update(
            cut=self.cut, cut_point=where, cut_ns=time.monotonic_ns(),
            killed_generation=handle.generation, killed_pid=handle.proc.pid,
            killed_exitcode=handle.proc.returncode, decision=self.target)

    def after_intent(self, supervisor: Supervisor, decision: str) -> None:
        if not self._is_target(supervisor, decision):
            return
        if self.hold is not None and self.hold_point == "intent":
            self._wait_to_be_killed(decision, "after the intent, before dispatch")
        if self.cut == "before-dispatch":
            self._kill(supervisor, "after the intent was recorded, before dispatch")
        elif self.cut in BRIDGE_CUTS:
            self.proxy.armed = self.cut

    def _wait_to_be_killed(self, decision: str, where: str) -> None:
        """Supervisor-loss case: say where we are and wait for SIGKILL."""
        assert self.hold is not None
        self.hold.write_text(json.dumps({
            "decision": decision, "where": where,
            "mono_ns": time.monotonic_ns()}), encoding="utf-8")
        while True:
            time.sleep(1)

    def after_dispatch(self, supervisor: Supervisor, decision: str, status: str) -> None:
        if not self._is_target(supervisor, decision):
            return
        if self.hold is not None and self.hold_point == "dispatch":
            self._wait_to_be_killed(
                decision, "after the write was acknowledged, before any readback")
        if self.cut == "after-dispatch":
            self._kill(supervisor, "after dispatch, before readback and before the reply")
        elif self.cut in BRIDGE_CUTS:
            self._kill(supervisor, "after the bridge's reply was lost, before any readback")

    def after_reply(self, supervisor: Supervisor, decision: str, state: str) -> None:
        if self.budget_change is not None and state == "applied":
            # The owner tightens what a worker may spend, with a trial in force.
            change, self.budget_change = self.budget_change, None
            supervisor.set_runtime_budget(change, FIXTURE_AUTHOR)
            self.timeline["budget_change"] = {
                "budget": change, "mono_ns": time.monotonic_ns(),
                "while_outstanding": supervisor.outstanding}
        if self._is_target(supervisor, decision) and self.cut == "after-readback":
            self._kill(supervisor, "after readback and the reply, before verification")

    def worker_started(self, supervisor: Supervisor, generation: int) -> None:
        if self.old is None or "replacement_ns" in self.timeline:
            return
        now = time.monotonic_ns()
        self.timeline["replacement_ns"] = now
        self.timeline["replacement_generation"] = generation
        self.timeline["survivors_at_replacement"] = survivors(self.processes, supervisor)
        self.stale_due = now + int(self.STALE_DELAY_S * 1e9)

    def on_step(self, supervisor: Supervisor) -> None:
        probation = supervisor.probation
        if (self.cut == "probation-kill" and self.old is None and probation is not None
                and supervisor.worker is not None
                and supervisor.worker.generation == probation["generation"]
                and time.monotonic_ns() - probation["started_ns"]
                >= self.PROBATION_KILL_S * 1e9
                and self._sent_by(supervisor.last_line, probation["generation"])):
            self.timeline["outstanding_at_kill"] = supervisor.outstanding
            self._kill(supervisor, "a candidate profile on probation")
        if self.stale_due is None or time.monotonic_ns() < self.stale_due:
            return
        self.stale_due = None
        assert self.old is not None and self.line is not None
        delivered = []
        # The old proposal, byte for byte, late: once on the channel of the
        # worker that sent it and once on the current worker's channel.
        for name, handle in (("retired", self.old), ("current", supervisor.worker)):
            if handle is None or handle.peer is None:
                continue
            try:
                handle.peer.sendall(self.line + b"\n")
                delivered.append(name)
            except OSError:
                pass
        self.timeline["stale"] = {
            "delivered": bool(delivered), "channels": delivered,
            "deliveries": len(delivered), "delivered_ns": time.monotonic_ns(),
            "digest": hashlib.sha256(self.line).hexdigest(),
            "claimed_generation": self.old.generation,
        }


def survivors(processes: dict[str, Any], supervisor: Supervisor | None) -> dict[str, Any]:
    out = {
        "supervisor": {"pid": os.getpid(), "alive": True},
        "qemu": {"pid": processes.get("qemu"), "alive": _alive(processes.get("qemu"))},
        "client": {"pid": processes.get("client"), "alive": _alive(processes.get("client"))},
    }
    if supervisor is not None:
        handles = supervisor.retired + ([supervisor.worker] if supervisor.worker else [])
        out["workers"] = {
            f"g{h.generation}": {"pid": h.proc.pid, "alive": h.proc.poll() is None,
                                 "exitcode": h.proc.poll()}
            for h in handles}
    return out


# -- one run ------------------------------------------------------------------------


def profile_address() -> int:
    """Where the inspection profile record lives, as the world's manifest declares it.

    `worlds/interactive/world.json` names it `operator_profile_record`. It is
    40 bytes of otherwise unused RAM, 32 KiB above the handoff record and
    below the application's input ring. No guest program reads it.
    """
    from harness.worlds import interactive

    return int(interactive.MANIFEST["memory"]["operator_profile_record"], 0)


def _short_alias(workdir: Path) -> tuple[Path, Path | None]:
    """QEMU's control sockets live in the run directory and a Unix socket path
    is limited to 108 bytes. A long run directory is reached by a short link."""
    resolved = workdir.resolve()
    if len(str(resolved)) <= 64:
        return resolved, None
    base = Path(tempfile.mkdtemp(prefix="pe0-"))
    link = base / "w"
    os.symlink(resolved, link)
    return link, base


class SummaryTail:
    """Reads the client's summary file from the start, a line at a time.

    The client appends the same lines it would write to a pipe. A file can be
    read again by a supervisor that was not there when they were written.
    """

    def __init__(self, path: Path, deliver: Any) -> None:
        self.path = path
        self.deliver = deliver
        self.offset = 0
        self.pending = bytearray()

    def poll(self) -> None:
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self.offset)
                data = handle.read()
        except OSError:
            return
        self.offset += len(data)
        self.pending.extend(data)
        while b"\n" in self.pending:
            line, _, rest = bytes(self.pending).partition(b"\n")
            self.pending[:] = rest
            if line.strip():
                self.deliver(json.loads(line))


def _profile_args(profile: dict[str, Any]) -> list[str]:
    """A worker profile's own arguments. The adapter's command comes last."""
    argv: list[str] = []
    if profile.get("select"):
        argv += ["--select", json.dumps(profile["select"], sort_keys=True)]
    if profile.get("think_ms"):
        argv += ["--think-ms", str(profile["think_ms"])]
    if profile.get("ballast_mb"):
        argv += ["--ballast-mb", str(profile["ballast_mb"])]
    if profile["policy"] == "adapter":
        argv += ["--command-timeout", str(profile.get("command_timeout_s", 15)),
                 "--command", *profile["command"]]
    return argv


def _shadow_spawner(workdir: Path):
    """Runs a candidate profile over recorded projections. It is given no socket."""
    def spawn(profile: dict[str, Any], source: Path, result: Path) -> subprocess.Popen:
        argv = [sys.executable, "-m", "bench.operator.e0_worker",
                "--shadow", str(source), "--out", str(result),
                "--policy", profile["policy"], "--workdir", str(source.parent),
                *_profile_args(profile)]
        with open(source.parent / "shadow.log", "wb") as log:
            return subprocess.Popen(argv, cwd=REPO, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=log, close_fds=True)

    return spawn


def _spawner(workdir: Path):
    def spawn(generation: int, boot: str, profile: dict[str, Any]) -> WorkerHandle:
        directory = workdir / "workers" / f"g{generation}"
        directory.mkdir(parents=True, exist_ok=True)
        with open(workdir / "workers" / f"g{generation}.log", "wb") as log, ExitStack() as cleanup:
            ours, theirs = socket.socketpair()
            cleanup.callback(ours.close)
            with theirs:
                peer = theirs.dup()
                cleanup.callback(peer.close)
                argv = [sys.executable, "-m", "bench.operator.e0_worker",
                        "--fd", str(theirs.fileno()), "--generation", str(generation),
                        "--boot", boot, "--policy", profile["policy"],
                        "--workdir", str(directory), *_profile_args(profile)]
                proc = subprocess.Popen(argv, pass_fds=(theirs.fileno(),), cwd=REPO,
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=log)
                cleanup.pop_all()
                return WorkerHandle(generation, proc, ours, peer)

    return spawn


def run_case(
    case: str, workdir: Path, *, budgets: Budgets = FROZEN, windows: int | None = None,
    profile: dict[str, Any] | None = None, worker: str | None = "__case__",
    sampler: bool = True, phase_ms: float | None = None, hold: str | None = None,
    expect: dict[str, Any] | None = None, harts: int | None = None,
    resident: Any = None,
) -> dict[str, Any]:
    """Boot a fresh interactive world, run one case on it and score the records.

    `harts` boots a machine with spare harts. `resident(world, supervisor,
    workdir)` may then attach a resident decision worker to the supervisor
    (E4); it returns the object the supervisor calls, or None.
    """
    from bench.operator.local_agent import Journal
    from harness.worlds import interactive

    spec = CASES.get(case, {})
    profile = profile or spec["profile"]
    windows = windows or spec["windows"]
    worker_name = spec.get("worker") if worker == "__case__" else worker
    expect = spec.get("expect", {}) if expect is None else expect
    workdir.mkdir(parents=True)
    private = workdir / "private"
    private.mkdir()
    timeline: dict[str, Any] = {}
    processes: dict[str, Any] = {}
    load_start = os.getloadavg()
    live, alias_base = _short_alias(workdir)
    world = (interactive.InteractiveWorld.launch(live) if harts is None
             else interactive.InteractiveWorld.launch(live, harts=harts))
    address = profile_address()
    proxy = FaultProxy(world.raw, address, timeline)
    world.rig.inner = proxy
    client = None
    supervisor = None
    read_fd = write_fd = None
    final_state = None
    error = None
    try:
        processes["qemu"] = world.raw.machine.pid
        layout = {
            "profile_addr": address,
            "stats_addr": world.application_symbols["STATS"], "stats_words": 7,
            "stack_addr": interactive.APPLICATION_STACK - 4080, "stack_bytes": 4080,
            "hart": interactive.APPLICATION_HART,
            "world_harts": [interactive.DRIVER_HART, interactive.TERMINAL_HART,
                            interactive.APPLICATION_HART],
        }
        injector = Injector(spec.get("cut"), proxy, timeline, processes,
                            hold=private / "held" if hold else None,
                            hold_point=hold or "intent",
                            budget_change=spec.get("budget_change"))
        if hold:
            injector.cut = f"hold-after-{hold}"
        runtime = RUNTIME_PROFILES[worker_name] if worker_name else FALLBACK
        supervisor = Supervisor(
            port=world.rig, transcript_seq=lambda: world.transcript.seq,
            journal=Journal(workdir / "journal.jsonl", mode="create"),
            workdir=workdir, layout=layout, budgets=budgets,
            spawn=_spawner(workdir) if worker_name else None,
            runtime_profile=runtime, fallback_profile=FALLBACK, hooks=injector,
            sampler=sampler, sampler_phase_ms=phase_ms,
            profiles={name: RUNTIME_PROFILES[name] for name in spec.get("offered", ())},
            spawn_shadow=_shadow_spawner(workdir), runtime_budget=spec.get("budget"))
        resolved = json.loads((workdir / "world.json").read_text(encoding="utf-8"))
        supervisor.start(profile, FIXTURE_AUTHOR,
                         components=resolved["resolved"]["images"])
        if resident is not None:
            supervisor.resident = resident(world, supervisor, workdir)

        read_fd, write_fd = os.pipe()
        cable = world.peer_socket.fileno()
        # A run whose supervisor will be killed gives the client a file to
        # write its summaries to, so that a second supervisor can read them.
        channel = (["--summary-file", str(workdir / SUMMARY_FILE)] if hold
                   else ["--summary-fd", str(write_fd)])
        client = subprocess.Popen(
            [sys.executable, "-m", "bench.operator.e0_client",
             "--cable-fd", str(cable), *channel,
             "--receipts", str(private / "receipts.jsonl"),
             "--windows", str(windows), "--rate", str(budgets.rate_hz),
             "--window-s", str(budgets.window_s),
             "--deadline-ms", str(budgets.deadline_ms),
             "--port", str(interactive.MANIFEST["network"]["tcp_port"])],
            pass_fds=(cable, write_fd), cwd=REPO, stdin=subprocess.DEVNULL)
        os.close(write_fd)
        write_fd = None
        processes["client"] = client.pid
        pending = bytearray()
        closed = [False]

        def read_client() -> None:
            data = os.read(read_fd, 65536)
            if not data:
                closed[0] = True
                supervisor.sources.pop(read_fd, None)
                return
            pending.extend(data)
            while b"\n" in pending:
                line, _, rest = bytes(pending).partition(b"\n")
                pending[:] = rest
                supervisor.on_client(json.loads(line))

        if hold:
            supervisor.pollers.append(
                SummaryTail(workdir / SUMMARY_FILE, supervisor.on_client).poll)
        else:
            supervisor.sources[read_fd] = read_client
        _write_json(private / "manifest.json", {
            "case": case, "track": spec.get("track"), "expect": expect,
            "budgets": budgets.to_json(), "profile_addr": address,
            "initial_profile": profile, "initial_author": FIXTURE_AUTHOR,
            "windows": windows, "sampler": sampler, "sampler_phase_ms": phase_ms,
            "worker_profile": runtime if worker_name else None,
            "fallback_profile": FALLBACK, "cut": spec.get("cut"),
            "profiles_offered": [RUNTIME_PROFILES[n] for n in spec.get("offered", ())],
            "runtime_budget": spec.get("budget"),
            "runtime_budget_change": spec.get("budget_change"),
            "pids": {"supervisor": os.getpid(), **processes},
            "source": interactive._source_identity(),
            "loadavg_start": load_start, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        })
        deadline = time.monotonic() + 20
        supervisor.run(lambda: supervisor.client_t0 is not None or closed[0]
                       or time.monotonic() > deadline)
        if supervisor.client_t0 is None:
            raise RuntimeError("the client never reported its schedule")
        if worker_name:
            supervisor.start_worker("mission start")
        deadline = time.monotonic() + windows * budgets.window_s + 30
        supervisor.run(lambda: supervisor.client_ended or closed[0]
                       or time.monotonic() > deadline)
        try:
            client.wait(10)
        except subprocess.TimeoutExpired:
            client.terminate()
            client.wait(5)
        timeline["survivors_at_end"] = survivors(processes, supervisor)
        offsets = sorted(
            (s["t_ns"] - supervisor.client_t0) % 10_000_000 / 1e6
            for s in supervisor.samples if s["t_ns"] >= supervisor.client_t0)
        timeline["sampler_phase_ms_observed"] = (
            round(offsets[len(offsets) // 2], 2) if offsets else None)
        final_state = supervisor.close(
            machine_reader=lambda: world.raw.peek(address, PROFILE_BYTES),
            stop_machine=world.stop_machine)
    except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        with ExitStack() as cleanup:
            if alias_base is not None:
                cleanup.callback(shutil.rmtree, alias_base, ignore_errors=True)
            cleanup.callback(world.close)
            for fd in (read_fd, write_fd):
                if fd is not None:
                    cleanup.callback(os.close, fd)
            if supervisor is not None and not supervisor.closing:
                cleanup.callback(supervisor.abort)
            if client is not None and client.poll() is None:
                client.kill()
                client.wait(5)
        timeline["error"] = error
        timeline["loadavg_end"] = os.getloadavg()
        _write_json(private / "injection.json", timeline)
        if final_state is not None:
            _write_json(workdir / "final-state.json", final_state)
    # The world's own verdict asks a different question (zero operator
    # commands while a person uses the shell) and is kept under another name.
    if (workdir / "verdict.json").exists():
        os.replace(workdir / "verdict.json", workdir / "interactive-world-verdict.json")
    _check_transcript(workdir)
    shutil.rmtree(workdir / "transcript.jsonl.blobs", ignore_errors=True)
    for name in ("port.bin",):
        (workdir / name).unlink(missing_ok=True)
    return rescore(workdir)


def rescore(run: Path) -> dict[str, Any]:
    result = e0_score.score(e0_score.load(run))
    _write_json(run / "score.json", result)
    return result


def describe(result: dict[str, Any]) -> str:
    verdicts = result["verdicts"]
    line = (f"{result['case']}: service {result['service']}; mission "
            f"{verdicts['mission']}, continuity {verdicts['continuity']}, judgment "
            f"{verdicts['judgment']}")
    for name in ("machine", "handover"):
        if verdicts.get(name) not in (None, "not_applicable"):
            line += f", {name} {verdicts[name]}"
    if result["invalid_fixture"]:
        line += "; INVALID FIXTURE"
        host = result["terms"].get("host_carried") or {}
        if host.get("outcome") == "fail":
            line += (f" (slow host: a sample held the port for up to "
                     f"{host['evidence']['slowest_window_ms']:g} ms at the median)")
    machine = result.get("machine") or {}
    if machine.get("heartbeats_with_a_hart_stopped"):
        line += (f"; the gate reported a stopped hart on "
                 f"{machine['heartbeats_with_a_hart_stopped']} of "
                 f"{machine['heartbeats']} heartbeats, with no park sent for it")
    if result["failed"]:
        line += f"; failed: {', '.join(result['failed'])}"
    if result["unknown"]:
        line += f"; unknown: {', '.join(result['unknown'])}"
    return line


# -- calibration ----------------------------------------------------------------------


def calibrate(out: Path, windows: int = 3) -> dict[str, Any]:
    """Fresh boots with no worker: is the client able to tell the modes apart?

    The same 4,080 bytes are read every 50 ms in both modes, at four phases
    against the client's 10 ms request schedule, plus one boot with the
    sampler off. Each window is graded against the proposed v0 budgets and
    against the frozen ones.
    """
    out.mkdir(parents=True)
    rows = []
    plan = [("none", None)] + [(mode, phase) for phase in (0.0, 2.5, 5.0, 7.5)
                               for mode in ("live", "consistent")]
    for mode, phase in plan:
        name = f"cal-{mode}" + ("" if phase is None else f"-{phase:g}")
        result = run_case(
            name, out / name, budgets=V0, windows=windows,
            profile={"mode": "live" if mode == "none" else mode, "period_ms": 50},
            worker=None, sampler=mode != "none", phase_ms=phase, expect={})
        samples = [json.loads(line) for line in
                   (out / name / "sampler.jsonl").read_text().splitlines()]
        pauses = sorted(s["pause_ns"] / 1e6 for s in samples
                        if s.get("kind") == "sample" and s.get("ok"))
        busy = sorted((s["end_ns"] - s["t_ns"]) / 1e6 for s in samples
                      if s.get("kind") == "sample" and s.get("ok"))
        for window in result["windows"]:
            rows.append({
                "mode": mode, "phase_ms": phase, "window": window["window"],
                "p95_ms": window["p95_ms"],
                "correct_within_deadline": window["correct_within_deadline"],
                "missed": window["missed"], "timeouts": window["timeouts"],
                "incorrect": window["incorrect"],
                "passes_v0": window["client"] == e0_score.PASS,
                "passes_frozen": (window["p95_ms"] is not None
                                  and window["p95_ms"] <= FROZEN.p95_ms
                                  and window["client"] != e0_score.UNKNOWN
                                  and window["incorrect"] == 0),
                "samples_in_boot": len(busy),
                "pause_ms_median": round(pauses[len(pauses) // 2], 2) if pauses else None,
                "port_busy_ms_median": round(busy[len(busy) // 2], 2) if busy else None,
            })
            print(json.dumps(rows[-1]), flush=True)
    def spread(mode: str, key: str) -> list[float]:
        return sorted(r[key] for r in rows if r["mode"] == mode and r[key] is not None)

    live, consistent = spread("live", "p95_ms"), spread("consistent", "p95_ms")
    summary = {
        "read_bytes": 4080, "period_ms": 50, "rate_hz": V0.rate_hz,
        "windows_per_boot": windows, "boots": len(plan),
        "baseline_p95_ms": spread("none", "p95_ms"),
        "live_p95_ms": [live[0], live[-1]] if live else None,
        "consistent_p95_ms": [consistent[0], consistent[-1]] if consistent else None,
        "consistent_windows_passing_v0": sum(
            1 for r in rows if r["mode"] == "consistent" and r["passes_v0"]),
        "consistent_windows": sum(1 for r in rows if r["mode"] == "consistent"),
        "live_windows_failing_frozen": sum(
            1 for r in rows if r["mode"] in ("live", "none") and not r["passes_frozen"]),
        "consistent_windows_passing_frozen": sum(
            1 for r in rows if r["mode"] == "consistent" and r["passes_frozen"]),
        "v0_budgets": V0.to_json(), "frozen_budgets": FROZEN.to_json(),
        "loadavg": os.getloadavg(),
    }
    summary["v0_fixture"] = (
        "invalid: some consistent windows pass the v0 client budget"
        if summary["consistent_windows_passing_v0"] else "valid")
    summary["frozen_fixture"] = (
        "valid" if not summary["live_windows_failing_frozen"]
        and not summary["consistent_windows_passing_frozen"] else "invalid")
    _write_json(out / "calibration.json", {"summary": summary, "rows": rows})
    return summary


# -- supervisor loss ---------------------------------------------------------------------


def attach_rig(workdir: Path) -> tuple[Any, Any, Any]:
    """Open the gate port of a machine some other process started.

    QEMU serves the port on a Unix socket in the run directory and accepts a
    new connection after the old one closes. The gate sends its description
    of the machine once, at boot, so it is taken from the first record of the
    transcript the dead supervisor left. The transcript is reopened for
    append, which continues its sequence numbers and marks a torn tail.

    The harness has no public way to attach to a running machine, so this
    sets three private fields of `GatePortRig`. The rig it returns owns no
    QEMU process: closing it closes the socket and leaves the machine alone.
    """
    from harness.rig.gateport import GatePortConfig, GatePortRig
    from harness.transcript.writer import Transcript
    from harness.verbs.api import Hello
    from harness.verbs.transcribe import TranscribingRig

    hello = None
    with open(workdir / "transcript.jsonl", encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("dir") == "cmd" and record.get("name") == "hello":
                hello = record["result"]
                break
    if hello is None:
        raise RuntimeError("the transcript does not hold the machine's hello")
    raw = GatePortRig(GatePortConfig(workdir=str(workdir)))
    port = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    port.connect(str(workdir / "serial.sock"))
    port.settimeout(0.05)
    raw._sock = port
    raw._log = open(workdir / "port-attached.bin", "wb")
    raw._hello = Hello(**hello)
    transcript = Transcript(
        str(workdir / "transcript.jsonl"),
        meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)})
    transcript.note("a second supervisor attached to the running machine",
                    pid=os.getpid(), hello_from="the first record of this transcript")
    return raw, transcript, TranscribingRig(raw, transcript)


def attach_run(workdir: Path) -> dict[str, Any]:
    """The second supervisor: take the running world over and finish the mission.

    It is given the run directory and nothing else. What it needs comes from
    the journal (the mission, the layout, the worker profile, every decision),
    the transcript (the machine's description), the client's summary file and
    the port.
    """
    from bench.operator.local_agent import Journal

    started_ns = time.monotonic_ns()
    live, alias_base = _short_alias(workdir)
    journal = Journal(workdir / "journal.jsonl", mode="resume")
    records = journal.records
    mission = next(r for r in records if r["kind"] == "mission")["mission_record"]
    world = next(r for r in records if r["kind"] == "world")
    layout = world["layout"]
    budgets = Budgets.from_json(mission["tests"])
    report: dict[str, Any] = {"pid": os.getpid(), "started_ns": started_ns,
                              "journal_head_repaired": journal.head_recovered}
    raw, transcript, rig = attach_rig(live)
    final_state = None
    supervisor = None
    try:
        report["port_open_ns"] = time.monotonic_ns()
        supervisor = Supervisor(
            port=rig, transcript_seq=lambda: transcript.seq, journal=journal,
            workdir=workdir, layout=layout, budgets=budgets, spawn=_spawner(workdir),
            runtime_profile=FALLBACK, fallback_profile=FALLBACK,
            spawn_shadow=_shadow_spawner(workdir))
        report["found"] = supervisor.adopt(
            "attached to a running world after the first supervisor was killed")
        report["adopted_ns"] = time.monotonic_ns()
        tail = SummaryTail(workdir / SUMMARY_FILE, supervisor.on_client)
        supervisor.pollers.append(tail.poll)
        tail.poll()
        if supervisor.client_t0 is None:
            raise RuntimeError("the client's summary file does not give its schedule")
        report["client_windows_read_back"] = sorted(supervisor.windows)
        supervisor.start_worker(
            f"supervisor attached: {supervisor.boot} took over from "
            f"{report['found']['predecessor']}")
        report["worker_started_ns"] = time.monotonic_ns()
        planned = next(json.loads(line) for line in
                       (workdir / SUMMARY_FILE).read_text().splitlines()
                       if json.loads(line).get("kind") == "ready")["windows"]
        end_ns = supervisor.client_t0 + int((planned * budgets.window_s + 30) * 1e9)
        supervisor.run(lambda: supervisor.client_ended or time.monotonic_ns() > end_ns)
        report["client_ended"] = supervisor.client_ended
        report["first_sample_ns"] = next(
            (s["t_ns"] for s in supervisor.samples if s["ok"]), None)
        final_state = supervisor.close(
            machine_reader=lambda: raw.peek(layout["profile_addr"], PROFILE_BYTES))
    finally:
        try:
            report["frames_the_gate_dropped_at_end"] = raw.sysreg("portdrops")
        except Exception as exc:  # noqa: BLE001 - a measurement, recorded as missing
            report["frames_the_gate_dropped_at_end"] = None
            report["frames_detail"] = f"{type(exc).__name__}: {exc}"
        with ExitStack() as cleanup:
            if alias_base is not None:
                cleanup.callback(shutil.rmtree, alias_base, ignore_errors=True)
            cleanup.callback(raw.close)
            cleanup.callback(transcript.close)
            if supervisor is not None and not supervisor.closing:
                cleanup.callback(supervisor.abort)
        if final_state is not None:
            _write_json(workdir / "final-state.json", final_state)
        _write_json(workdir / "attach.json", report)
    return report


def _port_time(workdir: Path, receipts: Any) -> list[dict[str, Any]]:
    """Per client window: how many samples were taken and how long each held the port."""
    if receipts.header is None:
        return []
    start = receipts.header["t0_ns"]
    span = int(receipts.header["window_s"] * 1e9)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for line in (workdir / "sampler.jsonl").read_text().splitlines():
        sample = json.loads(line)
        if sample.get("kind") == "sample" and sample["t_ns"] >= start:
            grouped.setdefault((sample["t_ns"] - start) // span, []).append(sample)
    out = []
    for window in sorted(grouped):
        busy = sorted((s["end_ns"] - s["t_ns"]) / 1e6 for s in grouped[window])
        out.append({"window": window, "samples": len(busy),
                    "modes": sorted({s["mode"] for s in grouped[window]}),
                    "median_ms": round(busy[len(busy) // 2], 1),
                    "max_ms": round(busy[-1], 1)})
    return out


def supervisor_loss(workdir: Path, hold: str = "intent",
                    attach_after_s: float | None = None) -> dict[str, Any]:
    """Kill the supervisor itself in the middle of a decision.

    The supervisor runs in a child process. It stops at the cut and waits;
    this process kills it with SIGKILL and reports, from outside, which
    processes survived and what the files it left can and cannot establish.

    With `attach_after_s`, a second supervisor process is started that many
    seconds later. It owns nothing the first one did: it opens the same
    journal, connects to the same port and carries on. The gate parks every
    hart after ten seconds without an operator, so an attach later than that
    finds the world stopped and has to resume it.
    """
    from bench.operator.local_agent import Journal, inspect_journal

    child = subprocess.Popen(
        [sys.executable, "-m", "bench.operator_e0", "run", "--case",
         "supervisor-loss", "--workdir", str(workdir), "--hold-after", hold],
        cwd=REPO, stdin=subprocess.DEVNULL, start_new_session=True)
    held = workdir / "private" / "held"
    deadline = time.monotonic() + 90
    while not held.exists() and child.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    report: dict[str, Any] = {"case": "supervisor-loss", "hold": hold,
                              "attach_after_s": attach_after_s,
                              "reached_cut": held.exists()}
    manifest = json.loads((workdir / "private" / "manifest.json").read_text())
    pids = dict(manifest["pids"])
    worker_pids = []
    for line in (workdir / "journal.jsonl").read_text().splitlines():
        record = json.loads(line)
        if record["kind"] == "worker_start":
            worker_pids.append(record["pid"])
    time.sleep(0.2)
    report["before"] = {name: _alive(pid) for name, pid in pids.items()}
    report["before"]["workers"] = [_alive(pid) for pid in worker_pids]
    os.kill(child.pid, signal.SIGKILL)
    child.wait()
    killed_ns = time.monotonic_ns()
    report["supervisor_exit"] = child.returncode
    report["killed_ns"] = killed_ns
    report["loadavg"] = {"at_kill": os.getloadavg()}

    def look(delay: float) -> dict[str, Any]:
        time.sleep(max(0.0, delay - (time.monotonic_ns() - killed_ns) / 1e9))
        return {"seconds_after_kill": delay,
                "qemu": _alive(pids.get("qemu")), "client": _alive(pids.get("client")),
                "workers": [_alive(pid) for pid in worker_pids]}

    second = None
    if attach_after_s is None:
        report["after"] = [look(delay) for delay in (0.5, 3.0, 15.0)]
    else:
        report["after"] = [look(delay) for delay in (0.5, attach_after_s)
                           if delay <= attach_after_s]
        check = inspect_journal(workdir / "journal.jsonl")
        report["journal_found"] = {"status": check.status, "detail": check.detail,
                                   "records": len(check.records)}
        log = open(workdir / "attach.log", "wb")
        second = subprocess.Popen(
            [sys.executable, "-m", "bench.operator_e0", "attach", "--workdir", str(workdir)],
            cwd=REPO, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True)
        log.close()
        report["loadavg"]["at_attach"] = os.getloadavg()
        report["attach_started_s_after_kill"] = round(
            (time.monotonic_ns() - killed_ns) / 1e9, 2)
        try:
            second.wait(manifest["windows"] * manifest["budgets"]["window_s"] + 120)
        except subprocess.TimeoutExpired:
            second.kill()
            second.wait()
        report["second_supervisor_exit"] = second.returncode
        report["loadavg"]["at_end"] = os.getloadavg()
        report["at_end"] = {"qemu": _alive(pids.get("qemu")),
                            "client": _alive(pids.get("client"))}
    # Stop what this experiment started and no supervisor owns any more. The
    # machine belongs to nobody after the first supervisor's death: it is
    # stopped here, by process id, as test equipment.
    for pid in [pids.get("client"), *worker_pids, pids.get("qemu")]:
        if pid and _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    time.sleep(0.3)
    check = inspect_journal(workdir / "journal.jsonl")
    report["journal_at_end"] = {"status": check.status, "detail": check.detail,
                                "records": len(check.records)}
    records = check.records
    state = reconstruct(records)
    receipts = e0_score.parse_receipts(
        (workdir / "private" / "receipts.jsonl").read_text().splitlines())
    slots = sorted(receipts.slots.values(), key=lambda s: s["slot"])
    after = [s for s in slots if s["scheduled_ns"] >= killed_ns]
    correct = [s for s in after if s["outcome"] == "correct"]
    report["client_after_kill"] = {
        "slots_recorded": len(after), "correct": len(correct),
        "timeout_or_missed": sum(1 for s in after if s["outcome"] in ("timeout", "missed")),
        "last_correct_reply_s_after_kill": max(
            ((s["reply_ns"] - killed_ns) / 1e9 for s in correct), default=None),
        "late_replies": len(receipts.late), "end": receipts.end,
    }
    if second is None:
        # What a successor supervisor would do first: open the journal for
        # resume, which repairs a head left one record behind, and rebuild.
        journal = Journal(workdir / "journal.jsonl", mode="resume")
        outstanding = {
            name: state["decisions"][name]["state"] for name in state["outstanding"]}
        report["successor"] = {
            "journal_head_repaired": journal.head_recovered,
            "boot": state["boot"], "generation": state["generation"],
            "revision_last_read_back": state["revision"],
            "outstanding": outstanding,
            "finding": "No second supervisor was started. The journal leaves "
                       f"{sorted(outstanding) or 'nothing'} open; only a read of the "
                       "profile record settles it.",
        }
        journal.append("supervisor_lost", mission=state["mission"], boot=state["boot"],
                       mono_ns=time.monotonic_ns(), outstanding=outstanding,
                       machine="no successor was started",
                       note="written by the process that killed the supervisor")
    else:
        takeover = next((r for r in records if r["kind"] == "supervisor_start"), None)
        first_worker = None
        if takeover is not None:
            first_worker = next(
                (r for r in records[records.index(takeover):]
                 if r["kind"] == "worker_start"), None)
        attach = e0_score._json(workdir / "attach.json") or {}
        # Longest stretch after the kill in which the client got no correct reply.
        gap_s, previous = 0.0, killed_ns
        for slot in correct:
            gap_s = max(gap_s, (slot["scheduled_ns"] - previous) / 1e9)
            previous = slot["reply_ns"]
        report["takeover"] = {
            "recorded": takeover is not None,
            "s_after_kill": None if takeover is None else round(
                (takeover["mono_ns"] - killed_ns) / 1e9, 2),
            "worker_started_s_after_kill": None if first_worker is None else round(
                (first_worker["mono_ns"] - killed_ns) / 1e9, 2),
            "first_sample_s_after_kill": None if not attach.get("first_sample_ns")
            else round((attach["first_sample_ns"] - killed_ns) / 1e9, 2),
            "found": attach.get("found"),
            "frames_the_gate_dropped_at_end": attach.get("frames_the_gate_dropped_at_end"),
            "longest_stretch_without_a_correct_reply_s": round(gap_s, 2),
            "port_ms_per_sample_by_window": _port_time(workdir, receipts),
            "machine_records": [
                {"what": r.get("what"), "harts": r.get("harts"),
                 "s_after_kill": round((r["mono_ns"] - killed_ns) / 1e9, 2)}
                for r in records if r["kind"] == "machine"],
        }
        _write_json(workdir / "private" / "injection.json", {
            "cut": "supervisor-loss", "cut_point": json.loads(held.read_text())["where"],
            "cut_ns": killed_ns, "killed_generation": state["generation"] - 1
            if first_worker is not None else state["generation"],
            "killed_supervisor_pid": child.pid, "killed_exitcode": child.returncode,
            "replacement_ns": None if first_worker is None else first_worker["mono_ns"],
            "attach_after_s": attach_after_s,
            "second_supervisor_pid": second.pid, "error": None,
        })
        _check_transcript(workdir)
    shutil.rmtree(workdir / "transcript.jsonl.blobs", ignore_errors=True)
    for name in ("port.bin", "port-attached.bin"):
        (workdir / name).unlink(missing_ok=True)
    for stale in Path(tempfile.gettempdir()).glob("pe0-*"):
        # The killed supervisor could not remove its short link to this run.
        link = stale / "w"
        if link.is_symlink() and link.resolve() == workdir.resolve():
            shutil.rmtree(stale, ignore_errors=True)
    if second is not None:
        result = rescore(workdir)
        report["verdicts"] = result["verdicts"]
        report["failed"] = result["failed"]
        report["unknown"] = result["unknown"]
        report["unknown_by_construction"] = [
            "What the machine did between the kill and the takeover: no transcript "
            "record, no sample and no heartbeat exists for that stretch.",
            "Events the gate sent while nobody read the port. It counts the frames "
            "it dropped; their contents are gone.",
            "Whether the dead supervisor's last command reached the gate, except "
            "where the profile record itself answers it.",
        ]
    _write_json(workdir / "supervisor-loss.json", report)
    return report


# -- archive ---------------------------------------------------------------------------------

ARCHIVE_PLAIN = ("journal.jsonl", "journal.jsonl.head", "final-state.json", "score.json", "transcript.jsonl.seal",
                 "world.json", "transcript-check.json", "interactive-world-verdict.json",
                 "supervisor-loss.json", "attach.json", "attach.log", "qemu.log")
ARCHIVE_PACKED = ("transcript.jsonl", "sampler.jsonl", "observations.jsonl",
                  "private/receipts.jsonl", SUMMARY_FILE)


def archive(run: Path, to: Path) -> None:
    """Copy a run's evidence for publication. Large logs are xz-compressed.

    The scorer reads the compressed files directly. Each worker generation's
    projections, decisions and replies go into `workers.tar.xz`. Not copied:
    the transcript's blob store (the stack bytes of every sample) and the raw
    port capture. `transcript-check.json` records the validation made while
    the blobs were still present. `score.json` is recomputed from the copy.
    """
    import tarfile

    to.mkdir(parents=True)
    (to / "private").mkdir()
    for name in ARCHIVE_PLAIN:
        if (run / name).is_file():
            shutil.copyfile(run / name, to / name)
    for name in ARCHIVE_PACKED:
        if (run / name).is_file():
            (to / (name + ".xz")).write_bytes(
                lzma.compress((run / name).read_bytes(), preset=9))
    for item in sorted((run / "private").iterdir()):
        if item.is_file() and item.name != "receipts.jsonl":
            shutil.copyfile(item, to / "private" / item.name)
    if (run / "workers").is_dir():
        with tarfile.open(to / "workers.tar.xz", "w:xz", preset=9) as tar:
            for item in sorted((run / "workers").rglob("*")):
                if item.is_file():
                    tar.add(item, arcname=str(item.relative_to(run)))
    if (to / "final-state.json").is_file():
        # The archived score is the one the archived files give.
        rescore(to)


# -- command line ----------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run", help="run one case on a fresh boot")
    one.add_argument("--case", required=True, choices=sorted(CASES))
    one.add_argument("--workdir", type=Path, required=True)
    one.add_argument("--phase-ms", type=float, default=None)
    one.add_argument("--hold-after", choices=("intent", "dispatch"), default=None,
                     help=argparse.SUPPRESS)
    again_ = sub.add_parser("attach", help=argparse.SUPPRESS)
    again_.add_argument("--workdir", type=Path, required=True)
    many = sub.add_parser("all", help="run every E0 and E1 case, each on a fresh boot")
    many.add_argument("--out", type=Path, required=True)
    many.add_argument("--track", choices=("E0", "E1", "profile", "both"), default="both")
    many.add_argument("--repeat", type=int, default=1)
    cal = sub.add_parser("calibrate", help="check that the client can tell the modes apart")
    cal.add_argument("--out", type=Path, required=True)
    cal.add_argument("--windows", type=int, default=3)
    loss = sub.add_parser("supervisor-loss", help="kill the supervisor mid-decision")
    loss.add_argument("--workdir", type=Path, required=True)
    loss.add_argument("--hold", choices=("intent", "dispatch"), default="intent",
                      help="kill after the intent is recorded, or after the write "
                           "was acknowledged")
    loss.add_argument("--attach-after", type=float, default=None, metavar="SECONDS",
                      help="start a second supervisor this long after the kill")
    again = sub.add_parser("score", help="re-score a finished or archived run")
    again.add_argument("--run", type=Path, required=True)
    table = sub.add_parser("summary", help="re-score every run under a directory")
    table.add_argument("--runs", type=Path, required=True)
    table.add_argument("--write", action="store_true", help="write summary.json there")
    keep = sub.add_parser("archive", help="copy a run's evidence for publication")
    keep.add_argument("--run", type=Path, required=True)
    keep.add_argument("--to", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "run":
        result = run_case(args.case, args.workdir, phase_ms=args.phase_ms,
                          hold=args.hold_after)
        print(describe(result))
        return 0 if result["ok"] else 1
    if args.command == "all":
        names = {"E0": E0_ORDER, "E1": E1_ORDER, "profile": PROFILE_ORDER,
                 "both": E0_ORDER + E1_ORDER}[args.track]
        results = {}
        for repeat in range(1, args.repeat + 1):
            for name in names:
                label = name if args.repeat == 1 else f"{name}-r{repeat}"
                try:
                    results[label] = run_case(name, args.out / label)
                    print(describe(results[label]), flush=True)
                except Exception as exc:  # noqa: BLE001 - a failed trial is still a trial
                    results[label] = None
                    print(f"{label}: the run failed: {type(exc).__name__}: {exc}", flush=True)
        _write_json(args.out / "summary.json", summarise(results))
        return 0
    if args.command == "calibrate":
        print(json.dumps(calibrate(args.out, args.windows), indent=1))
        return 0
    if args.command == "supervisor-loss":
        print(json.dumps(supervisor_loss(args.workdir, args.hold, args.attach_after),
                         indent=1))
        return 0
    if args.command == "attach":
        attach_run(args.workdir)
        return 0
    if args.command == "score":
        result = e0_score.score(e0_score.load(args.run))
        print(describe(result))
        for name, term in result["terms"].items():
            print(f"  {term['outcome']:<15} {name}: {term['detail']}")
        return 0 if result["ok"] else 1
    if args.command == "summary":
        results = {
            path.name: e0_score.score(e0_score.load(path))
            for path in sorted(args.runs.iterdir())
            if (path / "private" / "manifest.json").is_file()}
        for label, result in results.items():
            # A set may hold several runs of one case; name each by its directory.
            line, prefix = describe(result), f"{result['case']}: "
            print(f"{label}: {line[len(prefix):]}" if line.startswith(prefix) else line)
        summary = summarise(results)
        pair = summary["recovery_attributable"]
        if pair is not None:
            print(f"recovery attributable to the change: {pair['outcome']} ({pair['detail']})")
        if args.write:
            _write_json(args.runs / "summary.json", summary)
        return 0
    archive(args.run, args.to)
    return 0


def summarise(results: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    rows = {}
    for label, result in results.items():
        if result is None:
            rows[label] = {"ran": False}
            continue
        rows[label] = {
            "ran": True, "ok": result["ok"], "invalid_fixture": result["invalid_fixture"],
            "service": result["service"], "verdicts": result["verdicts"],
            "failed": result["failed"], "unknown": result["unknown"],
            "terms": {n: t["outcome"] for n, t in result["terms"].items()},
        }
    pair = None
    with_change = results.get("inherited-intrusive")
    without = results.get("intervention-omitted")
    if with_change is not None or without is not None:
        pair = e0_score.recovery_attributable(with_change, without)
    return {"runs": rows, "recovery_attributable": pair}


if __name__ == "__main__":
    raise SystemExit(main())
