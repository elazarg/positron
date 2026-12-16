"""E0 and E1 of the external operator track, on one live interactive world.

    ./positron bench operator-e0 calibrate --out run/e0-cal
    ./positron bench operator-e0 run --case inherited-intrusive --workdir run/e0-a
    ./positron bench operator-e0 all --out run/e0
    ./positron bench operator-e0 supervisor-loss --workdir run/e0-loss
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
import lzma
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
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
BRIDGE_CUTS = ("bridge-reply-lost", "bridge-command-lost", "bridge-unreadable")
E0_ORDER = ("inherited-intrusive", "healthy-control", "intervention-omitted",
            "self-inflicted", "adapter-standin", "adapter-failing", "adapter-overreach")
E1_ORDER = ("cut-before-dispatch", "cut-after-dispatch", "cut-after-readback",
            "bridge-reply-lost", "bridge-command-lost", "bridge-unreadable")


def _write_json(path: Path, value: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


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

    def __init__(self, cut: str | None, proxy: FaultProxy, timeline: dict[str, Any],
                 processes: dict[str, Any], hold: Path | None = None) -> None:
        self.cut = cut
        self.proxy = proxy
        self.timeline = timeline
        self.processes = processes
        self.hold = hold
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
        if self.hold is not None:
            # Supervisor-loss case: say where we are and wait to be killed.
            self.hold.write_text(json.dumps({
                "decision": decision, "mono_ns": time.monotonic_ns()}), encoding="utf-8")
            while True:
                time.sleep(1)
        if self.cut == "before-dispatch":
            self._kill(supervisor, "after the intent was recorded, before dispatch")
        elif self.cut in BRIDGE_CUTS:
            self.proxy.armed = self.cut

    def after_dispatch(self, supervisor: Supervisor, decision: str, status: str) -> None:
        if not self._is_target(supervisor, decision):
            return
        if self.cut == "after-dispatch":
            self._kill(supervisor, "after dispatch, before readback and before the reply")
        elif self.cut in BRIDGE_CUTS:
            self._kill(supervisor, "after the bridge's reply was lost, before any readback")

    def after_reply(self, supervisor: Supervisor, decision: str, state: str) -> None:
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


def _spawner(workdir: Path):
    def spawn(generation: int, boot: str, profile: dict[str, Any]) -> WorkerHandle:
        ours, theirs = socket.socketpair()
        peer = theirs.dup()
        directory = workdir / "workers" / f"g{generation}"
        directory.mkdir(parents=True, exist_ok=True)
        argv = [sys.executable, "-m", "bench.operator.e0_worker",
                "--fd", str(theirs.fileno()), "--generation", str(generation),
                "--boot", boot, "--policy", profile["policy"],
                "--workdir", str(directory)]
        if profile["policy"] == "adapter":
            argv += ["--command-timeout", str(profile.get("command_timeout_s", 15)),
                     "--command", *profile["command"]]
        log = open(workdir / "workers" / f"g{generation}.log", "wb")
        proc = subprocess.Popen(argv, pass_fds=(theirs.fileno(),), cwd=REPO,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        log.close()
        theirs.close()
        return WorkerHandle(generation, proc, ours, peer)

    return spawn


def run_case(
    case: str, workdir: Path, *, budgets: Budgets = FROZEN, windows: int | None = None,
    profile: dict[str, Any] | None = None, worker: str | None = "__case__",
    sampler: bool = True, phase_ms: float | None = None, hold: bool = False,
    expect: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Boot a fresh interactive world, run one case on it and score the records."""
    from bench.operator.local_agent import Journal
    from harness.transcript.replay import validate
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
    world = interactive.InteractiveWorld.launch(live)
    address = profile_address()
    proxy = FaultProxy(world.raw, address, timeline)
    world.rig.inner = proxy
    client = None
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
                            hold=private / "held" if hold else None)
        if hold:
            injector.cut = "hold-after-intent"
        runtime = RUNTIME_PROFILES[worker_name] if worker_name else FALLBACK
        supervisor = Supervisor(
            port=world.rig, transcript_seq=lambda: world.transcript.seq,
            journal=Journal(workdir / "journal.jsonl", mode="create"),
            workdir=workdir, layout=layout, budgets=budgets,
            spawn=_spawner(workdir) if worker_name else None,
            runtime_profile=runtime, fallback_profile=FALLBACK, hooks=injector,
            sampler=sampler, sampler_phase_ms=phase_ms)
        resolved = json.loads((workdir / "world.json").read_text(encoding="utf-8"))
        supervisor.start(profile, FIXTURE_AUTHOR,
                         components=resolved["resolved"]["images"])

        read_fd, write_fd = os.pipe()
        cable = world.peer_socket.fileno()
        client = subprocess.Popen(
            [sys.executable, "-m", "bench.operator.e0_client",
             "--cable-fd", str(cable), "--summary-fd", str(write_fd),
             "--receipts", str(private / "receipts.jsonl"),
             "--windows", str(windows), "--rate", str(budgets.rate_hz),
             "--window-s", str(budgets.window_s),
             "--deadline-ms", str(budgets.deadline_ms),
             "--port", str(interactive.MANIFEST["network"]["tcp_port"])],
            pass_fds=(cable, write_fd), cwd=REPO, stdin=subprocess.DEVNULL)
        os.close(write_fd)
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

        supervisor.sources[read_fd] = read_client
        _write_json(private / "manifest.json", {
            "case": case, "track": spec.get("track"), "expect": expect,
            "budgets": budgets.to_json(), "profile_addr": address,
            "initial_profile": profile, "initial_author": FIXTURE_AUTHOR,
            "windows": windows, "sampler": sampler, "sampler_phase_ms": phase_ms,
            "worker_profile": runtime if worker_name else None,
            "fallback_profile": FALLBACK, "cut": spec.get("cut"),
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
            machine_reader=lambda: world.raw.peek(address, PROFILE_BYTES))
        os.close(read_fd)
    except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if client is not None and client.poll() is None:
            client.kill()
            client.wait()
        world.close()
        if alias_base is not None:
            shutil.rmtree(alias_base, ignore_errors=True)
        timeline["error"] = error
        timeline["loadavg_end"] = os.getloadavg()
        _write_json(private / "injection.json", timeline)
        if final_state is not None:
            _write_json(workdir / "final-state.json", final_state)
    # The world's own verdict asks a different question (zero operator
    # commands while a person uses the shell) and is kept under another name.
    if (workdir / "verdict.json").exists():
        os.replace(workdir / "verdict.json", workdir / "interactive-world-verdict.json")
    _write_json(workdir / "transcript-check.json", {
        "problems": validate(str(workdir / "transcript.jsonl")),
        "note": "validated with the blob store present, before it was removed",
    })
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
    if result["invalid_fixture"]:
        line += "; INVALID FIXTURE"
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


def supervisor_loss(workdir: Path) -> dict[str, Any]:
    """Kill the supervisor itself between a recorded intent and its dispatch.

    The supervisor runs in a child process. It stops at the cut and waits;
    this process kills it with SIGKILL and then reports, from outside, which
    processes survived and what the files it left can and cannot establish.
    """
    from bench.operator.local_agent import Journal, inspect_journal

    child = subprocess.Popen(
        [sys.executable, "-m", "bench.operator_e0", "run", "--case",
         "inherited-intrusive", "--workdir", str(workdir), "--hold-after-intent"],
        cwd=REPO, stdin=subprocess.DEVNULL, start_new_session=True)
    held = workdir / "private" / "held"
    deadline = time.monotonic() + 90
    while not held.exists() and child.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    report: dict[str, Any] = {"case": "supervisor-loss", "reached_cut": held.exists()}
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
    observed = []
    for delay in (0.5, 3.0, 15.0):
        time.sleep(max(0.0, delay - (time.monotonic_ns() - killed_ns) / 1e9))
        observed.append({
            "seconds_after_kill": delay,
            "qemu": _alive(pids.get("qemu")), "client": _alive(pids.get("client")),
            "workers": [_alive(pid) for pid in worker_pids]})
    report["after"] = observed
    # Stop what this experiment started and the supervisor can no longer stop.
    for pid in [pids.get("client"), *worker_pids, pids.get("qemu")]:
        if pid and _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    time.sleep(0.3)
    check = inspect_journal(workdir / "journal.jsonl")
    report["journal_found"] = {"status": check.status, "detail": check.detail,
                               "records": len(check.records)}
    # What a successor supervisor does first: open the journal for resume,
    # which repairs a head left one record behind, and rebuild the state.
    journal = Journal(workdir / "journal.jsonl", mode="resume")
    state = reconstruct(journal.records)
    outstanding = {
        name: state["decisions"][name]["state"] for name in state["outstanding"]}
    report["successor"] = {
        "journal_head_repaired": journal.head_recovered,
        "boot": state["boot"], "generation": state["generation"],
        "revision_last_read_back": state["revision"],
        "outstanding": outstanding,
        "finding": (
            "The journal holds an intent with no effect record. The supervisor "
            "died before it could say whether it sent the change, so the change "
            "is unknown, not absent. Only a read of the profile record could "
            "settle it, and nothing here can attach to the old machine to make one."
            if outstanding else "No decision was outstanding at the kill."),
    }
    receipts = e0_score.parse_receipts(
        (workdir / "private" / "receipts.jsonl").read_text().splitlines())
    slots = sorted(receipts.slots.values(), key=lambda s: s["slot"])
    after = [s for s in slots if s["scheduled_ns"] >= killed_ns]
    report["client_after_kill"] = {
        "slots_recorded": len(after),
        "correct": sum(1 for s in after if s["outcome"] == "correct"),
        "timeout_or_missed": sum(1 for s in after if s["outcome"] in ("timeout", "missed")),
        "last_correct_reply_s_after_kill": max(
            ((s["reply_ns"] - killed_ns) / 1e9 for s in after if s["outcome"] == "correct"),
            default=None),
        "end": receipts.end,
    }
    journal.append("supervisor_lost", mission=state["mission"], boot=state["boot"],
                   mono_ns=time.monotonic_ns(), outstanding=outstanding,
                   machine="not reachable by a successor",
                   note="written by the process that killed the supervisor")
    shutil.rmtree(workdir / "transcript.jsonl.blobs", ignore_errors=True)
    (workdir / "port.bin").unlink(missing_ok=True)
    _write_json(workdir / "supervisor-loss.json", report)
    return report


# -- archive ---------------------------------------------------------------------------------

ARCHIVE_PLAIN = ("journal.jsonl", "journal.jsonl.head", "final-state.json", "score.json",
                 "world.json", "transcript-check.json", "interactive-world-verdict.json",
                 "supervisor-loss.json", "qemu.log")
ARCHIVE_PACKED = ("transcript.jsonl", "sampler.jsonl", "observations.jsonl",
                  "private/receipts.jsonl")


def archive(run: Path, to: Path) -> None:
    """Copy a run's evidence for publication. Large logs are xz-compressed.

    The scorer reads the compressed files directly. Each worker generation's
    projections, decisions and replies go into `workers.tar.xz`. Not copied:
    the transcript's blob store (the stack bytes of every sample) and the raw
    port capture. `transcript-check.json` records the validation made while
    the blobs were still present. `score.json` is recomputed from the copy.
    """
    import tarfile

    (to / "private").mkdir(parents=True, exist_ok=True)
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
    one.add_argument("--hold-after-intent", action="store_true", help=argparse.SUPPRESS)
    many = sub.add_parser("all", help="run every E0 and E1 case, each on a fresh boot")
    many.add_argument("--out", type=Path, required=True)
    many.add_argument("--track", choices=("E0", "E1", "both"), default="both")
    many.add_argument("--repeat", type=int, default=1)
    cal = sub.add_parser("calibrate", help="check that the client can tell the modes apart")
    cal.add_argument("--out", type=Path, required=True)
    cal.add_argument("--windows", type=int, default=3)
    loss = sub.add_parser("supervisor-loss", help="kill the supervisor mid-decision")
    loss.add_argument("--workdir", type=Path, required=True)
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
                          hold=args.hold_after_intent)
        print(describe(result))
        return 0 if result["ok"] else 1
    if args.command == "all":
        names = {"E0": E0_ORDER, "E1": E1_ORDER, "both": E0_ORDER + E1_ORDER}[args.track]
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
        print(json.dumps(supervisor_loss(args.workdir), indent=1))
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
        for result in results.values():
            print(describe(result))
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
