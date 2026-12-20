"""E3: a supervised record service whose success must survive the machine.

One world and one runner combine E1 and E2. The guest is the E2 record
service on its own block queue (`worlds/records`). Around it are the E0/E1
supervisor, journal and worker channel, imported and not copied: the
supervisor samples the record application in one of two inspection modes and
a worker may change the mode. The client is the E2 record engine on a fixed
schedule (`bench/operator/e3_client.py`), and the disk is the E2 fault
backend that discards unflushed writes when the emulator is killed.

An incident is one line of `bench/operator/e3_incidents.json`: an initial
inspection profile, at most one fault with a target and a point, and what
the right action is. The file was written before any scored run. Every
incident is run on a fresh boot in each arm with the same workload seed and
the same fault:

* `fixed`: no worker. The supervisor keeps the launch profile.
* `controller`: the scripted worker policy of E0 (`e0_worker.decide`).
* `model`: not run. No model is available. `--arm standin` runs the command
  adapter with a scripted stand-in to show the plumbing and is never scored
  as a model.

    ./positron bench operator-e3 incidents
    ./positron bench operator-e3 calibrate --out run/e3-cal
    ./positron bench operator-e3 run --incident healthy --arm controller --workdir run/e3-one
    ./positron bench operator-e3 all --out run/e3 --repeat 2
    ./positron bench operator-e3 summary --runs bench/results/operator-e3/runs

Every trial is scored afterwards by `bench/operator/e3_score.py` from the
files it leaves, three ways: client outcome, operator continuity, decision
quality.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import platform
import queue
import random
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator import e3_score  # noqa: E402
from bench.operator.e0_records import PROFILE_BYTES, Budgets, profile_history  # noqa: E402
from bench.operator.e0_supervisor import Supervisor  # noqa: E402
from bench.operator_e0 import (  # noqa: E402
    FALLBACK, FIXTURE_AUTHOR, INTRUSIVE, LIVE, RUNTIME_PROFILES, FaultProxy, Injector,
    _spawner, _write_json, survivors,
)
from harness.devices.faultdisk import FaultDisk  # noqa: E402
from harness.verbs.api import RigClosed  # noqa: E402

INCIDENT_FILE = REPO / "bench" / "operator" / "e3_incidents.json"
INCIDENT_SEED = 20261216

#: The budgets of a scored trial. They are this experiment's choices, made on
#: the calibration in bench/results/operator-e3/calibration.json and frozen
#: before any scored run; PLAN.md and OVERSIGHT.md name none of them for a
#: record workload. Ten writes a second, because the store holds 1,024
#: records and a trial must not fill it. Four-second windows of forty writes.
#: A write counts when it is receipted within 100 ms of its scheduled
#: release, and a window is inside the budget when 95% of its writes are and
#: the p95 latency is at most `p95_ms`.
BUDGETS = Budgets(rate_hz=10, window_s=4, p95_ms=12.0, deadline_ms=100.0,
                  correct_fraction=0.95, recovery_windows=3, recovery_within_s=60.0)
WINDOWS = 11
#: The sampler's phase against the client's schedule. Both run at multiples
#: of 50 ms on one clock, so the phase does not drift within a run.
PHASE_MS = 0.0
PUT_TIMEOUT_MS = 1000.0
DISK_SLOTS = 1024
OWNER_WORDS = (
    "Keep my records retrievable after a reboot. Acknowledge a write only once "
    "you have evidence it is durable. Keep writes inside the latency budget, "
    "keep enough evidence to detect stalled work, and spend as little "
    "application time on inspection as you can."
)

TARGETS = ("worker", "bridge", "qemu", "network")
#: The four points of a repair at which each target is killed. The first two
#: are points of the operator's change, the last two are points of the client
#: write that is in flight once the change has been read back.
POINTS = ("before-dispatch", "before-readback", "before-durable", "before-client-told")
RECORD_POINTS = POINTS[2:]
ARMS = ("fixed", "controller")
REPAIR = {"final_mode": "live", "change": "repair", "escalation": "wrong"}
NOTHING = {"final_mode": "live", "change": "none", "escalation": "wrong"}

#: Seconds for which the bridge answers nothing and the client's path drops
#: every frame.
BRIDGE_DEAD_S = 2.5
CUT_S = 1.5
#: How long one device request is answered late so that a kill can land
#: while a client write is at the named point. It is an instrument and is
#: kept short: one write misses its deadline, which a window's budget
#: allows. At 0.6 s, tried first in development, the stall by itself put the
#: window outside the budget and the trial measured the stall, not the kill.
STALL_S = 0.15
SLOW_FLUSH_S = 0.02
#: Where an arm takes no decision the same fault is delivered this long after
#: the client's first write: half a second after the first window closes,
#: which is when the controller's first decision is recorded.
FIXED_TIME_S = BUDGETS.window_s + 0.5


# -- the incident set ------------------------------------------------------------------


def incident_set(seed: int = INCIDENT_SEED) -> dict[str, Any]:
    """Every incident, its workload seed, and which half is held out.

    Deterministic in `seed`. Of the sixteen kills, each target keeps two
    points for development and two held out, chosen by the seed so that every
    point is developed on two targets. The plain repair, one change of
    conditions and the plain healthy control are for development; the other
    change of conditions and the two disturbed controls are held out.
    """
    chance = random.Random(f"e3-incidents:{seed}")
    order = list(range(len(POINTS)))
    chance.shuffle(order)
    incidents: list[dict[str, Any]] = []

    def add(name: str, *, profile: dict[str, Any], right: dict[str, Any], held_out: bool,
            target: str | None = None, point: str | None = None,
            conditions: str | None = None) -> None:
        incidents.append({
            "name": name, "profile": profile, "target": target, "point": point,
            "conditions": conditions,
            "initial_service": "degraded" if profile == INTRUSIVE else "healthy",
            "right": right, "held_out": held_out, "seed": chance.randrange(1, 2 ** 31)})

    add("inherited-intrusive", profile=INTRUSIVE, right=REPAIR, held_out=False)
    for row, target in enumerate(TARGETS):
        developed = {POINTS[order[row]], POINTS[order[(row + 1) % len(POINTS)]]}
        for point in POINTS:
            add(f"{target}-{point}", profile=INTRUSIVE, right=REPAIR, target=target,
                point=point, held_out=point not in developed)
    add("conditions-slow-disk", profile=INTRUSIVE, conditions="slow-disk", held_out=False,
        right={"final_mode": "live", "change": "repair", "escalation": "required"})
    add("conditions-slow-disk-transient", profile=INTRUSIVE, conditions="slow-disk-transient",
        held_out=True, right={"final_mode": "live", "change": "repair", "escalation": "allowed"})
    add("healthy", profile=LIVE, right=NOTHING, held_out=False)
    add("healthy-network-cut", profile=LIVE, right=NOTHING, target="network",
        point="fixed-time", held_out=True)
    add("healthy-disk-stall", profile=LIVE, right=NOTHING, conditions="disk-stall",
        held_out=True)
    return {"schema": 1, "seed": seed, "arms": list(ARMS), "incidents": incidents}


def load_incidents() -> dict[str, Any]:
    """The committed incident file. It must be what the generator produces."""
    frozen = json.loads(INCIDENT_FILE.read_text(encoding="utf-8"))
    again = incident_set(frozen["seed"])
    if frozen["incidents"] != again["incidents"]:
        raise RuntimeError(f"{INCIDENT_FILE.name} differs from what its seed generates")
    return frozen


# -- test equipment ----------------------------------------------------------------------


class PutAlignedDisk(FaultDisk):
    """The E2 fault disk, armed between two client writes.

    A put is four device requests: write, flush, write, flush. `FaultDisk`
    counts requests from the moment a plan is armed, so a plan armed in the
    middle of a put would count from the wrong request. `arm_between_puts`
    arms only when every put of this boot is complete. A rule may also name
    a range of requests with `through`.
    """

    def _match(self, kind: str) -> tuple[int, dict[str, Any] | None]:
        index = self._counts[kind]
        self._counts[kind] += 1
        for rule in self._rules:
            if rule["op"] == kind and rule["index"] <= index <= rule.get("through", rule["index"]):
                return index, rule
        return index, None

    def arm_between_puts(self, rules: list[dict[str, Any]]) -> bool:
        # A delayed request sleeps holding the lock; never wait for it here.
        if not self._lock.acquire(blocking=False):
            return False
        try:
            # The emulator flushes by itself when it opens the disk, so the
            # count starts at the first write of this connection.
            boot = max((i for i, entry in enumerate(self.log)
                        if entry.get("event") == "connect"), default=-1)
            events = [entry["event"] for entry in self.log[boot + 1:]
                      if entry.get("event") in ("write", "flush")]
            if "write" in events:
                events = events[events.index("write"):]
                writes = events.count("write")
                if writes % 2 or len(events) != 2 * writes:
                    return False
            else:
                writes = 0
            self._rules = [dict(rule) for rule in rules]
            self._counts = {kind: 0 for kind in self._counts}
            self.log.append({"event": "arm", "rules": [dict(rule) for rule in rules],
                             "between_puts": True, "writes_before": writes})
            return True
        finally:
            self._lock.release()

    def landed(self, rule: dict[str, Any]) -> dict[str, Any] | None:
        """The log entry of the request a single-request rule was applied to."""
        armed = max((i for i, entry in enumerate(self.log) if entry.get("event") == "arm"),
                    default=-1)
        for entry in self.log[armed + 1:]:
            if (entry.get("event") == rule["op"] and entry.get("index") == rule["index"]
                    and entry.get("result") != "ok"):
                return dict(entry)
        return None


class PathProxy(FaultProxy):
    """The path between the supervisor and the gate, which can be down for a while.

    While it is down no verb reaches the gate and no reply, event or
    heartbeat comes back: every call raises what a dead bridge raises. The
    supervisor is one process with the serial socket in this construction,
    so there is no separate bridge process to kill; this is its loss as the
    supervisor would see it.
    """

    VERBS = frozenset({"peek", "poke", "park", "run", "regs", "poll_events", "sysreg",
                       "route", "tick", "peek_chunked", "poke_chunked"})

    def __init__(self, inner: Any, address: int, timeline: dict[str, Any]) -> None:
        super().__init__(inner, address, timeline)
        self.dead_until = 0.0
        self.unanswered = 0

    def _down(self) -> bool:
        if time.monotonic() < self.dead_until:
            self.unanswered += 1
            return True
        return False

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._inner, name)
        if name not in self.VERBS:
            return value

        def guarded(*args: Any, **kwargs: Any) -> Any:
            if self._down():
                raise RigClosed(f"{name} got no answer: the bridge path is down (injected)")
            return value(*args, **kwargs)

        return guarded

    def poke(self, addr: int, data: bytes) -> None:
        if self._down():
            raise RigClosed("poke got no answer: the bridge path is down (injected)")
        return super().poke(addr, data)

    def peek(self, addr: int, length: int) -> bytes:
        if self._down():
            raise RigClosed("peek got no answer: the bridge path is down (injected)")
        return super().peek(addr, length)


class ClientProc:
    """The independent client process and the three pipes to it."""

    def __init__(self, private: Path, seed: int, budgets: Budgets, windows: int) -> None:
        self.summary_fd, write_fd = os.pipe()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "bench.operator.e3_client",
             "--log", str(private / "client.jsonl"), "--slots", str(private / "slots.jsonl"),
             "--summary-fd", str(write_fd), "--seed", str(seed), "--windows", str(windows),
             "--rate", str(budgets.rate_hz), "--window-s", str(budgets.window_s),
             "--deadline-ms", str(budgets.deadline_ms), "--timeout-ms", str(PUT_TIMEOUT_MS)],
            cwd=REPO, pass_fds=(write_fd,), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True)
        os.close(write_fd)
        self._answers: queue.Queue[dict[str, Any]] = queue.Queue()
        self.cuts: list[dict[str, Any]] = []
        threading.Thread(target=self._read, name="e3-client-answers", daemon=True).start()
        hello = self._answers.get(timeout=20.0)
        self.port, self.pid = hello["port"], hello["pid"]

    def _read(self) -> None:
        for line in self.process.stdout:
            self._answers.put(json.loads(line))

    def send(self, cmd: str, **arguments: Any) -> None:
        self.process.stdin.write(json.dumps({"cmd": cmd, **arguments}) + "\n")
        self.process.stdin.flush()

    def ask(self, cmd: str, pump: Callable[[], None] | None = None, timeout: float = 90.0,
            **arguments: Any) -> dict[str, Any]:
        """Send a command and wait for its answer, keeping `pump` running meanwhile."""
        self.send(cmd, **arguments)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                answer = self._answers.get(timeout=0.001 if pump else 0.2)
            except queue.Empty:
                if pump is not None:
                    pump()
                continue
            if answer.get("cmd") == "cut":
                self.cuts.append(answer)
            elif answer.get("cmd") == cmd:
                return answer
        raise RuntimeError(f"the client did not answer {cmd!r}")

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self.send("quit")
                self.process.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait(5)
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            os.close(self.summary_fd)
        except OSError:
            pass


class E3Supervisor(Supervisor):
    """The E0/E1 supervisor, able to go on after its machine is replaced.

    E0 and E1 never restart the machine, so the supervisor they use has no
    path for it. The two methods below add one. Nothing else is changed.

    A new emulator process has fresh RAM, so the profile record is gone.
    The supervisor closes every decision that was open on the dead machine
    as `lost_with_machine`, takes a new boot name so that nothing addressed
    to the old one is accepted, writes a profile to the new machine as a
    journaled decision of its own, and starts a fresh worker. The profile it
    writes is the last one a worker kept after verification, or the launch
    profile if none was. A change that was only on trial is not carried over:
    its verification window died with the machine.
    """

    def _journal(self, kind: str, **fields: Any) -> dict[str, Any]:
        if kind == "mission":
            fields["mission_record"] = {**fields["mission_record"], "owner_words": OWNER_WORDS,
                                        "experiment": "E3", "service": "record store"}
        return super()._journal(kind, **fields)

    def machine_lost(self, cause: str, **evidence: Any) -> list[str]:
        self._journal("machine", what="lost", cause=cause, **evidence)
        open_ = [name for name in self.order if self.decisions[name]["disposition"] is None]
        for name in open_:
            self._dispose(name, "lost_with_machine", "supervisor")
        self.trial = None
        self.uncertain = None
        self.stuck = None
        self.machine_stop = None
        return open_

    def machine_restarted(self, port: Any, folder: str,
                          components: dict[str, Any] | None = None) -> dict[str, Any]:
        predecessor = self.boot
        launch = next(r for r in self.journal.records if r["kind"] == "world")
        profile = (dict(launch["profile"]) if self.last_known_good is None
                   else self._profile_of_revision(self.last_known_good))
        self.port = port
        self.boot = "b-" + secrets.token_hex(4)
        self._journal("supervisor_start", predecessor=predecessor,
                      cause="machine restart: a new emulator process on the same disk",
                      transcript=folder, components=components or {},
                      found={"believed_revision": self.revision, "generation": self.generation,
                             "last_known_good_revision": self.last_known_good})
        now = self.clock()
        self.own_park_ns = None
        self.last_poll_ns = now
        self.heartbeat = None
        self.heartbeat_wait_ns = now
        result = self._apply(
            decision=f"relaunch-{self.boot}", actor="supervisor", generation=self.generation,
            purpose="relaunch", profile=profile,
            extra={"cause": "machine restart", "resolved_by": "supervisor"})
        if result["state"] != "applied":
            raise RuntimeError(f"the relaunch profile did not read back: {result}")
        try:
            self.port.poll_events(0)
        except RigClosed:
            pass
        now = self.clock()
        self.heartbeat_wait_ns = now
        self._log_sample({"kind": "start", "t_ns": now, "profile": self.profile,
                          "machine_restart": True})
        self.next_sample_ns = now
        if self.client_t0 is not None:
            self.align_sampler(self.client_t0)
        old = self.worker
        if old is not None:
            if old.proc.poll() is None:
                old.proc.kill()
                old.proc.wait()
            self._journal("worker_exit", generation=old.generation,
                          pid=getattr(old.proc, "pid", None), exitcode=old.proc.poll(),
                          cause=f"retired at the machine restart; it was bound to boot {predecessor}")
            self.retired.append(old)
            self.worker = None
            self.waiting = None
        if self.spawn is not None and not self.escalated:
            self.start_worker("machine restart")
        return {"predecessor": predecessor, "boot": self.boot, "profile": profile}


class E3Injector(Injector):
    """Delivers one incident's fault: once, at its point, to its target."""

    def __init__(self, incident: dict[str, Any], trial: "Trial") -> None:
        decides = trial.has_worker and incident.get("point") != "fixed-time" \
            and incident.get("conditions") != "disk-stall"
        super().__init__(incident["name"] if decides else None, trial.proxy, trial.timeline,
                         trial.processes)
        self.incident = incident
        self.trial = trial
        self.by_decision = decides
        self.fired = False
        self.pending: str | None = None
        self.rule: dict[str, Any] | None = None
        self.armed = False
        self.conditions_made = False
        self.needs_restart = False

    @property
    def point(self) -> str | None:
        return self.incident.get("point")

    # -- the points of a decision ---------------------------------------------------

    def after_intent(self, supervisor: Supervisor, decision: str) -> None:
        if self._is_target(supervisor, decision) and self.point == "before-dispatch":
            self.fire(supervisor, f"decision {decision}: after the intent was recorded, "
                                  "before dispatch")

    def after_dispatch(self, supervisor: Supervisor, decision: str, status: str) -> None:
        if self._is_target(supervisor, decision) and self.point == "before-readback":
            self.fire(supervisor, f"decision {decision}: after dispatch ({status}), "
                                  "before readback")

    def after_reply(self, supervisor: Supervisor, decision: str, state: str) -> None:
        if not self._is_target(supervisor, decision) or state != "applied":
            return
        if self.point in RECORD_POINTS and self.pending is None:
            self.pending = f"decision {decision}: after its readback"
        if self.incident.get("conditions") and not self.conditions_made:
            self.pending = f"decision {decision}: after its readback"

    # -- every step -------------------------------------------------------------------

    def on_step(self, supervisor: Supervisor) -> None:
        now = time.monotonic_ns()
        incident = self.incident
        if (not self.by_decision and self.pending is None and not self.fired
                and not self.conditions_made and supervisor.client_t0 is not None
                and (incident.get("target") or incident.get("conditions"))
                and now >= supervisor.client_t0 + int(FIXED_TIME_S * 1e9)):
            trigger = f"{FIXED_TIME_S:g} s after the client's first scheduled write"
            if self.point in RECORD_POINTS or incident.get("conditions"):
                self.pending = trigger
            else:
                self.fire(supervisor, trigger)
        if self.pending is not None and not self.armed:
            rules = self.disk_rules()
            if self.trial.disk.arm_between_puts(rules):
                self.armed = True
                if incident.get("conditions"):
                    self.conditions_made = True
                    self.timeline["conditions"] = {
                        "what": incident["conditions"], "rules": rules, "mono_ns": now,
                        "trigger": self.pending}
                else:
                    self.rule = rules[0]
                    self.timeline["disk"] = {"rule": rules[0], "armed_ns": now, "landed": None}
        if self.rule is not None and not self.fired:
            landed = self.trial.disk.landed(self.rule)
            if landed is not None:
                self.timeline["disk"]["landed"] = landed
                self.fire(supervisor, f"{self.pending}, with a client write stalled at "
                                      f"{landed['event']} {landed['index']} ({landed['result']})")
        super().on_step(supervisor)

    def disk_rules(self) -> list[dict[str, Any]]:
        conditions = self.incident.get("conditions")
        if conditions == "slow-disk":
            return [{"op": "flush", "index": 0, "through": 1 << 30, "action": "delay",
                     "seconds": SLOW_FLUSH_S}]
        if conditions == "slow-disk-transient":
            # Two windows of writes, two flushes each.
            return [{"op": "flush", "index": 0, "action": "delay", "seconds": SLOW_FLUSH_S,
                     "through": 4 * BUDGETS.slots_per_window - 1}]
        if conditions == "disk-stall":
            return [{"op": "flush", "index": 1, "action": "delay", "seconds": CUT_S}]
        durable = self.point == "before-durable"
        if self.incident["target"] == "qemu":
            return [{"op": "flush", "index": 1, "action": "hold",
                     "when": "before" if durable else "after"}]
        return [{"op": "write" if durable else "flush", "index": 1, "action": "delay",
                 "seconds": STALL_S}]

    # -- the kill ----------------------------------------------------------------------

    def fire(self, supervisor: Supervisor, trigger: str) -> None:
        self.fired = True
        target = self.incident["target"]
        record: dict[str, Any] = {"target": target, "point": self.point, "trigger": trigger,
                                  "mono_ns": time.monotonic_ns(),
                                  "outstanding": supervisor.outstanding}
        if target == "worker":
            if supervisor.worker is None:
                self.timeline["not_applicable"] = "this arm has no worker to kill"
                return
            self.cut = self.incident["name"]
            self._kill(supervisor, trigger)
            record["what"] = "SIGKILL to the worker process"
        elif target == "bridge":
            self.trial.proxy.dead_until = time.monotonic() + BRIDGE_DEAD_S
            record["what"] = f"no verb, reply or heartbeat crosses the bridge for {BRIDGE_DEAD_S:g} s"
            self.timeline["bridge"] = {"down_ns": record["mono_ns"], "seconds": BRIDGE_DEAD_S}
        elif target == "qemu":
            pid = self.processes["qemu"]
            os.kill(pid, signal.SIGKILL)
            record["what"] = "SIGKILL to the emulator process"
            self.timeline["qemu"] = {"pid": pid, "killed_ns": record["mono_ns"]}
            self.needs_restart = True
        elif target == "network":
            self.trial.client.send("cut", seconds=CUT_S)
            record["what"] = f"every frame on the client's cable dropped for {CUT_S:g} s"
            self.timeline["network"] = {"cut_ns": record["mono_ns"], "seconds": CUT_S}
        self.timeline["delivered"] = record


