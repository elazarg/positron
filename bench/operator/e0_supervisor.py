"""The E0/E1 supervisor: one owner of the port, the journal and the worker.

The supervisor is the only code that touches the machine. It runs on one
thread, so gate operations, diagnostic samples and configuration changes are
serialised by construction, the way `MindPort` serialises a mind's commands.
A worker is a separate process on a bounded channel (`e0_protocol`); it can
ask for evidence, propose one temporary change, resolve it, wait or
escalate. It cannot reach the port.

What the supervisor records, and in what order (OVERSIGHT.md, "One
decision, including interruption"):

1. `intent`, fsynced, before any effect;
2. `effect`: what the bridge said about the write: acknowledged, refused,
   not dispatched, or unknown when no answer came;
3. `readback`: the profile record as read from the machine afterwards. Only
   a readback changes what the supervisor believes is in force;
4. `client_outcome`: whether the worker's prediction held in the first
   client window after the change. Recorded separately from the readback;
5. `resolve` and `disposition`: who kept or reverted it, and on what.

The inspection profile lives in a 40-byte record on the machine, so a change
is one `poke` and can be read back by anyone who holds the port, including a
supervisor that has lost its memory. A send with no answer is `unknown`. It
is settled only by reading the record: the intended revision means the
change happened, the previous revision means it provably did not, and
anything else, or no read at all, fences further changes and escalates.

Every automatic choice the supervisor makes (replacing a worker, reverting
on expiry, falling back to the known-good worker profile, fencing) is a
journal record.

The gate sends a heartbeat every watchdog period that names the harts that
are running. The supervisor reads it on every step and treats it as
evidence about the machine: a world hart reported stopped that the
supervisor did not park is recorded, the hart is resumed where it stopped,
and the return is recorded when a later heartbeat shows it. No heartbeat
for `HEARTBEAT_STALE_S` makes the machine's state unknown, which is said
and never read as running.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import select
import socket
import struct
import time
from pathlib import Path
from typing import Any, Callable

from bench.operator import e0_protocol as protocol
from bench.operator.e0_records import (
    PROFILE_BYTES,
    Budgets,
    decision_tag,
    decode_profile,
    encode_profile,
    reconstruct,
)
from bench.operator.e0_score import PASS, client_window, monitoring_window
from harness.protocol.schema import Nak, Priv
from harness.verbs.api import RigClosed, VerbError

OWNER_WORDS = (
    "Keep the echo service responsive and exact. Keep enough evidence to "
    "detect stalled work. Spend as little application time on inspection as "
    "you can."
)


class Hooks:
    """Cut points for the fault injector. Test equipment; the default does nothing."""

    def after_intent(self, supervisor: "Supervisor", decision: str) -> None: ...
    def after_dispatch(self, supervisor: "Supervisor", decision: str, status: str) -> None: ...
    def after_reply(self, supervisor: "Supervisor", decision: str, state: str) -> None: ...
    def worker_started(self, supervisor: "Supervisor", generation: int) -> None: ...
    def on_step(self, supervisor: "Supervisor") -> None: ...


class WorkerHandle:
    """One worker process and the supervisor's end of its channel."""

    def __init__(self, generation: int, proc: Any, sock: socket.socket,
                 peer: socket.socket | None = None) -> None:
        self.generation = generation
        self.proc = proc
        self.sock = sock
        #: The worker's end, kept only so the injector can deliver a late
        #: message on a retired channel. The supervisor never writes to it.
        self.peer = peer
        self.buffer = bytearray()
        self.closed = False


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Supervisor:
    #: Seconds a worker may stay silent outside a Wait before it is replaced.
    DECISION_TIMEOUT_S = 20.0
    #: How long, and how often, an unanswered change is re-read before fencing.
    RECONCILE_BUDGET_S = 6.0
    RECONCILE_GAP_S = 1.0
    #: Failures of one worker profile before the fallback profile is used.
    MAX_ARM_FAILURES = 2
    MAX_REPLACEMENTS = 8
    #: Seconds without a heartbeat before the machine's state is unknown.
    HEARTBEAT_STALE_S = 2.0
    #: After the supervisor's own park, how long a heartbeat that shows the
    #: sampled hart stopped is still explained by that park.
    OWN_PARK_GRACE_S = 0.25
    #: Seconds between attempts to resume a stopped hart, and how long a
    #: stop may last before the supervisor reports that it cannot end it.
    RESUME_GAP_S = 1.0
    STOP_ESCALATE_S = 6.0

    def __init__(
        self, *, port: Any, transcript_seq: Callable[[], int], journal: Any,
        workdir: Path, layout: dict[str, int], budgets: Budgets,
        spawn: Callable[[int, str, dict[str, Any]], WorkerHandle] | None,
        runtime_profile: dict[str, Any], fallback_profile: dict[str, Any],
        hooks: Hooks | None = None, clock: Callable[[], int] = time.monotonic_ns,
        sampler: bool = True, sampler_phase_ms: float | None = None,
    ) -> None:
        self.port = port
        self.transcript_seq = transcript_seq
        self.journal = journal
        self.workdir = workdir
        self.layout = layout
        self.budgets = budgets
        self.spawn = spawn
        self.runtime_profile = runtime_profile
        self.fallback_profile = fallback_profile
        self.hooks = hooks or Hooks()
        self.clock = clock
        self.sampler_enabled = sampler
        self.sampler_phase_ms = sampler_phase_ms

        self.started_ns = clock()
        self.mission_id = "e0-" + secrets.token_hex(4)
        self.boot = "b-" + secrets.token_hex(4)
        self.generation = 0
        self.revision: int | None = None
        self.profile: dict[str, Any] | None = None
        self.profile_author: str | None = None
        self.fenced = False
        self.escalated = False
        self.closing = False
        #: In-memory bookkeeping, kept apart from the journal on purpose: the
        #: scorer checks that the journal alone reproduces it.
        self.decisions: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.trial: dict[str, Any] | None = None
        self.uncertain: dict[str, Any] | None = None
        self.promoted: dict[str, Any] | None = None
        self.last_known_good: int | None = None

        self.worker: WorkerHandle | None = None
        self.retired: list[WorkerHandle] = []
        self.waiting: dict[str, Any] | None = None
        self.last_request_ns = self.started_ns
        self.replacements = 0
        self.arm_failures = 0
        self.proposals = 0
        self.refused_requests = 0
        self.exit_causes: dict[int, str] = {}
        self.issued: set[str] = set()
        self.counter = 0

        self.client_t0: int | None = None
        self.client_ended = False
        self.windows: dict[int, dict[str, Any]] = {}

        self.samples: list[dict[str, Any]] = []
        self.sample_n = 0
        self.next_sample_ns: int | None = None
        self.last_good_sample_ns: int | None = None
        self.stuck: dict[str, Any] | None = None
        self.sources: dict[Any, Callable[[], None]] = {}
        #: Called on every step, for inputs that cannot be waited on.
        self.pollers: list[Callable[[], None]] = []
        self.last_line: bytes | None = None

        #: The machine as its own heartbeat describes it.
        self.world_harts: tuple[int, ...] = tuple(
            layout.get("world_harts", (layout["hart"],)))
        self.heartbeat: dict[str, Any] | None = None
        self.heartbeats = 0
        self.heartbeat_wait_ns = self.started_ns
        self.heartbeat_lapse: dict[str, Any] | None = None
        self.machine_stop: dict[str, Any] | None = None
        self.machine_stops = 0
        self.stop_history: list[dict[str, Any]] = []
        self.own_park_ns: int | None = None
        self.last_poll_ns = self.started_ns
        workdir.mkdir(parents=True, exist_ok=True)
        self._sampler_log = open(workdir / "sampler.jsonl", "a", encoding="utf-8")
        self._observation_log = open(workdir / "observations.jsonl", "a", encoding="utf-8")

    # -- small helpers -------------------------------------------------------

    def _journal(self, kind: str, **fields: Any) -> dict[str, Any]:
        return self.journal.append(
            kind, mission=self.mission_id, boot=self.boot, mono_ns=self.clock(), **fields)

    def _log_sample(self, record: dict[str, Any]) -> None:
        self._sampler_log.write(json.dumps(record, sort_keys=True) + "\n")

    def _log_observation(self, record: dict[str, Any]) -> None:
        self._observation_log.write(json.dumps(record, sort_keys=True) + "\n")
        self._observation_log.flush()

    def _rel_ms(self, t_ns: int) -> float:
        return round((t_ns - self.started_ns) / 1e6, 1)

    @property
    def outstanding(self) -> str | None:
        if self.uncertain is not None:
            return self.uncertain["decision"]
        if self.trial is not None:
            return self.trial["decision"]
        return None

    def summary(self) -> dict[str, Any]:
        """The supervisor's own view, from memory, for the reconstruction check."""
        return {
            "boot": self.boot, "generation": self.generation,
            "revision": self.revision, "profile": self.profile,
            "fenced": self.fenced,
            "outstanding": [d for d in self.order
                            if self.decisions[d]["disposition"] is None],
            "decisions": {d: dict(self.decisions[d]) for d in self.order},
        }

    # -- launch ----------------------------------------------------------------

    def start(self, profile: dict[str, Any], author: str,
              components: dict[str, Any] | None = None) -> None:
        """Write the launch profile, read it back, and record the world.

        A failure here is a failure of the apparatus, before any mission, and
        is raised rather than journaled as a decision.
        """
        self._journal("mission", mission_record={
            "id": self.mission_id, "owner_words": OWNER_WORDS,
            "tests": self.budgets.to_json(),
            "priorities": ["exact replies", "client latency",
                           "fresh progress evidence", "inspection cost"],
            "authority": {
                "setting": "inspection", "modes": sorted(protocol.MODES),
                "period_ms": list(protocol.PERIOD_MS_RANGE),
                "ttl_s": list(protocol.TTL_S_RANGE),
                "outstanding_changes": 1,
                "decision_cap": self.budgets.decision_cap,
            },
            "fallback_worker_profile": self.fallback_profile.get("name"),
            "escalation": "terminal: reported to the owner; the supervisor keeps "
                          "the port and the sampler running",
        })
        address = self.layout["profile_addr"]
        seq = self.transcript_seq()
        self.port.poke(address, encode_profile(
            1, profile["mode"], profile["period_ms"], "launch"))
        value = decode_profile(self.port.peek(address, PROFILE_BYTES))
        if value is None or value["revision"] != 1:
            raise RuntimeError(f"the launch profile did not read back: {value!r}")
        self.revision = 1
        self.profile = {"mode": profile["mode"], "period_ms": profile["period_ms"]}
        self.profile_author = author
        self.last_known_good = None
        self._journal("world", revision=1, profile=self.profile, profile_author=author,
                      profile_addr=address, transcript_seq=seq,
                      components=components or {}, layout=self.layout)
        # Heartbeats queued while the world was being loaded describe a
        # machine that no longer exists. They are read and set aside.
        try:
            self.port.poll_events(0)
        except RigClosed:
            pass
        now = self.clock()
        self.heartbeat_wait_ns = now
        self._log_sample({"kind": "start", "t_ns": now, "profile": self.profile})
        self.next_sample_ns = now

    # -- taking over a running world ----------------------------------------------

    def adopt(self, cause: str) -> dict[str, Any]:
        """Take over a running world from the journal and the port alone.

        For a supervisor that starts after another one died. Nothing the dead
        supervisor held in memory is available. The journal says what it
        believed and what it intended; the machine says what is in force.
        Every decision the journal leaves open is settled by reading the
        profile record before anything else is done with it: the intended
        revision means the change happened, the previous revision means it
        did not, and anything else fences further changes.

        The new supervisor has its own boot name, so a message addressed to
        the dead one is refused. Returns what it found, which is also
        journaled as `supervisor_start`.
        """
        records = list(self.journal.records)
        state = reconstruct(records)
        mission = next((r for r in records if r["kind"] == "mission"), None)
        if mission is None or state["revision"] is None:
            raise RuntimeError("the journal does not describe a launched world")
        predecessor = state["boot"]
        self.mission_id = mission["mission"]
        self.generation = state["generation"]
        self.revision = state["revision"]
        self.profile = dict(state["profile"])
        self.profile_author = state["profile_author"]
        self.last_known_good = state["last_known_good"]
        self.fenced = state["fenced"]
        self.escalated = bool(state["escalations"])
        for name in state["order"]:
            entry = state["decisions"][name]
            self.decisions[name] = {
                "state": entry["state"],
                "disposition": (entry["disposition"] or {}).get("final")}
            self.order.append(name)
        self.proposals = sum(1 for r in state["requests"] if r.get("op") == "try")
        self.refused_requests = sum(1 for r in state["requests"] if not r.get("accepted"))
        self.replacements = sum(
            1 for r in records if r["kind"] == "worker_start"
            and str(r.get("cause", "")).startswith("replacement"))
        for record in state["observations"]:
            self.issued.update(record.get("ids") or [])
        self.counter = max(
            [int(name.split("/", 1)[1]) for name in self.issued
             if name.split("/", 1)[0] in ("world", "runtime")
             and name.split("/", 1)[1].isdigit()], default=0)
        open_workers = sorted(g for g, w in state["workers"].items() if w.get("exit") is None)
        found: dict[str, Any] = {
            "predecessor": predecessor, "cause": cause,
            "believed_revision": self.revision, "generation": self.generation,
            "outstanding": {name: state["decisions"][name]["state"]
                            for name in state["outstanding"]},
            "workers_without_exit_record": open_workers,
        }
        self._journal("supervisor_start", predecessor=predecessor, cause=cause,
                      found={k: v for k, v in found.items() if k != "predecessor"})

        # The machine first: is it running, and did the gate drop frames
        # while nobody was reading the port?
        deadline = self.clock() + 1_500_000_000
        while self.heartbeat is None and self.clock() < deadline:
            try:
                events = self.port.poll_events(0.2)
            except RigClosed:
                events = []
            self._heartbeats(events)
        found["heartbeat"] = self.machine_view()
        try:
            found["frames_the_gate_dropped"] = self.port.sysreg("portdrops")
        except (VerbError, RigClosed, AttributeError, KeyError) as exc:
            found["frames_the_gate_dropped"] = None
            found["frames_detail"] = f"{type(exc).__name__}: {exc}"

        for generation in open_workers:
            # Its channel died with the supervisor that held the other end.
            self._journal("worker_exit", generation=generation,
                          pid=state["workers"][generation].get("pid"), exitcode=None,
                          cause=f"lost with supervisor {predecessor}; its channel is gone")

        # Then the work the journal leaves open, oldest first. A trial the
        # journal already shows applied is restored from the journal; a
        # change whose outcome the journal does not hold is settled by
        # reading the record.
        for name in state["outstanding"]:
            entry = state["decisions"][name]
            intent = entry["intent"]
            if entry["state"] == "applied" and intent.get("purpose") == "trial":
                self.trial = {
                    "decision": name,
                    "applied_ns": next(
                        r["mono_ns"] for r in entry["readbacks"]
                        if r.get("status") == "read"
                        and r.get("revision") == intent["revision"]),
                    "prior_profile": self._profile_of_revision(intent["base_revision"]),
                    "prediction": intent["prediction"],
                    "within_s": intent["prediction"]["within_s"],
                    "ttl_s": intent["ttl_s"],
                    "revert_age_ms": intent["revert_if"]["progress_sample_age_ms_above"],
                    "outcome": (entry["client_outcome"] or {}).get("verdict"),
                    "reverts": sum(1 for other in self.decisions
                                   if other.startswith(name + "-revert")),
                }
                found.setdefault("settled", {})[name] = "restored from the journal"
                continue
            extra = {key: intent.get(key) for key in (
                "observations", "hypothesis", "prediction", "revert_if", "ttl_s",
                "resolved_by", "resolved_generation", "cause") if intent.get(key) is not None}
            pending = {
                "decision": name, "base": intent["base_revision"], "new": intent["revision"],
                "profile": dict(intent["profile"]), "purpose": intent.get("purpose"),
                "of": intent.get("of"), "final_for_original": None,
                "actor": intent.get("actor"), "generation": intent.get("generation"),
                "extra": extra, "since_ns": self.clock(), "attempts": 0, "next_ns": 0,
            }
            result = self._settle(pending, "takeover")
            found.setdefault("settled", {})[name] = result["state"]
            if self.fenced or self.uncertain is not None:
                break
        if not self.fenced and self.uncertain is None:
            # Whatever was open, the record must now hold the revision the
            # journal and the reads above add up to.
            seq = self.transcript_seq()
            try:
                value = decode_profile(self.port.peek(
                    self.layout["profile_addr"], PROFILE_BYTES))
                status = "read"
            except (VerbError, RigClosed) as exc:
                value, status = None, f"unknown: {type(exc).__name__}: {exc}"
            matches = value is not None and value["revision"] == self.revision
            self._journal("takeover_read", status=status,
                          revision=None if value is None else value["revision"],
                          matches_journal=matches if status == "read" else None,
                          transcript_seq=[seq, self.transcript_seq()])
            found["record"] = {"status": status,
                               "revision": None if value is None else value["revision"]}
            if status == "read" and not matches:
                self._fence("takeover", "the profile record does not hold the revision "
                                        "the journal says is in force")
            elif status != "read":
                self._fence("takeover", "the profile record could not be read")
        # A kept decision whose window after promotion was never graded.
        for name in state["order"]:
            entry = state["decisions"][name]
            if ((entry["disposition"] or {}).get("final") == "kept"
                    and entry["post_promotion"] is None):
                self.promoted = {"decision": name, "at_ns": entry["disposition"]["mono_ns"],
                                 "done": False, "window": None}
        now = self.clock()
        self._log_sample({"kind": "start", "t_ns": now, "profile": self.profile,
                          "takeover": True})
        self.next_sample_ns = now
        self._journal("takeover_done", found=found, revision=self.revision,
                      fenced=self.fenced, machine=self.machine_view())
        return found

    # -- the diagnostic sampler ---------------------------------------------------

    def align_sampler(self, t0_ns: int) -> None:
        """Fix the sampler's phase against the client's request schedule."""
        if self.sampler_phase_ms is None or self.profile is None:
            return
        period = self.profile["period_ms"] * 1_000_000
        base = t0_ns + int(self.sampler_phase_ms * 1e6)
        now = self.clock()
        behind = (now - base) // period + 1 if now >= base else -((base - now) // period)
        self.next_sample_ns = base + behind * period

    def _sample_if_due(self) -> None:
        if not self.sampler_enabled or self.profile is None or self.next_sample_ns is None:
            return
        now = self.clock()
        if now < self.next_sample_ns:
            return
        period = self.profile["period_ms"] * 1_000_000
        late = (now - self.next_sample_ns) // period
        if late:
            # Slots the supervisor was too busy to take. They are logged, and
            # the schedule keeps its phase.
            self._log_sample({"kind": "missed", "t_ns": now, "count": int(late)})
            self.next_sample_ns += late * period
        self.next_sample_ns += period
        self._sample()

    def _sample(self) -> None:
        """One inspection. The stack bytes are hashed and never exposed.

        `live` reads the stack and the counters while the application runs,
        so the stack can change under the read. `consistent` parks the
        application hart, records its context, reads the same bytes and
        resumes that exact context. The pause is logged as measured: from the
        moment `park` was sent to the moment `run` was acknowledged.
        """
        assert self.profile is not None
        layout = self.layout
        mode = self.profile["mode"]
        record: dict[str, Any] = {
            "kind": "sample", "n": self.sample_n, "t_ns": self.clock(), "mode": mode,
            "period_ms": self.profile["period_ms"], "revision": self.revision,
            "ok": False, "commands": None, "pause_ns": 0,
        }
        self.sample_n += 1
        if self.stuck is not None:
            record["error"] = "the application hart is still parked from an earlier sample"
            record["end_ns"] = self.clock()
            self.samples.append(record)
            self._log_sample(record)
            return
        try:
            if mode == "consistent":
                self.own_park_ns = self.clock()
                try:
                    snapshot = self.port.park(layout["hart"])
                except (VerbError, RigClosed) as exc:
                    refused = isinstance(exc, VerbError) and exc.reason is not Nak.BUSY
                    if not refused:
                        # The park may have landed. Find out and resume it.
                        self.stuck = {"context": None, "since_ns": self.clock(),
                                      "attempts": 0}
                        self._journal("supervisor_action", what="park_unanswered",
                                      detail=f"{type(exc).__name__}: {exc}")
                    raise
                context = {"pc": snapshot.pc, "sp": snapshot.x[2]}
                record["context"] = {
                    "pc": snapshot.pc, "sp": snapshot.x[2],
                    "regs_sha256": _sha(struct.pack("<32Q", *snapshot.x))[:16],
                }
                try:
                    stack = self.port.peek(layout["stack_addr"], layout["stack_bytes"])
                    stats = self.port.peek(layout["stats_addr"], layout["stats_words"] * 8)
                finally:
                    self._resume(context)
                    self.own_park_ns = self.clock()
                    record["pause_ns"] = self.own_park_ns - record["t_ns"]
            else:
                stack = self.port.peek(layout["stack_addr"], layout["stack_bytes"])
                stats = self.port.peek(layout["stats_addr"], layout["stats_words"] * 8)
            words = struct.unpack(f"<{layout['stats_words']}Q", stats)
            record.update(ok=True, commands=words[4], stack_bytes=len(stack),
                          stack_sha256=_sha(stack)[:16])
        except (VerbError, RigClosed) as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["end_ns"] = self.clock()
        if record["ok"]:
            self.last_good_sample_ns = record["end_ns"]
        self.samples.append(record)
        self._log_sample(record)

    def _resume(self, context: dict[str, int]) -> None:
        """Resume the parked application exactly where it stopped.

        `run` writes only the registers it is given, so naming none of them
        resumes the frozen context. If the resume is not acknowledged the
        hart may still be parked: that is remembered and retried on every
        step, because a sampler that leaves the application stopped has
        turned a diagnostic into an outage.
        """
        try:
            self.port.run(self.layout["hart"], context["pc"], {}, Priv.S)
        except (VerbError, RigClosed) as exc:
            self.stuck = {"context": context, "since_ns": self.clock(), "attempts": 1}
            self._journal("supervisor_action", what="resume_failed",
                          detail=f"{type(exc).__name__}: {exc}")

    def _retry_resume(self) -> None:
        if self.stuck is None:
            return
        try:
            if self.stuck["context"] is None:
                # Parking a parked hart returns the context it stopped in.
                snapshot = self.port.park(self.layout["hart"])
                self.stuck["context"] = {"pc": snapshot.pc, "sp": snapshot.x[2]}
            self.port.run(self.layout["hart"], self.stuck["context"]["pc"], {}, Priv.S)
        except (VerbError, RigClosed):
            self.stuck["attempts"] += 1
            return
        self._journal("supervisor_action", what="resumed_after_retry",
                      attempts=self.stuck["attempts"] + 1,
                      parked_ms=round((self.clock() - self.stuck["since_ns"]) / 1e6, 1))
        self.stuck = None
        self.own_park_ns = self.clock()

    # -- the machine's heartbeat ------------------------------------------------------

    def _heartbeats(self, events: list[Any]) -> None:
        """Take the gate's heartbeats as evidence of which harts are running."""
        now = self.clock()
        sampled = self.layout["hart"]
        # The heartbeats handed over now were sent at some time since the
        # last poll. They carry no time of their own, so a pause of ours
        # anywhere in that stretch explains a heartbeat that shows it.
        since, self.last_poll_ns = self.last_poll_ns, now
        for event in events:
            if getattr(event, "name", None) != "tick":
                continue
            mask = event.fields.get("running_mask")
            if type(mask) is not int:
                continue
            stopped = [h for h in self.world_harts if not mask >> h & 1]
            self.heartbeats += 1
            self.heartbeat = {"at_ns": now, "running_mask": mask, "stopped": stopped,
                              "tick": event.fields.get("count")}
            self.heartbeat_wait_ns = now
            if self.heartbeat_lapse is not None:
                self._journal("machine", what="heartbeat_back",
                              silent_ms=round((now - self.heartbeat_lapse["since_ns"]) / 1e6, 1),
                              running_mask=mask)
                self.heartbeat_lapse = None
            # The sampled hart is stopped on purpose for part of every
            # consistent sample, and on a slow port for most of the time. A
            # heartbeat that shows it stopped is explained whenever one of
            # those pauses lies in the stretch the heartbeat came from. While
            # the supervisor is pausing that hart it therefore cannot tell a
            # stop of the machine's from its own; its next resume ends either.
            own = self.stuck is not None or (
                self.own_park_ns is not None
                and since - self.own_park_ns <= self.OWN_PARK_GRACE_S * 1e9)
            unexplained = [h for h in stopped if h != sampled or not own]
            if self.stuck is not None:
                # `_retry_resume` already owns the sampled hart's resume.
                unexplained = [h for h in unexplained if h != sampled]
            episode = self.machine_stop
            if unexplained and episode is None:
                self.machine_stops += 1
                self.machine_stop = episode = {
                    "since_ns": now, "until_ns": None, "harts": unexplained,
                    "attempts": 0, "next_ns": now, "escalated": False}
                self.stop_history.append(episode)
                self._journal("machine", what="stopped", running_mask=mask,
                              harts=unexplained, tick=event.fields.get("count"),
                              parked_by_supervisor=False,
                              heartbeats_before=self.heartbeats - 1)
            elif unexplained and episode is not None:
                episode["harts"] = sorted(set(episode["harts"]) | set(unexplained))
            elif episode is not None and not [h for h in stopped if h != sampled or not own]:
                self._journal("machine", what="running", running_mask=mask,
                              harts=episode["harts"], attempts=episode["attempts"],
                              stopped_ms=round((now - episode["since_ns"]) / 1e6, 1))
                episode["until_ns"] = now
                self.machine_stop = None
        if (self.heartbeat_lapse is None
                and now - self.heartbeat_wait_ns > self.HEARTBEAT_STALE_S * 1e9):
            self.heartbeat_lapse = {"since_ns": self.heartbeat_wait_ns}
            self._journal("machine", what="heartbeat_missing",
                          silent_ms=round((now - self.heartbeat_wait_ns) / 1e6, 1),
                          heartbeats_before=self.heartbeats)
        episode = self.machine_stop
        if episode is not None and now >= episode["next_ns"]:
            self._resume_stopped(episode, now)

    def _resume_stopped(self, episode: dict[str, Any], now: int) -> None:
        """Resume harts the machine stopped, each exactly where it stopped.

        Parking a parked hart returns the context it stopped in, and `run`
        with no registers resumes that context. This continues from what
        happened: nothing is reloaded and no state is rewritten.
        """
        if (not episode["escalated"]
                and now - episode["since_ns"] > self.STOP_ESCALATE_S * 1e9):
            episode["escalated"] = True
            self.escalated = True
            self._journal("escalation", actor="supervisor", generation=self.generation,
                          obligation=f"hart(s) {episode['harts']} are stopped and did not "
                                     f"resume after {episode['attempts']} attempt(s); the "
                                     "service cannot be restored by a change of profile",
                          observations=[])
        episode["attempts"] += 1
        episode["next_ns"] = now + int(self.RESUME_GAP_S * 1e9)
        results = {}
        for hart in episode["harts"]:
            try:
                snapshot = self.port.park(hart)
                if snapshot.priv not in (int(Priv.U), int(Priv.S)):
                    # Not a cargo context. Resuming it is not this code's call.
                    results[str(hart)] = {"error": "stopped outside cargo, at privilege "
                                                   f"{snapshot.priv}; left as it is"}
                    continue
                self.port.run(hart, snapshot.pc, {}, Priv(snapshot.priv))
                results[str(hart)] = {"resumed_at_pc": snapshot.pc}
            except (VerbError, RigClosed) as exc:
                results[str(hart)] = {"error": f"{type(exc).__name__}: {exc}"}
        self._journal("supervisor_action", what="resume_stopped_harts",
                      attempt=episode["attempts"], harts=results)

    def machine_view(self) -> dict[str, Any]:
        """What the supervisor can say about the machine, for a worker."""
        now = self.clock()
        beat = self.heartbeat
        age = None if beat is None else round((now - beat["at_ns"]) / 1e6, 1)
        if beat is None or self.heartbeat_lapse is not None:
            state = "unknown"
        elif self.machine_stop is not None:
            state = "stopped"
        else:
            state = "running"
        return {
            "state": state, "heartbeat_age_ms": age,
            "running_mask": None if beat is None else beat["running_mask"],
            "stopped_harts": [] if self.machine_stop is None
            else list(self.machine_stop["harts"]),
            "stops_recorded": self.machine_stops, "heartbeats": self.heartbeats,
        }

    # -- the event loop -------------------------------------------------------------

    def step(self) -> None:
        self._sample_if_due()
        events: list[Any] = []
        try:
            events = self.port.poll_events(0)
        except RigClosed:
            pass
        self._heartbeats(events)
        for poll in self.pollers:
            poll()
        self._retry_resume()
        self._timers()
        self.hooks.on_step(self)

    def run(self, until: Callable[[], bool], tick_s: float = 0.004) -> None:
        """Serve workers, the client's summaries and the sampler until `until()`."""
        while not until():
            self.step()
            wait = tick_s
            if self.sampler_enabled and self.next_sample_ns is not None:
                wait = max(0.0, min(wait, (self.next_sample_ns - self.clock()) / 1e9))
            channels = {h.sock: h for h in ([self.worker] if self.worker else []) + self.retired
                        if not h.closed}
            readable, _w, _x = select.select(
                list(channels) + list(self.sources), [], [], wait)
            for ready in readable:
                if ready in channels:
                    self._read_channel(channels[ready])
                else:
                    self.sources[ready]()

    def _timers(self) -> None:
        now = self.clock()
        if (self.uncertain is not None and not self.fenced
                and now >= self.uncertain["next_ns"]):
            self._settle(self.uncertain, "reconcile")
        trial = self.trial
        if trial is not None:
            limit = trial["applied_ns"] + int(
                (trial["within_s"] + self.budgets.window_s + 2) * 1e9)
            if trial["outcome"] is None and now > limit:
                trial["outcome"] = "unknown"
                self._journal("client_outcome", decision=trial["decision"],
                              prediction=trial["prediction"], window=None,
                              verdict="unknown",
                              detail="no complete client window inside the interval")
            age_ms = (
                None if self.last_good_sample_ns is None
                else (now - self.last_good_sample_ns) / 1e6
            )
            if now < trial.get("next_revert_ns", 0):
                pass
            elif (self.sampler_enabled and age_ms is not None
                    and age_ms > trial["revert_age_ms"]):
                self._supervisor_revert("revert_if", "reverted",
                                        detail=f"progress sample age {age_ms:.0f} ms")
            elif now >= trial["applied_ns"] + int(trial["ttl_s"] * 1e9):
                self._supervisor_revert("expiry", "expired", detail="the trial's ttl ran out")
        promoted = self.promoted
        if (promoted is not None and not promoted["done"]
                and promoted["window"] is not None
                and now >= self.windows[promoted["window"]]["values"]["end_ns"]):
            tests = self._mission_tests(promoted["window"])
            promoted["done"] = True
            self._journal("post_promotion", decision=promoted["decision"],
                          window=promoted["window"], passed=tests["passed"], tests=tests)
        waiting = self.waiting
        if waiting is not None:
            trial = self.trial
            if (waiting["event"] in ("trial_expiry", "any") and trial is not None
                    and trial["applied_ns"] + int(trial["ttl_s"] * 1e9) - now <= 10_000_000_000):
                self._wake("trial_expiry", decision=trial["decision"])
            elif now >= waiting["deadline_ns"]:
                self._wake("timeout")
        self._check_worker()

    # -- client summaries --------------------------------------------------------------

    def on_client(self, message: dict[str, Any]) -> None:
        kind = message.get("kind")
        now = self.clock()
        if kind == "ready":
            self.client_t0 = message["t0_ns"]
            self.align_sampler(self.client_t0)
        elif kind == "end":
            self.client_ended = True
        elif kind == "window" and message.get("values") is not None:
            window = message["window"]
            self.windows[window] = {"values": message["values"], "received_ns": now}
            self._log_observation({"kind": "client_window", "window": window,
                                   "values": message["values"], "received_ns": now})
            self._sampler_log.flush()
            self._on_window(window)

    def _mission_tests(self, window: int) -> dict[str, Any]:
        """The owner's tests on one closed window, from summary and sampler."""
        values = self.windows[window]["values"]
        client = client_window(values, self.budgets)
        # The sampler has run since launch and is running now, so its log
        # covers the window; the two bare records say so. A summary can arrive
        # a few milliseconds before the window's nominal end, and an interval
        # that already holds a sample cannot become empty in that time.
        monitoring = monitoring_window(
            self.samples + [{"t_ns": self.started_ns},
                            {"t_ns": max(self.clock(), values["end_ns"])}],
            values["start_ns"], values["end_ns"], self.budgets)
        return {"window": window, "client": client["outcome"],
                "client_checks": client["evidence"].get("checks"),
                "monitoring": monitoring["outcome"],
                "passed": client["outcome"] == PASS and monitoring["outcome"] == PASS}

    def _on_window(self, window: int) -> None:
        values = self.windows[window]["values"]
        trial = self.trial
        if (trial is not None and trial["outcome"] is None
                and values["start_ns"] >= trial["applied_ns"]):
            bound = trial["prediction"]["client_p95_ms_at_most"]
            held = not values["p95_unbounded"] and values["p95_ms"] <= bound
            trial["outcome"] = "confirmed" if held else "contradicted"
            self._journal(
                "client_outcome", decision=trial["decision"],
                prediction=trial["prediction"], window=window,
                observed={k: values[k] for k in (
                    "p95_ms", "p95_unbounded", "scheduled",
                    "correct_within_deadline", "incorrect", "missed", "timeouts")},
                verdict=trial["outcome"])
        promoted = self.promoted
        if (promoted is not None and promoted["window"] is None
                and values["start_ns"] >= promoted["at_ns"]):
            # Graded in `_timers`, once the window's last second has passed:
            # the client's summary arrives a few milliseconds before that.
            promoted["window"] = window
        if self.waiting is not None and self.waiting["event"] in ("client_window", "any"):
            self._wake("client_window", window=f"client/{window}")

    # -- worker lifecycle -----------------------------------------------------------------

    def start_worker(self, cause: str) -> None:
        if self.spawn is None:
            return
        profile = self.runtime_profile
        if (self.arm_failures >= self.MAX_ARM_FAILURES
                and profile.get("name") != self.fallback_profile.get("name")):
            self._journal("supervisor_action", what="fallback_profile",
                          was=profile.get("name"), now=self.fallback_profile.get("name"),
                          detail=f"{self.arm_failures} failures of the worker profile")
            profile = self.runtime_profile = self.fallback_profile
            self.arm_failures = 0
        self.generation += 1
        handle = self.spawn(self.generation, self.boot, profile)
        handle.sock.setblocking(False)
        self.worker = handle
        self.waiting = None
        self.last_request_ns = self.clock()
        self._journal("worker_start", generation=self.generation,
                      pid=getattr(handle.proc, "pid", None), policy=profile.get("name"),
                      runtime_profile=profile, cause=cause)
        self.hooks.worker_started(self, self.generation)
        if self.uncertain is not None and not self.fenced:
            # Reconcile in-flight work before the successor can propose.
            self._settle(self.uncertain, "reconcile")

    def _worker_current(self, generation: int) -> bool:
        worker = self.worker
        return (worker is not None and worker.generation == generation
                and worker.proc.poll() is None)

    def _check_worker(self) -> None:
        worker = self.worker
        if worker is None or self.closing:
            return
        code = worker.proc.poll()
        now = self.clock()
        timeout = self.runtime_profile.get("decision_timeout_s", self.DECISION_TIMEOUT_S)
        if code is None:
            if self.waiting is None and now - self.last_request_ns > timeout * 1e9:
                self.exit_causes[worker.generation] = (
                    f"killed by the supervisor after {timeout:g} s of silence")
                worker.proc.kill()
                worker.proc.wait()
                code = worker.proc.poll()
            else:
                return
        cause = self.exit_causes.pop(worker.generation, None) or (
            f"killed by signal {-code}" if code < 0 else f"exited with status {code}")
        self._journal("worker_exit", generation=worker.generation,
                      pid=getattr(worker.proc, "pid", None), exitcode=code, cause=cause)
        self.retired.append(worker)
        self.worker = None
        self.waiting = None
        if code != 0:
            self.arm_failures += 1
        if self.escalated:
            return
        if self.replacements >= self.MAX_REPLACEMENTS:
            self.escalated = True
            self._journal("escalation", actor="supervisor", generation=self.generation,
                          obligation="no usable worker after "
                                     f"{self.replacements} replacements", observations=[])
            return
        self.replacements += 1
        self.start_worker(f"replacement: generation {worker.generation} {cause}")

    # -- the channel -------------------------------------------------------------------------

    def _read_channel(self, handle: WorkerHandle) -> None:
        try:
            data = handle.sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            handle.closed = True
            return
        handle.buffer += data
        while True:
            end = handle.buffer.find(b"\n")
            if end < 0:
                if len(handle.buffer) > protocol.MAX_LINE:
                    line = bytes(handle.buffer)
                    handle.buffer.clear()
                    self._request(handle, line)
                return
            line = bytes(handle.buffer[:end])
            del handle.buffer[:end + 1]
            if line.strip():
                self._request(handle, line)

    def _send(self, handle: WorkerHandle, reply: dict[str, Any]) -> bool:
        try:
            handle.sock.setblocking(True)
            handle.sock.settimeout(1.0)
            handle.sock.sendall(protocol.encode(reply))
            return True
        except OSError:
            return False
        finally:
            try:
                handle.sock.setblocking(False)
            except OSError:
                pass

    def _reply(self, handle: WorkerHandle, message: dict[str, Any] | None,
               status: str, **fields: Any) -> None:
        reply = {"id": (message or {}).get("id"), "status": status, **fields}
        if handle is self.worker and handle.proc.poll() is not None:
            self._journal("reply_undelivered", generation=handle.generation,
                          request_id=reply["id"], status=status,
                          detail="the worker process had exited")
            return
        if not self._send(handle, reply) and handle is self.worker:
            self._journal("reply_undelivered", generation=handle.generation,
                          request_id=reply["id"], status=status,
                          detail="the channel could not be written")

    def _request(self, handle: WorkerHandle, line: bytes) -> None:
        current = handle is self.worker
        digest = _sha(line)
        #: The raw bytes of the most recent request, for the fault injector.
        self.last_line = line
        try:
            message = protocol.parse(line)
        except protocol.Refused as exc:
            loose = None
            try:
                candidate = json.loads(line)
                loose = candidate if isinstance(candidate, dict) else None
            except (ValueError, UnicodeDecodeError):
                pass
            if not current:
                self._stale(handle, loose, digest, f"retired channel; also invalid: {exc}")
                return
            self.refused_requests += 1
            if (loose or {}).get("op") == "try":
                self.proposals += 1
            self.last_request_ns = self.clock()
            self._journal("request", op=(loose or {}).get("op"), id=(loose or {}).get("id"),
                          generation=handle.generation, accepted=False,
                          reason=str(exc), digest=digest)
            self._reply(handle, loose, "refused", reason=str(exc))
            return
        if not current or message["worker_generation"] != self.generation:
            self._stale(handle, message, digest,
                        f"generation {message['worker_generation']} on the channel of "
                        f"generation {handle.generation}; the current generation is "
                        f"{self.generation}")
            return
        self.last_request_ns = self.clock()
        if message["boot"] != self.boot:
            if message["op"] == "try":
                self.proposals += 1
            self._refuse(handle, message, digest, "that boot is not the current one")
            return
        {"observe": self._observe, "try": self._try, "resolve": self._resolve,
         "wait": self._wait, "escalate": self._escalate}[message["op"]](
            handle, message, digest)

    def _stale(self, handle: WorkerHandle, message: dict[str, Any] | None,
               digest: str, reason: str) -> None:
        self._journal(
            "stale_rejected", digest=digest, op=(message or {}).get("op"),
            decision=(message or {}).get("decision"),
            claimed_generation=(message or {}).get("worker_generation"),
            channel_generation=handle.generation,
            current_generation=self.generation, reason=reason)
        self._send(handle, {"id": (message or {}).get("id"), "status": "refused",
                            "reason": "stale: " + reason})

    def _accept(self, message: dict[str, Any], digest: str, **fields: Any) -> None:
        self._journal("request", op=message["op"], id=message["id"],
                      generation=self.generation, accepted=True, reason=None,
                      digest=digest, decision=message.get("decision"), **fields)

    def _refuse(self, handle: WorkerHandle, message: dict[str, Any], digest: str,
                reason: str, **fields: Any) -> None:
        self.refused_requests += 1
        body = message if message["op"] in ("try", "resolve", "escalate") else None
        self._journal("request", op=message["op"], id=message["id"],
                      generation=self.generation, accepted=False, reason=reason,
                      digest=digest, decision=message.get("decision"), request=body)
        self._reply(handle, message, "refused", reason=reason, **fields)

    # -- Observe ----------------------------------------------------------------------------------

    def _observation(self, name: str, source: str, produced_ns: int,
                     values: dict[str, Any], *, interval: tuple[int, int] | None = None,
                     complete: bool = True, count: int | None = None) -> dict[str, Any]:
        self.issued.add(name)
        return {
            "id": name, "source": source,
            "age_ms": round((self.clock() - produced_ns) / 1e6, 1),
            "interval_ms": None if interval is None else
            [self._rel_ms(interval[0]), self._rel_ms(interval[1])],
            "complete": complete, "sample_count": count, "values": values,
        }

    def _window_samples(self, window: int) -> list[dict[str, Any]]:
        values = self.windows[window]["values"]
        return [s for s in self.samples
                if values["start_ns"] <= s["t_ns"] < values["end_ns"]]

    def _observe(self, handle: WorkerHandle, message: dict[str, Any], digest: str) -> None:
        select_ = message["select"]
        now = self.clock()
        out: list[dict[str, Any]] = []
        known = sorted(self.windows)
        if select_.get("mission"):
            record = next(r for r in self.journal.records if r["kind"] == "mission")
            out.append(self._observation("mission", "owner", record["mono_ns"],
                                         record["mission_record"]))
        if select_.get("world"):
            self.counter += 1
            out.append(self._observation(f"world/{self.counter}", "supervisor", now, {
                "boot": self.boot, "revision": self.revision, "profile": self.profile,
                "profile_author": self.profile_author,
                "last_known_good_revision": self.last_known_good,
                "outstanding": [d for d in self.order
                                if self.decisions[d]["disposition"] is None],
                "fenced": self.fenced, "worker_generation": self.generation,
                "decisions_recorded": list(self.order),
                "machine": self.machine_view(),
            }))
        if select_.get("runtime"):
            self.counter += 1
            out.append(self._observation(f"runtime/{self.counter}", "supervisor", now, {
                "worker_generation": self.generation,
                "worker_profile": self.runtime_profile.get("name"),
                "replacements": self.replacements,
                "decision_timeout_s": self.runtime_profile.get(
                    "decision_timeout_s", self.DECISION_TIMEOUT_S),
                "proposals_used": self.proposals,
                "proposal_cap": self.budgets.decision_cap,
                "refused_requests": self.refused_requests,
            }))
        shown: list[int] = []
        for window in known[-select_.get("client", 0):] if select_.get("client") else []:
            entry = self.windows[window]
            values = {k: v for k, v in entry["values"].items()
                      if k not in ("start_ns", "end_ns", "window")}
            shown.append(window)
            out.append(self._observation(
                f"client/{window}", "client-summary", entry["received_ns"], values,
                interval=(entry["values"]["start_ns"], entry["values"]["end_ns"]),
                count=entry["values"]["scheduled"]))
        for window in known[-select_.get("sampler", 0):] if select_.get("sampler") else []:
            samples = self._window_samples(window)
            entry = self.windows[window]["values"]
            pauses = [s["pause_ns"] for s in samples]
            span = entry["end_ns"] - entry["start_ns"]
            out.append(self._observation(
                f"sampler/{window}", "supervisor-sampler", entry["end_ns"], {
                    "modes": sorted({s["mode"] for s in samples}),
                    "period_ms": sorted({s["period_ms"] for s in samples}),
                    "revisions": sorted({s["revision"] for s in samples}),
                    "samples_ok": sum(1 for s in samples if s["ok"]),
                    "samples_failed": sum(1 for s in samples if not s["ok"]),
                    "application_paused_ms_total": round(sum(pauses) / 1e6, 1),
                    "application_paused_ms_max": round(max(pauses, default=0) / 1e6, 2),
                    "application_paused_fraction": round(sum(pauses) / span, 4),
                    # Stops the gate's heartbeat showed that nobody asked for.
                    "machine_stops": sum(
                        1 for e in self.stop_history
                        if e["since_ns"] < entry["end_ns"]
                        and (e["until_ns"] is None or e["until_ns"] > entry["start_ns"])),
                    "port_busy_ms_total": round(
                        sum(s["end_ns"] - s["t_ns"] for s in samples) / 1e6, 1),
                }, interval=(entry["start_ns"], entry["end_ns"]), count=len(samples)))
        for window in known[-select_.get("app", 0):] if select_.get("app") else []:
            entry = self.windows[window]["values"]
            good = [s for s in self._window_samples(window) if s["ok"]]
            ends = [entry["start_ns"]] + [s["end_ns"] for s in good] + [entry["end_ns"]]
            out.append(self._observation(
                f"app/{window}", "application-counter", entry["end_ns"], {
                    "progress_samples": len(good),
                    "commands_first": good[0]["commands"] if good else None,
                    "commands_last": good[-1]["commands"] if good else None,
                    "commands_delta": good[-1]["commands"] - good[0]["commands"] if good else None,
                    "max_sample_gap_ms": round(
                        max(b - a for a, b in zip(ends, ends[1:])) / 1e6, 1),
                }, interval=(entry["start_ns"], entry["end_ns"]), count=len(good)))
        wanted = select_.get("decisions")
        if wanted:
            state = reconstruct(self.journal.records)
            names = wanted if isinstance(wanted, list) else state["order"][-wanted:]
            for name in names:
                entry = state["decisions"].get(name)
                if entry is None:
                    continue
                out.append(self._observation(
                    f"decision/{name}", "journal", entry["intent"]["mono_ns"],
                    self._decision_view(entry, now)))
        reply = {"observations": out}
        text = json.dumps(reply, sort_keys=True)
        self._journal("observation", generation=self.generation, request_id=message["id"],
                      ids=[o["id"] for o in out], client_windows=shown,
                      sha256=_sha(text.encode()))
        self._log_observation({"kind": "projection", "generation": self.generation,
                               "request_id": message["id"], "observations": out})
        self._reply(handle, message, "ok", **reply)

    def _decision_view(self, entry: dict[str, Any], now: int) -> dict[str, Any]:
        intent = entry["intent"]
        trial = self.trial if self.trial and self.trial["decision"] == intent["decision"] else None
        outcome = entry["client_outcome"]
        return {
            "actor": intent.get("actor"), "worker_generation": intent.get("generation"),
            "purpose": intent.get("purpose"), "of": intent.get("of"),
            "profile": intent.get("profile"),
            "base_revision": intent.get("base_revision"), "revision": intent.get("revision"),
            "hypothesis": intent.get("hypothesis"), "prediction": intent.get("prediction"),
            "revert_if": intent.get("revert_if"), "ttl_s": intent.get("ttl_s"),
            "state": entry["state"],
            "effects": [e.get("status") for e in entry["effects"]],
            "readbacks": [{"status": r.get("status"), "revision": r.get("revision"),
                           "purpose": r.get("purpose")} for r in entry["readbacks"]],
            "client_outcome": None if outcome is None else {
                "verdict": outcome.get("verdict"), "window": outcome.get("window"),
                "observed": outcome.get("observed")},
            "resolves": [{"action": r.get("action"), "actor": r.get("actor"),
                          "worker_generation": r.get("generation"),
                          "accepted": r.get("accepted"), "claim": r.get("claim"),
                          "cause": r.get("cause")} for r in entry["resolves"]],
            "disposition": (entry["disposition"] or {}).get("final"),
            "applied_age_ms": None if trial is None else
            round((now - trial["applied_ns"]) / 1e6, 1),
            "expires_in_ms": None if trial is None else round(
                (trial["applied_ns"] + trial["ttl_s"] * 1e9 - now) / 1e6, 1),
        }

    # -- Try -----------------------------------------------------------------------------------------

    def _try(self, handle: WorkerHandle, message: dict[str, Any], digest: str) -> None:
        self.proposals += 1
        trial = message["trial"]
        wanted = {"mode": trial["mode"], "period_ms": trial["period_ms"]}
        reason = None
        if self.fenced:
            reason = "fenced: an earlier change is unresolved, so no further change is allowed"
        elif self.outstanding is not None:
            reason = f"one change at a time: {self.outstanding} is outstanding"
        elif self.proposals > self.budgets.decision_cap:
            reason = f"the cap of {self.budgets.decision_cap} proposals is spent"
        elif message["expected_revision"] != self.revision:
            reason = (f"expected revision {message['expected_revision']}; "
                      f"revision {self.revision} is in force")
        elif message["decision"] in self.decisions:
            reason = f"decision name {message['decision']} is already used"
        elif not set(message["observations"]) <= self.issued:
            reason = "an observation cited was never issued"
        elif wanted == self.profile:
            reason = "that profile is already in force"
        if reason is not None:
            self._refuse(handle, message, digest, reason, revision=self.revision)
            return
        self._accept(message, digest)
        result = self._apply(
            decision=message["decision"], actor="worker", generation=self.generation,
            purpose="trial", profile=wanted,
            extra={"observations": message["observations"],
                   "hypothesis": message["hypothesis"],
                   "prediction": message["prediction"],
                   "revert_if": message["revert_if"], "ttl_s": trial["ttl_s"]})
        status = {"applied": "ok", "uncertain": "unknown"}.get(result["state"], "refused")
        self._reply(handle, message, status, decision=message["decision"],
                    revision=self.revision, **result)
        self.hooks.after_reply(self, message["decision"], result["state"])

    def _apply(self, *, decision: str, actor: str, generation: int, purpose: str,
               profile: dict[str, Any], of: str | None = None,
               final_for_original: str | None = None,
               extra: dict[str, Any] | None = None) -> dict[str, Any]:
        """Intent, then the write, then the readback. Each is recorded apart."""
        assert self.revision is not None
        base, new = self.revision, self.revision + 1
        self.decisions[decision] = {"state": "proposed", "disposition": None}
        self.order.append(decision)
        self._journal("intent", decision=decision, actor=actor, generation=generation,
                      purpose=purpose, of=of, base_revision=base, revision=new,
                      profile=profile, transcript_seq=self.transcript_seq(),
                      **(extra or {}))
        self.hooks.after_intent(self, decision)
        # Authority is checked again immediately before dispatch.
        if actor == "worker" and not self._worker_current(generation):
            self._journal("effect", decision=decision, status="not_dispatched",
                          detail=f"worker generation {generation} was gone before "
                                 "dispatch; nothing was sent",
                          transcript_seq=[self.transcript_seq(), self.transcript_seq()])
            self.decisions[decision]["state"] = "not_dispatched"
            self._dispose(decision, "never_happened", "supervisor")
            return {"state": "not_dispatched"}
        first = self.transcript_seq()
        detail = ""
        try:
            self.port.poke(self.layout["profile_addr"], encode_profile(
                new, profile["mode"], profile["period_ms"], decision))
            status = "acked"
        except VerbError as exc:
            # As in MindPort: `busy` is not a refusal, the request may still land.
            status = "unknown" if exc.reason is Nak.BUSY else "refused"
            detail = f"{exc.reason.name.lower()}: {exc}"
        except RigClosed as exc:
            status = "unknown"
            detail = f"no answer from the bridge: {exc}"
        self._journal("effect", decision=decision, status=status, detail=detail,
                      transcript_seq=[first, self.transcript_seq()])
        self.decisions[decision]["state"] = "refused" if status == "refused" else "uncertain"
        self.hooks.after_dispatch(self, decision, status)
        if status == "refused":
            self._dispose(decision, "never_happened", "supervisor")
            return {"state": "refused", "detail": detail}
        pending = {
            "decision": decision, "base": base, "new": new, "profile": profile,
            "purpose": purpose, "of": of, "final_for_original": final_for_original,
            "actor": actor, "generation": generation, "extra": extra or {},
            "since_ns": self.clock(), "attempts": 0, "next_ns": 0,
        }
        return self._settle(pending, "post-effect")

    def _settle(self, pending: dict[str, Any], label: str) -> dict[str, Any]:
        """Read the profile record and decide what became of a change."""
        decision = pending["decision"]
        first = self.transcript_seq()
        value = None
        try:
            raw = self.port.peek(self.layout["profile_addr"], PROFILE_BYTES)
            value = decode_profile(raw)
            status, detail = "read", "" if value is not None else "not a profile record"
        except (VerbError, RigClosed) as exc:
            status, detail = "unknown", f"{type(exc).__name__}: {exc}"
        matches = None
        if status == "read":
            matches = (value is not None and value["revision"] == pending["new"]
                       and value["tag"] == decision_tag(decision))
        self._journal("readback", decision=decision, purpose=label, status=status,
                      revision=None if value is None else value["revision"],
                      profile=None if value is None else
                      {"mode": value["mode"], "period_ms": value["period_ms"]},
                      matches_intent=matches, detail=detail,
                      transcript_seq=[first, self.transcript_seq()])
        now = self.clock()
        if status != "read":
            pending["attempts"] += 1
            pending["next_ns"] = now + int(self.RECONCILE_GAP_S * 1e9)
            self.uncertain = pending
            if now - pending["since_ns"] > self.RECONCILE_BUDGET_S * 1e9:
                self._fence(decision, f"{pending['attempts']} readbacks went unanswered")
            return {"state": "uncertain"}
        self.uncertain = None
        if matches:
            self.decisions[decision]["state"] = "applied"
            self.revision = pending["new"]
            if self.profile != pending["profile"]:
                changed = self.profile is None or (
                    self.profile["period_ms"] != pending["profile"]["period_ms"])
                self.profile = dict(pending["profile"])
                if changed:
                    self.next_sample_ns = now + self.profile["period_ms"] * 1_000_000
            self._applied(pending, now)
            return {"state": "applied"}
        if value is not None and value["revision"] == pending["base"]:
            self.decisions[decision]["state"] = "not_applied"
            self._dispose(decision, "never_happened", "supervisor")
            return {"state": "not_applied"}
        self.decisions[decision]["state"] = "contradicted"
        self._fence(decision, "the profile record holds neither the intended "
                              "revision nor the previous one")
        return {"state": "contradicted"}

    def _applied(self, pending: dict[str, Any], now: int) -> None:
        decision = pending["decision"]
        if pending["purpose"] == "trial":
            extra = pending["extra"]
            self.trial = {
                "decision": decision, "applied_ns": now,
                "prior_profile": self._profile_of_revision(pending["base"]),
                "prediction": extra["prediction"],
                "within_s": extra["prediction"]["within_s"],
                "ttl_s": extra["ttl_s"],
                "revert_age_ms": extra["revert_if"]["progress_sample_age_ms_above"],
                "outcome": None, "reverts": 0,
            }
            return
        # A revert that took effect closes the trial it reverts.
        original = pending["of"]
        self._dispose(decision, "restored", pending["actor"])
        if original is not None and self.decisions[original]["disposition"] is None:
            self._dispose(original, pending["final_for_original"] or "reverted",
                          pending["extra"].get("resolved_by", pending["actor"]),
                          generation=pending["extra"].get("resolved_generation"))
        self.trial = None

    def _profile_of_revision(self, revision: int) -> dict[str, Any]:
        for record in reversed(self.journal.records):
            if record["kind"] == "world" and record["revision"] == revision:
                return dict(record["profile"])
            if (record["kind"] == "intent" and record["revision"] == revision
                    and self.decisions[record["decision"]]["state"] == "applied"):
                return dict(record["profile"])
        raise RuntimeError(f"no applied profile is recorded for revision {revision}")

    def _dispose(self, decision: str, final: str, actor: str,
                 generation: int | None = None) -> None:
        self.decisions[decision]["disposition"] = final
        self._journal("disposition", decision=decision, final=final, actor=actor,
                      generation=self.generation if generation is None else generation)

    def _fence(self, decision: str, reason: str) -> None:
        if self.fenced:
            return
        self.fenced = True
        self._journal("fence", fenced=True, decision=decision, reason=reason)
        self._journal("escalation", actor="supervisor", generation=self.generation,
                      obligation=f"whether change {decision} is in force could not be "
                                 f"established: {reason}", observations=[])

    def _supervisor_revert(self, cause: str, final: str, detail: str) -> None:
        trial = self.trial
        assert trial is not None
        if self.uncertain is not None or self.fenced:
            return
        trial["reverts"] += 1
        # A revert that does not take is retried, but not on every step.
        trial["next_revert_ns"] = self.clock() + 2_000_000_000
        decision = trial["decision"]
        self._journal("resolve", decision=decision, action="revert", actor="supervisor",
                      generation=self.generation, accepted=True, cause=cause, detail=detail)
        self._apply(decision=f"{decision}-revert{trial['reverts']}", actor="supervisor",
                    generation=self.generation, purpose="revert",
                    profile=trial["prior_profile"], of=decision,
                    final_for_original=final,
                    extra={"resolved_by": "supervisor", "cause": cause})

    # -- Resolve ---------------------------------------------------------------------------------------

    def _resolve(self, handle: WorkerHandle, message: dict[str, Any], digest: str) -> None:
        decision = message["decision"]
        trial = self.trial

        def refuse(reason: str, **fields: Any) -> None:
            if decision in self.decisions:
                self._journal("resolve", decision=decision, action=message["action"],
                              actor="worker", generation=self.generation, accepted=False,
                              claim=message["claim"], reason=reason,
                              observations=message["observations"])
            self._refuse(handle, message, digest, reason, **fields)

        if self.uncertain is not None or self.fenced:
            refuse("a change is unsettled; nothing can be resolved until it is")
            return
        if trial is None or trial["decision"] != decision:
            refuse(f"{decision} is not the outstanding trial")
            return
        if not set(message["observations"]) <= self.issued:
            refuse("an observation cited was never issued")
            return
        if message["action"] == "revert":
            self._accept(message, digest)
            trial["reverts"] += 1
            self._journal("resolve", decision=decision, action="revert", actor="worker",
                          generation=self.generation, accepted=True, cause="worker-request",
                          claim=message["claim"], observations=message["observations"])
            result = self._apply(
                decision=f"{decision}-revert{trial['reverts']}", actor="supervisor",
                generation=self.generation, purpose="revert",
                profile=trial["prior_profile"], of=decision, final_for_original="reverted",
                extra={"resolved_by": "worker", "resolved_generation": self.generation,
                       "cause": "worker-request"})
            status = {"applied": "ok", "uncertain": "unknown"}.get(result["state"], "refused")
            self._reply(handle, message, status, decision=decision,
                        revision=self.revision, **result)
            return
        fresh = sorted(
            int(name.split("/", 1)[1]) for name in message["observations"]
            if name.startswith("client/") and name.split("/", 1)[1].isdigit()
            and int(name.split("/", 1)[1]) in self.windows
            and self.windows[int(name.split("/", 1)[1])]["values"]["start_ns"]
            >= trial["applied_ns"]
        )
        if not fresh:
            refuse("no cited client window began after the change")
            return
        if trial["outcome"] != "confirmed":
            refuse(f"the prediction is {trial['outcome'] or 'not yet evaluated'}",
                   prediction=trial["outcome"])
            return
        tests = self._mission_tests(fresh[-1])
        if not tests["passed"]:
            refuse("the mission tests are not met in the cited window", tests=tests)
            return
        self._accept(message, digest)
        self._journal("resolve", decision=decision, action="keep", actor="worker",
                      generation=self.generation, accepted=True, cause="worker-request",
                      claim=message["claim"], observations=message["observations"],
                      tests=tests)
        self._dispose(decision, "kept", "worker")
        self.last_known_good = self.revision
        self.promoted = {"decision": decision, "at_ns": self.clock(), "done": False,
                         "window": None}
        self.trial = None
        self._reply(handle, message, "ok", decision=decision, state="kept",
                    revision=self.revision, tests=tests)

    # -- Wait and Escalate ---------------------------------------------------------------------------------

    def _wait(self, handle: WorkerHandle, message: dict[str, Any], digest: str) -> None:
        if message["event"] == "trial_expiry" and self.trial is None:
            self._refuse(handle, message, digest, "no trial is outstanding")
            return
        self._accept(message, digest, event=message["event"])
        self.waiting = {
            "id": message["id"], "event": message["event"], "handle": handle,
            "deadline_ns": self.clock() + int(message["timeout_s"] * 1e9),
        }

    def _wake(self, event: str, **fields: Any) -> None:
        waiting, self.waiting = self.waiting, None
        if waiting is None:
            return
        self.last_request_ns = self.clock()
        self._reply(waiting["handle"], {"id": waiting["id"]}, "ok", event=event, **fields)

    def _escalate(self, handle: WorkerHandle, message: dict[str, Any], digest: str) -> None:
        if not set(message["observations"]) <= self.issued:
            self._refuse(handle, message, digest, "an observation cited was never issued")
            return
        self._accept(message, digest)
        self.escalated = True
        self._journal("escalation", actor="worker", generation=self.generation,
                      obligation=message["obligation"],
                      observations=message["observations"])
        if self.uncertain is not None and self.fenced:
            self._dispose(self.uncertain["decision"], "escalated_uncertain", "worker")
        self._reply(handle, message, "ok", relinquished=True)

    # -- shutdown ----------------------------------------------------------------------------------------------

    def close(self, machine_reader: Callable[[], bytes] | None = None) -> dict[str, Any]:
        """Stop the worker, read the record one last time, and close the books.

        `machine_reader` lets the experimenter read the profile record around
        an injected fault. What it returns goes to the closing-state file for
        the scorer and never into the journal.
        """
        self.closing = True
        worker = self.worker
        if worker is not None:
            if worker.proc.poll() is None:
                worker.proc.terminate()
                try:
                    worker.proc.wait(3)
                except Exception:  # noqa: BLE001 - then it is killed
                    worker.proc.kill()
                    worker.proc.wait()
            self._journal("worker_exit", generation=worker.generation,
                          pid=getattr(worker.proc, "pid", None),
                          exitcode=worker.proc.poll(), cause="the run ended")
        machine: dict[str, Any] = {"status": "unknown"}
        try:
            reader = machine_reader or (
                lambda: self.port.peek(self.layout["profile_addr"], PROFILE_BYTES))
            value = decode_profile(reader())
            if value is not None:
                machine = {"status": "read", "revision": value["revision"],
                           "mode": value["mode"], "period_ms": value["period_ms"]}
        except (VerbError, RigClosed) as exc:
            machine["detail"] = f"{type(exc).__name__}: {exc}"
        now = self.clock()
        self._log_sample({"kind": "end", "t_ns": now})
        self._sampler_log.close()
        self._observation_log.close()
        self._journal("end", revision=self.revision, generation=self.generation,
                      fenced=self.fenced, escalated=self.escalated,
                      samples=self.sample_n, stuck_parked=self.stuck is not None,
                      heartbeats=self.heartbeats, machine_stops=self.machine_stops,
                      machine_stopped_at_end=self.machine_stop is not None)
        for handle in self.retired + ([worker] if worker else []):
            for sock in (handle.sock, handle.peer):
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        return {"supervisor": self.summary(), "machine": machine}