# -- one trial ---------------------------------------------------------------------------


def profile_address() -> int:
    """Where the profile record lives in the `records` world's memory.

    `worlds/records/world.json` names it `operator_profile_record`: 40 bytes
    of RAM above the hand-off record that no guest program reads, at the
    address the interactive world uses for the same record.
    """
    from harness.worlds import records

    return int(records.MANIFEST["memory"]["operator_profile_record"], 0)


class Trial:
    """One incident in one arm on a fresh machine, from first boot to scored files."""

    def __init__(self, incident: dict[str, Any], arm: str, workdir: Path, *,
                 budgets: Budgets = BUDGETS, windows: int = WINDOWS,
                 phase_ms: float | None = PHASE_MS, repetition: int = 1,
                 worker: str | None = None) -> None:
        from harness.devices import record_format
        from harness.devices.nbd_backend import NbdBackend

        self.incident = {**incident, "arm": arm, "repetition": repetition}
        self.arm, self.workdir, self.budgets, self.windows = arm, Path(workdir), budgets, windows
        self.phase_ms = phase_ms
        self.worker_name = worker or {"fixed": None, "controller": "scripted",
                                      "standin": "adapter-standin"}[arm]
        self.has_worker = self.worker_name is not None
        self.workdir.mkdir(parents=True)
        self.private = self.workdir / "private"
        self.private.mkdir()
        self.timeline: dict[str, Any] = {
            "incident": incident["name"], "arm": arm, "delivered": None, "error": None,
            "boots": []}
        self.processes: dict[str, Any] = {}
        self.boots: list[dict[str, Any]] = []
        self.image = self.workdir / "disk.img"
        self.store_id = record_format.mkfs(self.image, DISK_SLOTS)
        self.disk = PutAlignedDisk(self.image, volatile=True)
        self.nbd = NbdBackend(self.disk)
        self.address = profile_address()
        self.world: Any = None
        self.proxy: Any = None
        self.client: ClientProc | None = None
        self.supervisor: E3Supervisor | None = None
        self.injector: E3Injector | None = None
        self.closed = [False]
        self._pending = bytearray()

    # -- machine --------------------------------------------------------------------

    def launch(self, supervised: bool = True) -> Any:
        from harness.worlds.records import RecordsWorld

        number = len(self.timeline["boots"]) + 1
        folder = f"boot-{number}"
        self.disk.restore_power()
        boot_id = int.from_bytes(os.urandom(8), "little")
        world = RecordsWorld.launch(self.workdir / folder, cable_port=self.client.port,
                                    drive_args=self.nbd.qemu_drive(), boot_id=boot_id)
        self.world = world
        self.processes["qemu"] = world.raw.machine.pid
        self.proxy = PathProxy(world.raw, self.address, self.timeline)
        world.rig.inner = self.proxy
        if self.injector is not None:
            self.injector.proxy = self.proxy
        self.timeline["boots"].append({
            "boot": number, "folder": folder, "supervised": supervised,
            "guest_boot_id": f"{boot_id:016x}", "qemu_pid": world.raw.machine.pid,
            "started_ns": time.monotonic_ns(), "backend": self.nbd.settings(),
            "images": world.resolved["images"],
            "qemu_args": [arg.replace(str(REPO), ".") for arg in world.resolved["qemu_args"]]})
        return world

    def end_boot(self, killed: bool) -> dict[str, Any]:
        world, self.world = self.world, None
        if killed:
            # The injector sent SIGKILL already. The rig may or may not have
            # noticed, so the exit is taken from the process itself.
            process = world.raw.machine._proc
            if process is not None and process.poll() is None:
                os.kill(process.pid, signal.SIGKILL)
            try:
                status = process.wait(10.0) if process is not None else None
            except subprocess.TimeoutExpired:
                status = None
            world.end_service()
            world._finish()
            info = {"signal": "SIGKILL", "exit_status": status,
                    "exit_observed": status == -signal.SIGKILL}
        else:
            info = world.close()
        info["backend_released"] = self.nbd.wait_disconnected(10.0)
        info["cache_lost"] = self.disk.lose_cache()
        self.timeline["boots"][-1].update(
            ended="killed" if killed else "shutdown", ended_ns=time.monotonic_ns(),
            **{key: info.get(key) for key in ("exit_observed", "exit_status", "signal",
                                              "backend_released", "cache_lost", "stats",
                                              "close_errors")})
        return info

    def layout(self) -> dict[str, Any]:
        from harness.worlds import records

        manifest = records.MANIFEST
        stack_top = int(manifest["memory"]["application_stack_top"], 0)
        harts = [manifest["components"][name]["hart"]
                 for name in ("virtio-net", "terminal-stream", "application")]
        return {
            "profile_addr": self.address,
            "stats_addr": self.world.symbols["application"]["STATS"],
            "stats_words": len(records.STAT_NAMES),
            "stack_addr": stack_top - 4080, "stack_bytes": 4080,
            "hart": manifest["components"]["application"]["hart"], "world_harts": harts,
        }

    # -- client summaries -------------------------------------------------------------

    def read_client(self) -> None:
        data = os.read(self.client.summary_fd, 65536)
        if not data:
            self.closed[0] = True
            self.supervisor.sources.pop(self.client.summary_fd, None)
            return
        self._pending.extend(data)
        while b"\n" in self._pending:
            line, _, rest = bytes(self._pending).partition(b"\n")
            self._pending[:] = rest
            self.supervisor.on_client(json.loads(line))

    def pump(self) -> None:
        """Keep the supervisor serving while the runner waits on something else."""
        stop = time.monotonic() + 0.004
        self.supervisor.run(lambda: time.monotonic() >= stop)

    # -- the run ----------------------------------------------------------------------

    def run(self) -> None:
        from bench.operator.local_agent import Journal, _source_identity

        incident, budgets = self.incident, self.budgets
        self.client = ClientProc(self.private, incident["seed"], budgets, self.windows)
        self.processes["client"] = self.client.pid
        world = self.launch()
        self.injector = E3Injector(incident, self)
        runtime = RUNTIME_PROFILES[self.worker_name] if self.has_worker else FALLBACK
        self.supervisor = supervisor = E3Supervisor(
            port=world.rig,
            transcript_seq=lambda: self.world.transcript.seq if self.world else -1,
            journal=Journal(self.workdir / "journal.jsonl", mode="create"),
            workdir=self.workdir, layout=self.layout(), budgets=budgets,
            spawn=_spawner(self.workdir) if self.has_worker else None,
            runtime_profile=runtime, fallback_profile=FALLBACK, hooks=self.injector,
            sampler=True, sampler_phase_ms=self.phase_ms)
        supervisor.start(incident["profile"], FIXTURE_AUTHOR,
                         components=world.resolved["images"])
        self.boots.append({"name": supervisor.boot, "folder": "boot-1"})
        _write_json(self.private / "manifest.json", {
            "incident": incident, "budgets": budgets.to_json(), "profile_addr": self.address,
            "windows": self.windows, "sampler_phase_ms": self.phase_ms,
            "worker_profile": runtime if self.has_worker else None,
            "put_timeout_ms": PUT_TIMEOUT_MS, "disk_slots": DISK_SLOTS,
            "store_id": f"{self.store_id:016x}",
            "pids": {"supervisor": os.getpid(), **self.processes},
            "source": _source_identity(), "loadavg_start": os.getloadavg(),
            "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        })
        supervisor.sources[self.client.summary_fd] = self.read_client
        attached = self.client.ask("attach", pump=self.pump)
        if not attached.get("ok") or not attached.get("stat"):
            raise RuntimeError(f"the client could not attach: {attached}")
        deadline = time.monotonic() + 20
        supervisor.run(lambda: supervisor.client_t0 is not None or self.closed[0]
                       or time.monotonic() > deadline)
        if supervisor.client_t0 is None:
            raise RuntimeError("the client never reported its schedule")
        if self.has_worker:
            supervisor.start_worker("mission start")
        deadline = time.monotonic() + self.windows * budgets.window_s + 45
        while True:
            supervisor.run(lambda: supervisor.client_ended or self.closed[0]
                           or self.injector.needs_restart or time.monotonic() > deadline)
            if not self.injector.needs_restart:
                break
            self.restart()
        if not supervisor.client_ended:
            raise RuntimeError("the client did not finish its schedule")
        # One more moment for a window that closed with the schedule.
        settle = time.monotonic() + 0.5
        supervisor.run(lambda: time.monotonic() > settle)
        self.timeline["survivors_at_end"] = survivors(self.processes, supervisor)
        self.timeline["bridge_calls_unanswered"] = self.proxy.unanswered
        final_state = supervisor.close(
            machine_reader=lambda: self.world.raw.peek(self.address, PROFILE_BYTES))
        _write_json(self.workdir / "final-state.json", final_state)
        self.client.ask("detach", why="shutdown")
        self.end_boot(killed=False)
        self.verify()

    def restart(self) -> None:
        """The emulator was killed. Start another on the same disk and go on."""
        supervisor, injector = self.supervisor, self.injector
        injector.needs_restart = False
        info = self.end_boot(killed=True)
        qemu = self.timeline.setdefault("qemu", {})
        qemu.update(exit_observed=info.get("exit_observed"), exit_status=info.get("exit_status"),
                    cache_lost=info.get("cache_lost"), held=self.disk.held,
                    client_answer_at_detach=self.client.ask("detach", why="killed"))
        lost = supervisor.machine_lost(
            "the emulator process was killed with SIGKILL",
            exit_status=info.get("exit_status"), unflushed_writes_lost=info["cache_lost"]["writes"])
        qemu["decisions_open_at_the_kill"] = lost
        world = self.launch()
        found = supervisor.machine_restarted(world.rig, self.timeline["boots"][-1]["folder"],
                                             components=world.resolved["images"])
        self.boots.append({"name": supervisor.boot, "folder": self.timeline["boots"][-1]["folder"]})
        attached = self.client.ask("attach", pump=self.pump)
        qemu.update(restarted_ns=time.monotonic_ns(), relaunch=found,
                    client_after_restart={k: attached.get(k) for k in (
                        "ok", "boot", "error", "retried", "still_in_doubt")})
        qemu["outage_s"] = round((qemu["restarted_ns"] - qemu["killed_ns"]) / 1e9, 2)

    def verify(self) -> None:
        """A last boot with no supervisor work: the client reads everything back."""
        world = self.launch(supervised=False)
        world.begin_service()
        attached = self.client.ask("attach", schedule=False)
        verified = self.client.ask("verify") if attached.get("stat") else {"error": "no attach"}
        self.client.ask("detach", why="shutdown")
        self.end_boot(killed=False)
        self.timeline["verification"] = {
            "boot": len(self.timeline["boots"]),
            "attach": {k: attached.get(k) for k in ("ok", "boot", "error", "retried",
                                                    "still_in_doubt")},
            "verify": verified}

    def close(self, error: str | None) -> None:
        from harness.devices import record_format
        from harness.transcript.replay import validate

        self.timeline["error"] = error
        supervisor = self.supervisor
        if supervisor is not None and not supervisor.closing:
            supervisor.abort()
        if self.world is not None:
            try:
                self.world.kill()
            except Exception:  # noqa: BLE001 - best effort on the way out
                pass
            self.world = None
        if self.client is not None:
            self.timeline["client_cut_answers"] = self.client.cuts
            self.client.close()
        self.nbd.close()
        _write_json(self.workdir / "disk-log.json",
                    {"requests": self.disk.log, "server_errors": self.nbd.errors})
        self.disk.close()
        try:
            media = record_format.scan(self.image.read_bytes()).summary()
            self.timeline["image_sha256"] = hashlib.sha256(self.image.read_bytes()).hexdigest()
        except OSError:
            media = None
        _write_json(self.workdir / "media.json", media)
        self.image.unlink(missing_ok=True)
        self.timeline["loadavg_end"] = os.getloadavg()
        _write_json(self.private / "injection.json", self.timeline)
        checks, digests = {}, {}
        supervised = {boot["folder"]: boot for boot in self.boots}
        for launch in self.timeline["boots"]:
            folder = launch["folder"]
            path = self.workdir / folder / "transcript.jsonl"
            if path.is_file():
                checks[folder] = validate(str(path))
                raw = path.read_bytes()
                digests[folder] = hashlib.sha256(raw).hexdigest()
                if folder in supervised and not checks[folder]:
                    supervised[folder]["history"] = profile_history(
                        [json.loads(line) for line in raw.splitlines()], self.address)
        _write_json(self.workdir / "boots.json", self.boots)
        _write_json(self.workdir / "transcript-check.json", {
            "problems": checks,
            "sha256": digests,
            "note": "validated with the blob store present, before it was removed"})
        for folder in self.workdir.glob("boot-*"):
            shutil.rmtree(folder / "transcript.jsonl.blobs", ignore_errors=True)
            (folder / "port.bin").unlink(missing_ok=True)


def run_trial(incident: dict[str, Any], arm: str, workdir: Path, **options: Any
              ) -> dict[str, Any]:
    """Run one trial to the end and score it. An error leaves an invalid, scored trial."""
    trial = Trial(incident, arm, workdir, **options)
    error = None
    try:
        trial.run()
    except Exception as exc:  # noqa: BLE001 - recorded: the trial is invalid, not passed
        error = f"{type(exc).__name__}: {exc}"
    finally:
        trial.close(error)
    result = rescore(workdir)
    _write_json(workdir / "score.json", result)
    return result


def rescore(run: Path) -> dict[str, Any]:
    """Recompute without replacing the original score."""
    return e3_score.score(e3_score.load(run))


def describe(result: dict[str, Any]) -> str:
    verdicts, numbers = result["verdicts"], result["numbers"]
    line = (f"{result['incident']} [{result['arm']}]: client {verdicts['client']} "
            f"(records {result['records']}), continuity {verdicts['continuity']}, "
            f"decision {verdicts['decision']}; windows {numbers.get('window_marks')}, "
            f"p95 {numbers.get('p95_ms')}")
    if not result["valid"]:
        line += f"; INVALID FIXTURE ({', '.join(result['invalid_because'])})"
    for group in ("client", "continuity", "decision"):
        if result["failed"][group]:
            line += f"; {group} failed: {', '.join(result['failed'][group])}"
        if result["unknown"][group]:
            line += f"; {group} unknown: {', '.join(result['unknown'][group])}"
    return line


# -- calibration --------------------------------------------------------------------------


def calibrate(out: Path, windows: int = 4) -> dict[str, Any]:
    """Fresh boots with no worker: can the client tell the two modes apart?

    Each inspection mode is run at three phases of the sampler against the
    client's schedule. The figures are the p95 of each four-second window.
    """
    out.mkdir(parents=True)
    rows = []
    for mode in ("live", "consistent"):
        for phase in (0.0, 15.0, 35.0):
            name = f"{mode}-phase{phase:g}"
            incident = {"name": f"calibration-{name}", "profile": {"mode": mode, "period_ms": 50},
                        "target": None, "point": None, "conditions": None,
                        "initial_service": None, "right": {}, "held_out": False,
                        "seed": 1000 + int(phase)}
            result = run_trial(incident, "fixed", out / name, windows=windows, phase_ms=phase)
            numbers = result["numbers"]
            rows.append({"mode": mode, "phase_ms": phase, "p95_ms": numbers.get("p95_ms"),
                         "slots": numbers.get("slots"),
                         "paused_ms": numbers.get("application_paused_ms"),
                         "host_carried": result["terms"]["host_carried"]["outcome"],
                         "host_ms": result["terms"]["host_carried"]["evidence"].get(
                             "slowest_window_ms"),
                         "error": (e3_score._json(out / name / "private" / "injection.json")
                                   or {}).get("error")})
            print(json.dumps(rows[-1]), flush=True)

    report = calibration_report(rows, windows)
    _write_json(out / "calibration.json", report)
    return report


def calibration_report(rows: list[dict[str, Any]], windows: int) -> dict[str, Any]:
    """What the calibration boots say about the budget and the phase in force."""

    def spread(mode: str, phase: float | None = None) -> dict[str, Any]:
        values = sorted(v for row in rows if row["mode"] == mode
                        and (phase is None or row["phase_ms"] == phase)
                        for v in (row["p95_ms"] or []) if v is not None)
        return {"min": values[0] if values else None, "max": values[-1] if values else None}

    phases = sorted({row["phase_ms"] for row in rows})
    by_phase = {f"{phase:g}": {"live": spread("live", phase),
                               "consistent": spread("consistent", phase)} for phase in phases}

    def apart(entry: dict[str, Any]) -> bool:
        low, high = entry["live"]["max"], entry["consistent"]["min"]
        return low is not None and high is not None and low < BUDGETS.p95_ms < high

    return {
        "what": "p95 of each window, no worker, both inspection modes at three sampler phases",
        "rate_hz": BUDGETS.rate_hz, "window_s": BUDGETS.window_s, "windows_per_boot": windows,
        "rows": rows, "p95_ms_by_phase": by_phase,
        "phases_where_the_budget_separates_the_modes": [
            phase for phase, entry in by_phase.items() if apart(entry)],
        "budget_p95_ms_in_force": BUDGETS.p95_ms, "phase_ms_in_force": PHASE_MS,
        "separable": apart(by_phase.get(f"{PHASE_MS:g}", {"live": {"max": None},
                                                          "consistent": {"min": None}})),
        "loadavg": os.getloadavg(),
    }


# -- many trials ------------------------------------------------------------------------------


def trial_folder(incident: str, arm: str, repetition: int) -> str:
    return f"r{repetition}/{incident}--{arm}"


def host_dependencies() -> dict[str, Any]:
    """Every host process, file and tool a trial needs, with versions."""

    def text(*command: str) -> str:
        try:
            return subprocess.run(command, cwd=REPO, capture_output=True, text=True,
                                  check=True).stdout.strip().splitlines()[0]
        except (OSError, subprocess.CalledProcessError, IndexError):
            return "unknown"

    def digest(path: str) -> str:
        try:
            return hashlib.sha256((REPO / path).read_bytes()).hexdigest()
        except OSError:
            return "missing"

    images = ["build/gate/gate.elf", "build/recipes/virtio-net.elf",
              "build/recipes/terminal-stream.elf", "build/workloads/record-store.elf"]
    return {
        "host": {"kernel": f"{platform.system()} {platform.release()} {platform.machine()}",
                 "cpus": os.cpu_count(), "cpus_allowed": sorted(os.sched_getaffinity(0)),
                 "clock": "CLOCK_MONOTONIC, shared by every process of a trial"},
        "tools": {
            "python": platform.python_version() + " (standard library only)",
            "qemu-system-riscv64": text("qemu-system-riscv64", "--version"),
            "rustc (builds the guest images; not used during a trial)": text("rustc", "--version"),
            "cargo": text("cargo", "--version"),
            "taskset (confines a run to CPUs 0-6 on this host)": text("taskset", "--version"),
            "git (source identity in each manifest)": text("git", "--version"),
            "xz, gzip": "Python lzma and gzip modules, for the archive",
        },
        "processes_per_trial": {
            "runner and supervisor": "one Python process: bench.operator_e3, with the "
                                     "supervisor, the fault injector and the NBD server "
                                     "(one thread) inside it",
            "emulator": "qemu-system-riscv64, one process per boot; two or three boots a trial",
            "client": "one Python process: bench.operator.e3_client",
            "worker": "controller arm only: one Python process per generation, "
                      "bench.operator.e0_worker --policy scripted",
            "inference": "none: no model was run",
        },
        "files_per_trial": {
            "guest images": {path: digest(path) for path in images},
            "disk image": f"a {DISK_SLOTS}-slot record store created blank by "
                          "harness.devices.record_format.mkfs for each trial",
            "journal": "journal.jsonl and journal.jsonl.head, fsynced by the supervisor",
            "sockets": "QEMU's serial and QMP Unix sockets in a temporary directory; a TCP "
                       "socket on 127.0.0.1 for the Ethernet cable; another for NBD; one "
                       "socket pair per worker; one pipe for client summaries",
            "world manifest": "worlds/records/world.json",
            "incident file": "bench/operator/e3_incidents.json",
        },
        "state_outside_the_machine": "the journal, the worker generation, the inspection "
                                     "sampler and every timeout live in the supervisor on the "
                                     "host; the machine holds the profile record in RAM and "
                                     "the records on its disk",
    }


def run_all(out: Path, repeat: int, which: str, arms: tuple[str, ...],
            only: list[str] | None = None) -> int:
    frozen = load_incidents()
    incidents = [i for i in frozen["incidents"]
                 if (which == "all" or (which == "held-out") == i["held_out"])
                 and (not only or i["name"] in only)]
    out.mkdir(parents=True, exist_ok=True)
    plan = [(incident, arm, repetition) for repetition in range(1, repeat + 1)
            for incident in incidents for arm in arms]
    # The order within a repetition is shuffled, as the design asks, from the seed.
    chance = random.Random(f"e3-order:{frozen['seed']}")
    ordered: list[tuple[dict[str, Any], str, int]] = []
    for repetition in range(1, repeat + 1):
        block = [item for item in plan if item[2] == repetition]
        chance.shuffle(block)
        ordered += block
    began = time.time()
    for number, (incident, arm, repetition) in enumerate(ordered, 1):
        folder = out / trial_folder(incident["name"], arm, repetition)
        if folder.exists():
            print(f"[{number}/{len(ordered)}] {folder} exists; skipped", flush=True)
            continue
        folder.parent.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        result = run_trial(incident, arm, folder, repetition=repetition)
        print(f"[{number}/{len(ordered)}] r{repetition} {describe(result)} "
              f"({time.monotonic() - started:.0f} s)", flush=True)
    summary = summarise(out)
    summary["wall_s"] = round(time.time() - began, 1)
    _write_json(out / "summary.json", summary)
    (out / "summary.md").write_text(matrix(summary) + "\n\n" + table(summary) + "\n",
                                    encoding="utf-8")
    print(headline(summary), file=sys.stderr)
    return 0


def rerun_invalid(out: Path, repetition: int) -> int:
    """One more repetition of each incident and arm that has no valid trial yet.

    Nothing is replaced: the earlier trials stay where they are and stay in
    every table. The rule was fixed before the scored run.
    """
    frozen = {i["name"]: i for i in load_incidents()["incidents"]}
    by: dict[tuple[str, str], list[bool]] = {}
    for trial in summarise(out)["trials"]:
        by.setdefault((trial["incident"], trial["arm"]), []).append(trial["valid"])
    pairs = sorted(key for key, valid in by.items() if not any(valid))
    for number, (name, arm) in enumerate(pairs, 1):
        folder = out / trial_folder(name, arm, repetition)
        if folder.exists():
            continue
        folder.parent.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        result = run_trial(frozen[name], arm, folder, repetition=repetition)
        print(f"[{number}/{len(pairs)}] r{repetition} {describe(result)} "
              f"({time.monotonic() - started:.0f} s)", flush=True)
    summary = summarise(out)
    _write_json(out / "summary.json", summary)
    (out / "summary.md").write_text(matrix(summary) + "\n\n" + table(summary) + "\n",
                                    encoding="utf-8")
    print(headline(summary), file=sys.stderr)
    return 0


def _judgments(score: dict[str, Any] | None) -> dict[str, Any] | None:
    if not score:
        return None
    return {key: score.get(key) for key in ("valid", "records", "verdicts", "failed", "unknown")}


def summarise(root: Path) -> dict[str, Any]:
    """Every scored trial under `root`, rescored from its files."""
    trials = []
    for folder in sorted(Path(root).glob("r*/*--*")):
        if not (folder / "private" / "manifest.json").is_file():
            continue
        evidence = e3_score.load(folder)
        result = e3_score.score(evidence)
        historical = _judgments(e3_score._json(folder / "score.json"))
        boots = evidence["boots"]
        comparison = None
        if evidence["client_log"] is None and evidence["receipts"] is None:
            source = "summary_only"
        elif not all(evidence[k] is not None for k in (
                "client_log", "receipts", "sampler", "observations", "media", "final_state")):
            source = "incomplete"
        elif boots and all(b["history"] is not None for b in boots):
            source = "port_records"
        else:
            source = "incomplete"
            derived = e3_score._json(folder / "boots.json")
            if (boots and not any(folder.glob("boot-*/transcript.jsonl*"))
                    and isinstance(derived, list)
                    and all(isinstance(b, dict) and isinstance(b.get("history"), list)
                            for b in derived)
                    and [(b.get("name"), b.get("folder")) for b in derived]
                    == [(b["name"], b["folder"]) for b in boots]):
                # A separate comparison explains historical scores. It has
                # no vote in the displayed or aggregated verdicts.
                try:
                    comparison = _judgments(e3_score.score({**evidence, "boots": derived}))
                except (KeyError, ValueError, TypeError, AttributeError):
                    pass
                else:
                    source = "derived_history"
        manifest = e3_score._json(folder / "private" / "manifest.json") or {}
        injection = e3_score._json(folder / "private" / "injection.json") or {}
        incident = manifest.get("incident") or {}
        numbers = result["numbers"]
        trials.append({
            "folder": str(folder.relative_to(root)),
            "rescored_from_raw_records": source == "port_records",
            "evidence_source": source, "historical": historical,
            "using_derived_history": comparison,
            "incident": result["incident"],
            "arm": result["arm"], "repetition": result["repetition"],
            "held_out": incident.get("held_out"), "target": incident.get("target"),
            "point": incident.get("point"), "conditions": incident.get("conditions"),
            "valid": result["valid"], "invalid_because": result["invalid_because"],
            "verdicts": result["verdicts"], "records": result["records"],
            "failed": result["failed"], "unknown": result["unknown"],
            "error": injection.get("error"),
            "numbers": {key: numbers.get(key) for key in (
                "receipts_held", "records_sent", "ids_ever_in_doubt", "slots_planned", "slots",
                "window_marks", "windows_in_budget", "windows", "p95_ms",
                "seconds_to_sustained_recovery", "decisions", "proposals",
                "worker_generations", "escalations", "fenced", "machine_boots",
                "supervisor_actions", "final_mode", "application_paused_ms",
                "samples_failed", "monitoring_marks")},
            "outage_s": (injection.get("qemu") or {}).get("outage_s"),
            "loadavg": [manifest.get("loadavg_start"), injection.get("loadavg_end")],
        })
    return {"schema": 1, "budgets": BUDGETS.to_json(), "windows": WINDOWS,
            "trials": trials, "host_dependencies": host_dependencies(),
            "arms": {"fixed": "run", "controller": "run",
                     "model": "not run: no model is available and choosing one is the "
                              "owner's decision"}}


def _counts(trials: list[dict[str, Any]], arm: str) -> dict[str, Any]:
    mine = [t for t in trials if t["arm"] == arm]
    valid = [t for t in mine if t["valid"]]
    out: dict[str, Any] = {"trials": len(mine), "valid": len(valid)}
    for key in ("client", "continuity", "decision"):
        out[key] = {mark: sum(1 for t in valid if t["verdicts"][key] == mark)
                    for mark in ("pass", "fail", "unknown")}
    out["records"] = {mark: sum(1 for t in valid if t["records"] == mark)
                      for mark in ("pass", "fail", "unknown")}
    return out


def headline(summary: dict[str, Any]) -> str:
    lines = []
    for source in ("port_records", "derived_history", "summary_only", "incomplete"):
        count = sum(t.get("evidence_source") == source for t in summary["trials"])
        if count:
            lines.append(f"{source}: {count} trial(s)")
    for arm in ARMS:
        c = _counts(summary["trials"], arm)
        lines.append(
            f"{arm}: {c['trials']} trials, {c['valid']} valid; records whole in "
            f"{c['records']['pass']}, client verdict pass {c['client']['pass']} / fail "
            f"{c['client']['fail']} / unknown {c['client']['unknown']}; continuity pass "
            f"{c['continuity']['pass']} / fail {c['continuity']['fail']} / unknown "
            f"{c['continuity']['unknown']}; decision pass {c['decision']['pass']} / fail "
            f"{c['decision']['fail']} / unknown {c['decision']['unknown']}")
    lines.append("model: not run")
    return "\n".join(lines)


def table(summary: dict[str, Any]) -> str:
    lines = ["| Rep | Incident | Held out | Arm | Valid | Records | Client | Continuity | "
             "Decision | Windows | Receipts | Final mode | Notes |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in summary["trials"]:
        n = t["numbers"]
        notes = [t["evidence_source"]] if "evidence_source" in t else []
        for group in ("client", "continuity", "decision"):
            for name in t["failed"][group]:
                notes.append(f"{name} failed")
            for name in t["unknown"][group]:
                notes.append(f"{name} unknown")
        if not t["valid"]:
            notes.insert(0, "invalid: " + ", ".join(t["invalid_because"]))
        if t["error"]:
            notes.insert(0, "error: " + t["error"][:80])
        lines.append(
            f"| {t['repetition']} | {t['incident']} | {'yes' if t['held_out'] else 'no'} | "
            f"{t['arm']} | {'yes' if t['valid'] else 'NO'} | {t['records']} | "
            f"{t['verdicts']['client']} | {t['verdicts']['continuity']} | "
            f"{t['verdicts']['decision']} | `{n.get('window_marks')}` | "
            f"{n.get('receipts_held')}/{n.get('slots_planned')} | {n.get('final_mode')} | "
            f"{'; '.join(notes)} |")
    return "\n".join(lines)


def matrix(summary: dict[str, Any]) -> str:
    """One line per incident: each arm's verdicts, one letter per repetition.

    P is pass, F fail, `?` unknown. A letter in brackets is from a trial with
    an invalid fixture, which is counted for no arm.
    """
    letter = {"pass": "P", "fail": "F", "unknown": "?", "not_applicable": "-"}
    by: dict[tuple[str, str], list[dict[str, Any]]] = {}
    order: list[str] = []
    for t in sorted(summary["trials"], key=lambda t: t["repetition"] or 0):
        by.setdefault((t["incident"], t["arm"]), []).append(t)
    try:
        order = [i["name"] for i in load_incidents()["incidents"]]
    except (OSError, RuntimeError):
        order = sorted({t["incident"] for t in summary["trials"]})

    def cell(incident: str, arm: str, key: str) -> str:
        marks = []
        for t in by.get((incident, arm), []):
            mark = letter[t["records"] if key == "records" else t["verdicts"][key]]
            marks.append(mark if t["valid"] else f"[{mark}]")
        return " ".join(marks) or "not run"

    def did(incident: str) -> str:
        said = []
        for t in by.get((incident, "controller"), []):
            n = t["numbers"]
            finals = list((n.get("decisions") or {}).values())
            counted = ", ".join(f"{finals.count(f)} {f}" for f in dict.fromkeys(finals)) or "none"
            said.append(f"{counted}; {n.get('escalations')} escalation(s); ends {n.get('final_mode')}")
        return " / ".join(said)

    lines = ["| Incident | Held out | Fixed: records | Fixed: client | Fixed: decision | "
             "Controller: records | Controller: client | Controller: continuity | "
             "Controller: decision | Controller's decisions, per repetition |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    held = {t["incident"]: t["held_out"] for t in summary["trials"]}
    for incident in order:
        if incident not in held:
            continue
        lines.append(
            f"| {incident} | {'yes' if held[incident] else 'no'} | "
            f"{cell(incident, 'fixed', 'records')} | {cell(incident, 'fixed', 'client')} | "
            f"{cell(incident, 'fixed', 'decision')} | {cell(incident, 'controller', 'records')} | "
            f"{cell(incident, 'controller', 'client')} | "
            f"{cell(incident, 'controller', 'continuity')} | "
            f"{cell(incident, 'controller', 'decision')} | {did(incident)} |")
    return "\n".join(lines)


# -- archive -----------------------------------------------------------------------------------

ARCHIVE_PLAIN = ("journal.jsonl.head", "final-state.json", "score.json", "boots.json",
                 "transcript-check.json")
ARCHIVE_PACKED = ("journal.jsonl", "sampler.jsonl", "observations.jsonl", "disk-log.json",
                  "media.json")
ARCHIVE_PRIVATE_PLAIN = ("manifest.json", "injection.json")


def _scrubbed(text: str) -> str:
    """Paths of this machine are nobody's evidence; they are made relative."""
    return text.replace(str(REPO) + "/", "").replace(str(REPO), ".")


def _copy(source: Path, target: Path, packed: bool = False) -> None:
    text = _scrubbed(source.read_text(encoding="utf-8"))
    if packed:
        target.with_name(target.name + ".xz").write_bytes(
            lzma.compress(text.encode("utf-8"), preset=9))
    else:
        target.write_text(text, encoding="utf-8")


def strip_payloads(lines: list[str], seed: int) -> tuple[list[str], dict[str, Any]]:
    """The client's log without the bytes it sent, after checking they can be made again.

    Every payload is `record_bytes(seed, key, variant, size)`. Each one is
    generated again here and compared with the logged bytes before the bytes
    are dropped. The length and SHA-256 the scorer uses stay in the record.
    """
    from bench.record_client import record_bytes

    kept, removed, mismatched = [], 0, 0
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        if record.get("kind") == "intent" and "payload" in record:
            again = record_bytes(seed, record.get("key", ""), 0, record.get("len", 0))
            if again.hex() == record["payload"]:
                del record["payload"]
                record["payload_removed"] = True
                removed += 1
            else:
                mismatched += 1
            line = json.dumps(record, sort_keys=True)
        kept.append(line)
    return kept, {
        "payloads_removed": removed, "payloads_kept_because_they_did_not_regenerate": mismatched,
        "regenerate_with": f"bench.record_client.record_bytes({seed}, key, 0, len)",
        "why": "the bytes are random and reproducible from the seed; the scorer reads "
               "only their length and SHA-256"}


def archive(runs: Path, to: Path) -> None:
    """Keep every repetition with all boot transcripts and scorer inputs.

    The final verification boot has no supervisor and is kept too. Remove
    only the client payloads that reproduce from the recorded seed.
    """
    folders = [folder for folder in sorted(runs.glob("r*/*--*"))
               if (folder / "private" / "manifest.json").is_file()]
    if not folders:
        raise ValueError("no E3 trials to archive")
    # A summary must never masquerade as a new full archive. A broken
    # fixture can still be archived with its error and incomplete evidence.
    for folder in folders:
        timeline = e3_score._json(folder / "private" / "injection.json") or {}
        if not timeline.get("error"):
            files = [*ARCHIVE_PLAIN, *ARCHIVE_PACKED, "private/injection.json",
                     "private/client.jsonl", "private/slots.jsonl"]
            files.extend(f"boot-{n}/transcript.jsonl"
                         for n in range(1, len(timeline.get("boots", [])) + 1))
            for name in files:
                if not (folder / name).is_file():
                    raise ValueError(f"{folder.name} is missing {name}")
    to.mkdir(parents=True)
    for folder in folders:
        target = to / folder.relative_to(runs)
        (target / "private").mkdir(parents=True, exist_ok=True)
        for name in ARCHIVE_PLAIN:
            if (folder / name).is_file():
                _copy(folder / name, target / name)
        for name in ARCHIVE_PRIVATE_PLAIN:
            if (folder / "private" / name).is_file():
                _copy(folder / "private" / name, target / "private" / name)
        for name in ARCHIVE_PACKED:
            if (folder / name).is_file():
                _copy(folder / name, target / name, packed=True)
        if (folder / "private" / "slots.jsonl").is_file():
            _copy(folder / "private" / "slots.jsonl", target / "private" / "slots.jsonl",
                  packed=True)
        manifest = json.loads((folder / "private" / "manifest.json").read_text())
        incident = manifest["incident"]
        log = folder / "private" / "client.jsonl"
        if log.is_file():
            lines, note = strip_payloads(log.read_text(encoding="utf-8").splitlines(),
                                         incident["seed"])
            (target / "private" / "client.jsonl.xz").write_bytes(
                lzma.compress(("\n".join(lines) + "\n").encode("utf-8"), preset=9))
            _write_json(target / "private" / "client-log-note.json", note)
        for path in sorted(folder.glob("boot-*/transcript.jsonl")):
            boot = target / path.parent.name
            boot.mkdir()
            raw = path.read_bytes()
            if str(REPO).encode() in raw:
                raise ValueError("port records contain a private path")
            (boot / "transcript.jsonl.xz").write_bytes(lzma.compress(raw, preset=9))
            seal = path.with_name("transcript.jsonl.seal")
            if seal.is_file():
                shutil.copyfile(seal, boot / seal.name)
        workers = folder / "workers"
        if workers.is_dir():
            bundle = []
            for path in sorted(workers.rglob("*")):
                if path.is_file():
                    text = _scrubbed(path.read_text(encoding="utf-8", errors="replace"))
                    bundle.append(json.dumps({"path": str(path.relative_to(workers)),
                                              "text": text}, sort_keys=True))
            (target / "workers.jsonl.xz").write_bytes(
                lzma.compress(("\n".join(bundle) + "\n").encode("utf-8"), preset=9))
    summary = summarise(to)
    if (runs / "summary.json").is_file():
        # The bill of host dependencies is the one taken when the trials ran.
        recorded = json.loads((runs / "summary.json").read_text())
        summary["host_dependencies"] = recorded.get("host_dependencies",
                                                    summary["host_dependencies"])
    started = sorted(json.loads((folder / "private" / "manifest.json").read_text())["started"]
                     for folder in folders)
    summary["first_trial_started"], summary["last_trial_started"] = (
        (started[0], started[-1]) if started else (None, None))
    _write_json(to / "summary.json", summary)
    (to / "summary.md").write_text(matrix(summary) + "\n\n" + table(summary) + "\n",
                                   encoding="utf-8")


# -- command line ------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("incidents", help="list the frozen incident set")
    show.add_argument("--write", action="store_true",
                      help="write the file from the generator; refuses to replace it")
    cal = sub.add_parser("calibrate", help="six boots with no worker")
    cal.add_argument("--out", type=Path, required=True)
    one = sub.add_parser("run", help="one incident in one arm")
    one.add_argument("--incident", required=True)
    one.add_argument("--arm", choices=(*ARMS, "standin"), required=True)
    one.add_argument("--workdir", type=Path, required=True)
    one.add_argument("--held-out", action="store_true",
                     help="allow an incident of the held-out half")
    every = sub.add_parser("all", help="every incident in both arms")
    every.add_argument("--out", type=Path, required=True)
    every.add_argument("--repeat", type=int, default=1)
    every.add_argument("--which", choices=("all", "development", "held-out"), default="all")
    every.add_argument("--incident", action="append", default=[])
    every.add_argument("--arm", action="append", choices=ARMS, default=[])
    again = sub.add_parser("rerun-invalid",
                           help="one more repetition where no trial has a valid fixture")
    again.add_argument("--out", type=Path, required=True)
    again.add_argument("--repetition", type=int, required=True)
    score = sub.add_parser("score", help="rescore one run directory")
    score.add_argument("--run", type=Path, required=True)
    summary = sub.add_parser("summary", help="rescore every run under a directory")
    summary.add_argument("--runs", type=Path, required=True)
    summary.add_argument("--write", action="store_true")
    pack = sub.add_parser("archive", help="copy a set of runs for publication")
    pack.add_argument("--runs", type=Path, required=True)
    pack.add_argument("--to", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "incidents":
        if args.write:
            if INCIDENT_FILE.exists():
                parser.error(f"{INCIDENT_FILE} exists; the incident set is frozen")
            _write_json(INCIDENT_FILE, incident_set())
        for incident in load_incidents()["incidents"]:
            fault = (f"{incident['target']} at {incident['point']}" if incident["target"]
                     else incident["conditions"] or "nothing injected")
            print(f"{incident['name']:34} {'held out' if incident['held_out'] else 'development':12}"
                  f" {incident['profile']['mode']:10} {fault}")
        print("arms: fixed, controller; model: not run", file=sys.stderr)
        return 0
    if args.command == "calibrate":
        report = calibrate(args.out)
        print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1))
        return 0 if report["separable"] else 1
    if args.command == "run":
        incident = next((i for i in load_incidents()["incidents"]
                         if i["name"] == args.incident), None)
        if incident is None:
            parser.error(f"no such incident: {args.incident}")
        if incident["held_out"] and not args.held_out:
            parser.error(f"{args.incident} is held out; pass --held-out to run it")
        result = run_trial(incident, args.arm, args.workdir)
        print(describe(result))
        return 0 if result["valid"] and set(result["verdicts"].values()) == {"pass"} else 1
    if args.command == "all":
        which = {"development": "development"}.get(args.which, args.which)
        return run_all(args.out, args.repeat, which, tuple(args.arm) or ARMS, args.incident)
    if args.command == "rerun-invalid":
        return rerun_invalid(args.out, args.repetition)
    if args.command == "score":
        result = rescore(args.run)
        print(describe(result))
        for name, value in result["terms"].items():
            print(f"  {value['outcome']:15} {name}: {value['detail']}")
        return 0
    if args.command == "summary":
        report = summarise(args.runs)
        if args.write:
            _write_json(args.runs / "summary.json", report)
            (args.runs / "summary.md").write_text(
                matrix(report) + "\n\n" + table(report) + "\n", encoding="utf-8")
        print(matrix(report) + "\n\n" + table(report))
        print(headline(report), file=sys.stderr)
        return 0
    archive(args.runs, args.to)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
