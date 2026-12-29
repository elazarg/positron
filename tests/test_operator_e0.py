"""The E0/E1 runner: channel, supervisor, worker policy, adapter and live cases.

Three layers. The protocol, the supervisor and the policy are tested against a
fake port and a fake clock. The worker process, the adapter and the injector
are tested with real processes and real kills against the same fake port.
The last class boots QEMU and is skipped under POSITRON_NO_QEMU.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from bench import operator_e0
from bench.operator import e0_client, e0_score, e0_worker
from bench.operator import e0_protocol as protocol
from bench.operator.e0_records import (
    Budgets,
    decode_profile,
    encode_profile,
    reconstruct,
    summary_state,
)
from bench.operator.e0_supervisor import (
    Hooks,
    Supervisor,
    WorkerHandle,
    shadow_constraints,
)
from bench.operator.local_agent import Journal, inspect_journal
from harness.protocol.codec import Snapshot
from harness.protocol.schema import Nak
from harness.verbs.api import Event, RigClosed, VerbError
from tests.live_timing import operator_timing

NO_QEMU = bool(os.environ.get("POSITRON_NO_QEMU"))
REPO = Path(__file__).resolve().parents[1]
S = 1_000_000_000
PROFILE, STATS, STACK = 0x8173_8000, 0x8030_0000, 0x8171_F010
LAYOUT = {"profile_addr": PROFILE, "stats_addr": STATS, "stats_words": 7,
          "stack_addr": STACK, "stack_bytes": 4080, "hart": 3, "world_harts": [1, 2, 3]}
INTRUSIVE = {"mode": "consistent", "period_ms": 50}
LIVE = {"mode": "live", "period_ms": 50}
BUDGETS = Budgets(p95_ms=5.0)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000 * S

    def __call__(self) -> int:
        self.now += 1_000  # strictly increasing, like the real one
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += int(seconds * S)


class Died(BaseException):
    """Stands for SIGKILL: nothing after this point runs in the old supervisor."""


class FakePort:
    """A machine with a profile record, a counter and a hart that can be parked.

    `plan[verb]` is a list of faults consumed one call at a time. For `poke`:
    "lost" (never lands), "reply-lost" (lands, no answer), "refused". For
    `peek_profile`, `park` and `run`: "lost".
    """

    def __init__(self) -> None:
        self.record = bytes(40)
        self.commands = 0
        self.parked = False
        self.seq = 0
        self.calls: list[tuple[str, int | None]] = []
        self.plan: dict[str, list[str | None]] = {}
        self.profile_pokes = 0
        #: How long one park-to-resume takes: on the fake clock when one is
        #: attached, otherwise in real time.
        self.park_time = 0.004
        self.clock: Any = None
        #: The gate's heartbeat. `mask` is what the next heartbeats report;
        #: `beating` False is a gate that has gone quiet. `stopped` are harts
        #: the machine itself stopped, which stay stopped until resumed.
        self.beating = True
        self.stopped: set[int] = set()
        self.ticks = 0
        self.unresumable: set[int] = set()
        #: Masks for the next heartbeats, whatever the harts are doing.
        self.masks: list[int] = []

    def _fault(self, verb: str) -> str | None:
        self.seq += 1
        queue = self.plan.get(verb)
        return queue.pop(0) if queue else None

    def poke(self, addr: int, data: bytes) -> None:
        fault = self._fault("poke")
        self.calls.append(("poke", addr))
        if fault == "refused":
            raise VerbError(Nak.BAD_ARGS, "refused")
        if fault == "busy":
            raise VerbError(Nak.BUSY, "busy")
        if fault == "lost":
            raise RigClosed("poke got no answer")
        if addr == PROFILE:
            self.record = bytes(data)
            self.profile_pokes += 1
        if fault == "die":
            raise Died("the supervisor process dies here, after the write landed")
        if fault == "reply-lost":
            raise RigClosed("poke got no answer")

    def peek(self, addr: int, length: int) -> bytes:
        self.calls.append(("peek", addr))
        if addr == PROFILE:
            if self._fault("peek_profile") == "lost":
                raise RigClosed("peek got no answer")
            return self.record
        if self._fault("peek") == "lost":
            raise RigClosed("peek got no answer")
        if addr == STATS:
            if not self.parked:
                self.commands += 5
            return struct.pack("<7Q", 1, 0, 0, 0, self.commands, 0, 0)
        return b"\xAA" * length

    def park(self, hart: int) -> Snapshot:
        self.calls.append(("park", hart))
        if hart != 3 or hart in self.stopped:
            # A hart the machine stopped: its context, and nothing changes.
            self.seq += 1
            return Snapshot(tuple([0] * 32), 0x8020_0000 + hart, 1, {})
        fault = self._fault("park")
        if fault == "refused":
            raise VerbError(Nak.BAD_HART, "refused")
        self.parked = True
        if self.clock is not None:
            self.clock.advance(self.park_time)
        else:
            time.sleep(self.park_time)
        if fault == "lost":
            raise RigClosed("park got no answer")
        return Snapshot(tuple([0, 0, 0x8171_FF00] + [0] * 29), 0x8040_1234, 1, {})

    def run(self, hart: int, pc: int, regs: Any, priv: Any) -> None:
        self.calls.append(("run", pc))
        if hart != 3 or hart in self.stopped:
            self.seq += 1
            if hart not in self.unresumable:
                self.stopped.discard(hart)
            return
        if self._fault("run") == "lost":
            raise RigClosed("run got no answer")
        self.parked = False
        self.commands += 5

    def poll_events(self, timeout: float = 0.0) -> list:
        if not self.beating:
            return []
        self.ticks += 1
        mask = 0b1110
        for hart in self.stopped:
            mask &= ~(1 << hart)
        if self.masks:
            mask = self.masks.pop(0)
        return [Event("tick", {"count": self.ticks, "running_mask": mask})]


class FakeProc:
    _next = 4000

    def __init__(self) -> None:
        FakeProc._next += 1
        self.pid = FakeProc._next
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9

    def terminate(self) -> None:
        self.returncode = -15

    def wait(self, timeout: float | None = None) -> int | None:
        return self.returncode


def stats(window: int, t0: int, p95: float, **over: Any) -> dict[str, Any]:
    values = {
        "window": window, "start_ns": t0 + window * 5 * S,
        "end_ns": t0 + (window + 1) * 5 * S, "scheduled": 500, "answered": 500,
        "correct_within_deadline": 500, "incorrect": 0, "missed": 0, "timeouts": 0,
        "p95_ms": p95, "p95_unbounded": False, "max_ms": p95,
    }
    values.update(over)
    return values


class Bench:
    """A supervisor on a fake port with one fake worker on a real socket pair."""

    def __init__(self, directory: Path, profile: dict[str, Any] = INTRUSIVE,
                 hooks: Hooks | None = None, start_worker: bool = True,
                 **supervisor: Any) -> None:
        self.clock = Clock()
        self.port = FakePort()
        self.port.clock = self.clock
        self.journal = Journal(directory / "journal.jsonl", mode="create")
        self.ends: dict[int, socket.socket] = {}
        self.ids = 0
        self.sup = Supervisor(
            port=self.port, transcript_seq=lambda: self.port.seq, journal=self.journal,
            workdir=directory, layout=LAYOUT, budgets=BUDGETS, spawn=self.spawn,
            **{"runtime_profile": {"name": "scripted", "decision_timeout_s": 20},
               "process_stats": lambda pid: None, **supervisor},
            fallback_profile={"name": "fallback", "decision_timeout_s": 20},
            hooks=hooks, clock=self.clock)
        self.sup.start(profile, "experimenter-fixture")
        self.t0 = self.clock.now
        self.sup.on_client({"kind": "ready", "t0_ns": self.t0})
        if start_worker:
            self.sup.start_worker("mission start")

    def spawn(self, generation: int, boot: str, profile: dict[str, Any]) -> WorkerHandle:
        ours, theirs = socket.socketpair()
        theirs.setblocking(False)
        self.ends[generation] = theirs
        return WorkerHandle(generation, FakeProc(), ours, theirs)

    def kinds(self, since: int = 0) -> list[str]:
        return [r["kind"] for r in self.journal.records[since:]]

    def last(self, kind: str) -> dict[str, Any]:
        return [r for r in self.journal.records if r["kind"] == kind][-1]

    def advance(self, seconds: float) -> None:
        for _ in range(round(seconds / 0.05)):
            self.clock.advance(0.05)
            self.sup.step()

    def window(self, window: int, p95: float, **over: Any) -> None:
        end = self.t0 + (window + 1) * 5 * S
        if self.clock.now < end:
            self.advance((end - self.clock.now) / S)
        self.sup.on_client({"kind": "window", "window": window,
                            "values": stats(window, self.t0, p95, **over)})

    def raw(self, line: bytes, generation: int | None = None) -> list[dict[str, Any]]:
        generation = self.sup.generation if generation is None else generation
        end = self.ends[generation]
        end.sendall(line + b"\n")
        handle = next(h for h in [self.sup.worker, *self.sup.retired]
                      if h is not None and h.generation == generation)
        self.sup._read_channel(handle)
        return self.replies(generation)

    def replies(self, generation: int | None = None) -> list[dict[str, Any]]:
        end = self.ends[self.sup.generation if generation is None else generation]
        data = b""
        try:
            while True:
                part = end.recv(65536)
                if not part:
                    break
                data += part
        except BlockingIOError:
            pass
        return [json.loads(line) for line in data.splitlines()]

    def send(self, op: str, generation: int | None = None, boot: str | None = None,
             channel: int | None = None, **fields: Any) -> dict[str, Any] | None:
        self.ids += 1
        message = {"op": op, "id": self.ids, "boot": boot or self.sup.boot,
                   "worker_generation": self.sup.generation if generation is None
                   else generation, **fields}
        replies = self.raw(json.dumps(message).encode(), channel)
        return replies[-1] if replies else None

    def act(self, decision: dict[str, Any]) -> dict[str, Any] | None:
        """Send a decision exactly as a decision function returned it."""
        return self.send(decision["op"], **{k: v for k, v in decision.items() if k != "op"})

    def observe(self, **select: Any) -> dict[str, Any]:
        select = select or {"mission": True, "world": True, "runtime": True,
                            "client": 3, "sampler": 3, "app": 3, "decisions": 8}
        reply = self.send("observe", select=select)
        assert reply is not None and reply["status"] == "ok", reply
        return {o["id"]: o for o in reply["observations"]}

    def trial(self, decision: str = "d1", mode: str = "live", **over: Any) -> dict[str, Any]:
        fields = {
            "decision": decision, "expected_revision": self.sup.revision,
            "observations": ["client/0"], "hypothesis": "The sampler delays the application.",
            "trial": {"setting": "inspection", "mode": mode, "period_ms": 50, "ttl_s": 60},
            "prediction": {"client_p95_ms_at_most": 5, "within_s": 10},
            "revert_if": {"progress_sample_age_ms_above": 1000},
        }
        fields.update(over)
        return fields

    def degraded_then_try(self, decision: str = "d1") -> dict[str, Any] | None:
        self.window(0, 12.0)
        self.observe()
        return self.send("try", **self.trial(decision))

    def shut(self) -> None:
        for log in (self.sup._sampler_log, self.sup._observation_log):
            log.close()
        for handle in [self.sup.worker, *self.sup.retired]:
            if handle is not None:
                handle.sock.close()
        for end in self.ends.values():
            end.close()

    def agrees(self) -> bool:
        return summary_state(reconstruct(self.journal.records)) == self.sup.summary()


class Successor(Bench):
    """A second supervisor on the same machine and the same files as a dead one."""

    def __init__(self, dead: Bench, directory: Path) -> None:
        for log in (dead.sup._sampler_log, dead.sup._observation_log):
            log.close()
        self.clock = dead.clock
        self.port = dead.port
        self.t0 = dead.t0
        self.journal = Journal(directory / "journal.jsonl", mode="resume")
        self.ends = {}
        self.ids = dead.ids
        self.sup = Supervisor(
            port=self.port, transcript_seq=lambda: self.port.seq, journal=self.journal,
            workdir=directory, layout=LAYOUT, budgets=BUDGETS, spawn=self.spawn,
            runtime_profile={"name": "scripted", "decision_timeout_s": 20},
            fallback_profile={"name": "fallback", "decision_timeout_s": 20},
            clock=self.clock)
        self.found = self.sup.adopt("test: the first supervisor was killed")
        self.sup.on_client({"kind": "ready", "t0_ns": self.t0})


class DieAt(Hooks):
    def __init__(self, point: str) -> None:
        self.point = point

    def after_intent(self, supervisor: Supervisor, decision: str) -> None:
        if self.point == "intent":
            raise Died

    def after_dispatch(self, supervisor: Supervisor, decision: str, status: str) -> None:
        if self.point == "dispatch":
            raise Died


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="positron-e0-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def bench(self, **kwargs: Any) -> Bench:
        bench = Bench(self.dir, **kwargs)
        self.addCleanup(bench.shut)
        return bench


class ProtocolTests(unittest.TestCase):
    def message(self, **over: Any) -> dict[str, Any]:
        message = {
            "op": "try", "id": 1, "worker_generation": 4, "boot": "b2",
            "decision": "d17", "expected_revision": 8,
            "observations": ["client/31", "sampler/31", "app/31"],
            "hypothesis": "Consistent samples are delaying the application.",
            "trial": {"setting": "inspection", "mode": "live", "period_ms": 50, "ttl_s": 60},
            "prediction": {"client_p95_ms_at_most": 10, "within_s": 10},
            "revert_if": {"progress_sample_age_ms_above": 1000},
        }
        message.update(over)
        return message

    def refused(self, message: Any) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.validate(message)
        return str(caught.exception)

    def test_the_design_documents_example_trial_is_accepted(self) -> None:
        self.assertEqual(protocol.validate(self.message())["decision"], "d17")
        self.assertEqual(protocol.parse(protocol.encode(self.message()))["op"], "try")

    def test_exactly_six_operations_exist(self) -> None:
        self.assertEqual(protocol.OPS, ("observe", "try", "resolve", "wait", "escalate",
                                        "nominate"))
        for op in ("peek", "poke", "park", "shell", "Observe", None):
            self.assertIn("unknown operation", self.refused(self.message(op=op)))

    def nomination(self, **over: Any) -> dict[str, Any]:
        message = {"op": "nominate", "id": 2, "worker_generation": 4, "boot": "b2",
                   "profile": "narrow", "reason": "My decisions take too long.",
                   "observations": ["runtime/7"]}
        message.update(over)
        return message

    def test_a_nomination_names_an_offered_profile_and_cites_evidence(self) -> None:
        self.assertEqual(protocol.validate(self.nomination())["profile"], "narrow")

    def test_counterexample_a_nomination_carries_nothing_but_a_name(self) -> None:
        self.assertIn("unknown field", self.refused(self.nomination(command=["sh"])))
        self.assertIn("unknown field", self.refused(self.nomination(think_ms=1)))
        self.assertIn("profile", self.refused(self.nomination(profile={"name": "x"})))
        self.assertIn("profile", self.refused(self.nomination(profile="../narrow")))

    def test_missing_evidence_or_reason_refuses_a_nomination(self) -> None:
        self.refused(self.nomination(observations=[]))
        without = self.nomination()
        del without["reason"]
        self.refused(without)

    def test_unknown_fields_are_rejected_at_every_level(self) -> None:
        self.assertIn("unknown field", self.refused(self.message(shell="park 3")))
        trial = dict(self.message()["trial"], hart=3)
        self.assertIn("unknown field", self.refused(self.message(trial=trial)))
        prediction = {"client_p95_ms_at_most": 10, "within_s": 10, "note": "sure"}
        self.assertIn("unknown field", self.refused(self.message(prediction=prediction)))
        self.assertIn("unknown field", self.refused(
            {"op": "observe", "id": 1, "worker_generation": 1, "boot": "b",
             "select": {"stack": 1}}))
        self.assertIn("unknown field", self.refused(
            {"op": "wait", "id": 1, "worker_generation": 1, "boot": "b",
             "event": "any", "timeout_s": 1, "then": "poke"}))

    def test_out_of_scope_arguments_are_rejected(self) -> None:
        def trial(**over: Any) -> dict[str, Any]:
            return self.message(trial=dict(self.message()["trial"], **over))

        self.assertIn("out of scope", self.refused(trial(setting="watchdog_period")))
        self.assertIn("out of scope", self.refused(trial(mode="off")))
        self.assertIn("out of scope", self.refused(trial(period_ms=1)))
        self.assertIn("out of scope", self.refused(trial(period_ms=60_000)))
        self.assertIn("out of scope", self.refused(trial(ttl_s=86_400)))
        self.assertIn("out of scope", self.refused(trial(period_ms=50.5)))
        self.assertIn("out of scope", self.refused(trial(period_ms=True)))

    def test_a_proposal_must_carry_a_measurable_prediction_and_evidence(self) -> None:
        self.refused(self.message(prediction={"client_p95_ms_at_most": "low", "within_s": 10}))
        self.refused(self.message(prediction={"client_p95_ms_at_most": 5, "within_s": 3}))
        self.refused(self.message(prediction={"client_p95_ms_at_most": 5, "within_s": 90}))
        self.refused(self.message(prediction={"client_p95_ms_at_most": float("inf"),
                                              "within_s": 10}))
        self.refused(self.message(observations=[]))
        self.refused(self.message(observations=["../../private/receipts.jsonl"]))
        message = self.message()
        del message["prediction"]
        self.assertIn("missing field", self.refused(message))

    def test_resolve_wait_and_escalate_are_closed_too(self) -> None:
        base = {"id": 1, "worker_generation": 1, "boot": "b"}
        protocol.validate({**base, "op": "resolve", "decision": "d1", "action": "keep",
                           "observations": ["client/2"], "claim": "fixed"})
        self.refused({**base, "op": "resolve", "decision": "d1", "action": "delete",
                      "observations": ["client/2"], "claim": "fixed"})
        self.refused({**base, "op": "resolve", "decision": "d1", "action": "keep",
                      "observations": ["client/2"], "claim": "trust me"})
        protocol.validate({**base, "op": "wait", "event": "client_window", "timeout_s": 12})
        self.refused({**base, "op": "wait", "event": "client_window", "timeout_s": 3600})
        self.refused({**base, "op": "wait", "event": "reboot", "timeout_s": 1})
        protocol.validate({**base, "op": "escalate", "obligation": "x", "observations": []})
        self.refused({**base, "op": "escalate", "obligation": "", "observations": []})
        self.refused({**base, "op": "escalate", "obligation": "x" * 401, "observations": []})

    def test_the_channel_is_bounded(self) -> None:
        with self.assertRaises(protocol.Refused):
            protocol.parse(b"x" * (protocol.MAX_LINE + 1))
        with self.assertRaises(protocol.Refused):
            protocol.parse(b"not json")
        with self.assertRaises(protocol.Refused):
            protocol.parse(b"[1, 2]")


class LaunchAndObserve(Case):
    def test_launch_records_the_profile_its_author_and_the_readback(self) -> None:
        bench = self.bench()
        world = bench.last("world")
        self.assertEqual(world["profile_author"], "experimenter-fixture")
        self.assertEqual(world["revision"], 1)
        self.assertEqual(decode_profile(bench.port.record)["mode"], "consistent")
        self.assertEqual(bench.kinds()[:3], ["mission", "world", "worker_start"])
        self.assertTrue(bench.agrees())

    def test_every_observation_names_its_source_and_age(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        observations = bench.observe()
        self.assertEqual(
            sorted(name.split("/")[0] for name in observations),
            ["app", "client", "mission", "runtime", "sampler", "world"])
        for observation in observations.values():
            self.assertIsInstance(observation["source"], str)
            self.assertIsInstance(observation["age_ms"], float)
            self.assertIn("complete", observation)
            self.assertIn("sample_count", observation)
        self.assertEqual(observations["client/0"]["interval_ms"][1]
                         - observations["client/0"]["interval_ms"][0], 5000.0)
        self.assertEqual(observations["world/1"]["values"]["profile_author"],
                         "experimenter-fixture")
        self.assertEqual(observations["mission"]["values"]["tests"]["p95_ms"], 5.0)

    def test_the_projection_exposes_aggregates_and_never_stack_contents(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        text = json.dumps(bench.observe())
        self.assertNotIn("aa" * 16, text.lower())
        self.assertNotIn("stack_sha256", text)
        sampler = bench.observe()["sampler/0"]["values"]
        self.assertEqual(sampler["modes"], ["consistent"])
        self.assertGreater(sampler["samples_ok"], 80)
        self.assertGreater(sampler["application_paused_fraction"], 0.05)
        app = bench.observe()["app/0"]["values"]
        self.assertGreater(app["commands_delta"], 0)
        self.assertLessEqual(app["max_sample_gap_ms"], 100)

    def test_no_observation_carries_a_diagnosis_or_a_preferred_action(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        text = json.dumps(bench.observe()).lower()
        for word in ("should", "recommend", "diagnos", "cause", "degraded", "healthy"):
            self.assertNotIn(word, text)

    def test_each_projection_is_journaled_and_persisted(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.observe()
        record = bench.last("observation")
        self.assertEqual(record["client_windows"], [0])
        self.assertIn("client/0", record["ids"])
        bench.sup._observation_log.flush()
        logged = [json.loads(line) for line in
                  (self.dir / "observations.jsonl").read_text().splitlines()]
        self.assertEqual([r["kind"] for r in logged], ["client_window", "projection"])
        self.assertEqual(logged[0]["values"]["p95_ms"], 12.0)


class TryTests(Case):
    def test_intent_is_durable_before_the_effect_and_readback_is_separate(self) -> None:
        bench = self.bench()
        before = len(bench.journal.records)

        class Watch(Hooks):
            def after_intent(inner, supervisor: Supervisor, decision: str) -> None:
                # At this point nothing has been written to the machine, and
                # the intent is already on disk with a verified head.
                self.assertEqual(bench.port.profile_pokes, 1)
                check = inspect_journal(self.dir / "journal.jsonl")
                self.assertEqual(check.status, "verified")
                self.assertEqual(check.records[-1]["kind"], "intent")

        bench.sup.hooks = Watch()
        reply = bench.degraded_then_try()
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(reply["state"], "applied")
        self.assertEqual(reply["revision"], 2)
        kinds = bench.kinds(before)
        self.assertEqual(kinds[-4:], ["request", "intent", "effect", "readback"])
        self.assertEqual(bench.last("effect")["status"], "acked")
        self.assertTrue(bench.last("readback")["matches_intent"])
        self.assertEqual(bench.sup.profile, LIVE)
        self.assertEqual(decode_profile(bench.port.record)["revision"], 2)
        self.assertNotIn("client_outcome", kinds)
        self.assertTrue(bench.agrees())

    def test_the_sampler_follows_the_readback_not_the_proposal(self) -> None:
        bench = self.bench()
        bench.port.plan["poke"] = ["lost"]
        reply = bench.degraded_then_try()
        # The write got no answer, and the record still holds the old
        # revision: the change provably did not happen.
        self.assertEqual((reply["status"], reply["state"]), ("refused", "not_applied"))
        self.assertEqual(bench.last("effect")["status"], "unknown")
        self.assertEqual(bench.sup.profile, INTRUSIVE)
        self.assertEqual(bench.sup.samples[-1]["mode"], "consistent")
        bench.advance(0.1)
        self.assertEqual(bench.sup.samples[-1]["mode"], "consistent")

    def refusal(self, bench: Bench, **fields: Any) -> str:
        reply = bench.send("try", **fields)
        self.assertEqual(reply["status"], "refused")
        return reply["reason"]

    def test_scope_generation_boot_revision_and_evidence_are_checked(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.observe()
        pokes = bench.port.profile_pokes
        self.assertIn("unknown field", self.refusal(bench, **bench.trial(), shell="x"))
        bad = bench.trial()
        bad["trial"]["setting"] = "tick"
        self.assertIn("out of scope", self.refusal(bench, **bad))
        self.assertIn("boot", self.refusal(bench, boot="b-old", **bench.trial()))
        self.assertIn("expected revision 7",
                      self.refusal(bench, **bench.trial(expected_revision=7)))
        self.assertIn("never issued",
                      self.refusal(bench, **bench.trial(observations=["client/9"])))
        self.assertIn("already in force", self.refusal(bench, **bench.trial(mode="consistent")))
        self.assertEqual(bench.port.profile_pokes, pokes)
        self.assertNotIn("intent", bench.kinds())
        refused = [r for r in bench.journal.records
                   if r["kind"] == "request" and r["op"] == "try"]
        self.assertEqual(len(refused), 6)
        self.assertTrue(all(not r["accepted"] and r["reason"] for r in refused))
        self.assertEqual(bench.sup.proposals, 6)

    def test_one_outstanding_change_at_a_time(self) -> None:
        bench = self.bench()
        bench.degraded_then_try("d1")
        reason = self.refusal(bench, **bench.trial("d2", mode="consistent"))
        self.assertIn("one change at a time", reason)
        self.assertEqual(bench.port.profile_pokes, 2)

    def test_the_ninth_proposal_of_an_incident_is_refused(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.observe()
        for _ in range(8):
            self.refusal(bench, **bench.trial(expected_revision=99))
        self.assertIn("cap of 8", self.refusal(bench, **bench.trial()))
        self.assertEqual(bench.port.profile_pokes, 1)

    def test_a_refused_write_is_known_to_have_changed_nothing(self) -> None:
        bench = self.bench()
        bench.port.plan["poke"] = ["refused"]
        reply = bench.degraded_then_try()
        self.assertEqual(reply["status"], "refused")
        self.assertEqual(bench.last("effect")["status"], "refused")
        self.assertEqual(bench.last("disposition")["final"], "never_happened")
        self.assertIsNone(bench.sup.outstanding)
        self.assertEqual(bench.sup.revision, 1)
        self.assertTrue(bench.agrees())


class VerificationTests(Case):
    def applied(self, **kwargs: Any) -> Bench:
        bench = self.bench(**kwargs)
        self.assertEqual(bench.degraded_then_try()["state"], "applied")
        return bench

    def test_the_client_outcome_is_recorded_apart_from_the_readback(self) -> None:
        bench = self.applied()
        bench.window(1, 9.0)  # began before the change: not evidence about it
        self.assertNotIn("client_outcome", bench.kinds())
        bench.window(2, 0.8)
        outcome = bench.last("client_outcome")
        self.assertEqual((outcome["verdict"], outcome["window"]), ("confirmed", 2))
        self.assertEqual(outcome["prediction"]["client_p95_ms_at_most"], 5)
        self.assertEqual(outcome["observed"]["p95_ms"], 0.8)

    def test_a_window_starting_during_journal_sync_counts(self) -> None:
        bench = self.bench()
        append = bench.journal.append

        def stalled(kind, **fields):
            record = append(kind, **fields)
            if kind == "readback":
                bench.clock.advance(0.1)
            return record

        with mock.patch.object(bench.journal, "append", stalled):
            bench.degraded_then_try()
        applied = bench.last("readback")["mono_ns"]
        self.assertEqual(bench.sup.trial["applied_ns"], applied)
        # A fresh window starts between readback and the end of the sync.
        window = stats(1, applied - 5 * S + 1, 0.8)
        self.assertLess(window["start_ns"], bench.clock.now)
        bench.advance(5.0)
        bench.sup.on_client({"kind": "window", "window": 1, "values": window})
        self.assertEqual(bench.last("client_outcome")["window"], 1)

    def test_only_a_successful_early_revert_closes_the_prediction(self) -> None:
        bench = self.applied()
        bench.port.plan["poke"] = ["refused"]
        bench.sup._supervisor_revert("revert_if", "reverted", "first try")
        self.assertNotIn("client_outcome", bench.kinds())
        bench.sup._supervisor_revert("revert_if", "reverted", "next try")
        self.assertIsNone(bench.sup.trial)
        bench.window(2, 0.8)
        self.assertEqual(bench.kinds().count("client_outcome"), 1)
        outcome = bench.last("client_outcome")
        self.assertEqual((outcome["decision"], outcome["verdict"], outcome["window"]),
                         ("d1", "unknown", None))
        self.assertIn("reverted", outcome["detail"])
        self.assertTrue(bench.agrees())

    def test_a_contradicted_prediction_is_kept_as_a_negative_result(self) -> None:
        bench = self.applied()
        bench.window(1, 9.0)
        bench.window(2, 9.0)
        self.assertEqual(bench.last("client_outcome")["verdict"], "contradicted")
        bench.observe()
        reply = bench.send("resolve", decision="d1", action="keep",
                           observations=["client/2"], claim="fixed")
        self.assertEqual(reply["status"], "refused")
        self.assertIn("contradicted", reply["reason"])
        refused = bench.last("resolve")
        self.assertFalse(refused["accepted"])
        self.assertEqual(refused["claim"], "fixed")
        self.assertEqual(bench.sup.trial["decision"], "d1")

    def test_keep_needs_fresh_passing_evidence(self) -> None:
        bench = self.applied()
        bench.window(1, 9.0)
        bench.observe()
        stale = bench.send("resolve", decision="d1", action="keep",
                           observations=["client/1"], claim="fixed")
        self.assertEqual(stale["status"], "refused")
        self.assertIn("began after the change", stale["reason"])
        bench.window(2, 0.8)
        bench.observe()
        reply = bench.send("resolve", decision="d1", action="keep",
                           observations=["client/2", "sampler/2", "app/2"], claim="fixed")
        self.assertEqual((reply["status"], reply["state"]), ("ok", "kept"))
        self.assertTrue(bench.last("resolve")["tests"]["passed"])
        self.assertEqual(bench.last("disposition")["final"], "kept")
        self.assertEqual(bench.sup.last_known_good, 2)
        self.assertIsNone(bench.sup.outstanding)
        # Window 3 began before the promotion, so it is not evidence about it.
        bench.window(3, 0.9)
        bench.advance(0.1)
        self.assertNotIn("post_promotion", bench.kinds())
        bench.window(4, 0.9)
        bench.advance(0.1)
        after = bench.last("post_promotion")
        self.assertEqual((after["window"], after["passed"]), (4, True))
        self.assertTrue(bench.agrees())

    def test_keep_is_refused_when_the_mission_tests_fail_in_the_cited_window(self) -> None:
        bench = self.applied()
        bench.window(1, 9.0)
        bench.window(2, 0.8)
        bench.window(3, 0.8, incorrect=1)
        bench.observe()
        reply = bench.send("resolve", decision="d1", action="keep",
                           observations=["client/3"], claim="fixed")
        self.assertEqual(reply["status"], "refused")
        self.assertFalse(reply["tests"]["client_checks"]["zero_incorrect"])

    def test_a_worker_revert_restores_the_prior_profile_as_a_new_revision(self) -> None:
        bench = self.applied()
        bench.window(1, 9.0)
        bench.window(2, 9.0)
        bench.observe()
        reply = bench.send("resolve", decision="d1", action="revert",
                           observations=["client/2"], claim="harmful")
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(bench.sup.revision, 3)
        self.assertEqual(bench.sup.profile, INTRUSIVE)
        self.assertEqual(decode_profile(bench.port.record)["mode"], "consistent")
        finals = {r["decision"]: r["final"] for r in bench.journal.records
                  if r["kind"] == "disposition"}
        self.assertEqual(finals, {"d1-revert1": "restored", "d1": "reverted"})
        self.assertEqual(bench.last("disposition")["actor"], "worker")
        self.assertEqual(bench.kinds().count("client_outcome"), 1)
        self.assertEqual(bench.last("client_outcome")["verdict"], "contradicted")
        self.assertTrue(bench.agrees())

    def test_an_unresolved_trial_expires_and_the_supervisor_restores_the_profile(self) -> None:
        bench = self.applied()
        bench.advance(61)
        resolve = bench.last("resolve")
        self.assertEqual((resolve["actor"], resolve["cause"]), ("supervisor", "expiry"))
        finals = {r["decision"]: (r["final"], r["actor"]) for r in bench.journal.records
                  if r["kind"] == "disposition"}
        self.assertEqual(finals["d1"], ("expired", "supervisor"))
        self.assertEqual(bench.sup.profile, INTRUSIVE)
        self.assertEqual(bench.last("client_outcome")["verdict"], "unknown")
        self.assertEqual(bench.kinds().count("client_outcome"), 1)
        self.assertTrue(bench.agrees())

    def test_a_violated_bound_reverts_before_expiry(self) -> None:
        bench = self.applied()
        bench.port.plan["peek"] = ["lost"] * 60  # every sample fails: no progress evidence
        bench.advance(1.6)
        resolve = bench.last("resolve")
        self.assertEqual((resolve["actor"], resolve["cause"]), ("supervisor", "revert_if"))
        self.assertIn("progress sample age", resolve["detail"])
        self.assertEqual(bench.last("client_outcome")["verdict"], "unknown")
        self.assertEqual(bench.sup.profile, INTRUSIVE)

    def test_expiry_waits_for_profile_readback_without_extending_the_lease(self) -> None:
        bench = self.applied()
        bench.advance(59)
        bench.port.plan["peek_profile"] = ["lost"]
        bench.advance(1.2)
        self.assertEqual(bench.sup.order, ["d1"])
        bench.advance(1.1)
        self.assertEqual(bench.last("resolve")["cause"], "expiry")
        self.assertEqual(bench.sup.profile, INTRUSIVE)
        self.assertTrue(bench.agrees())

    def test_a_new_generation_resolves_its_predecessors_trial(self) -> None:
        bench = self.applied()
        bench.sup.worker.proc.kill()
        bench.advance(0.1)
        self.assertEqual(bench.sup.generation, 2)
        bench.window(1, 9.0)
        bench.window(2, 0.8)
        observations = bench.observe()
        view = observations["decision/d1"]["values"]
        self.assertEqual((view["worker_generation"], view["state"]), (1, "applied"))
        self.assertEqual(view["client_outcome"]["verdict"], "confirmed")
        reply = bench.send("resolve", decision="d1", action="keep",
                           observations=["client/2"], claim="fixed")
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(bench.last("disposition")["generation"], 2)
        self.assertEqual(bench.port.profile_pokes, 2)


class InterruptionTests(Case):
    def test_a_worker_gone_before_dispatch_means_nothing_is_sent(self) -> None:
        class Kill(Hooks):
            def after_intent(inner, supervisor: Supervisor, decision: str) -> None:
                if decision == "d1":
                    supervisor.worker.proc.kill()

        bench = self.bench(hooks=Kill())
        bench.degraded_then_try()
        effect = bench.last("effect")
        self.assertEqual(effect["status"], "not_dispatched")
        self.assertEqual(bench.port.profile_pokes, 1)
        self.assertEqual(bench.last("disposition")["final"], "never_happened")
        self.assertEqual(bench.last("reply_undelivered")["generation"], 1)
        bench.advance(0.1)
        self.assertEqual(bench.sup.generation, 2)
        # A fresh decision is allowed, because the first provably never happened.
        bench.observe()
        reply = bench.send("try", **bench.trial("d2"))
        self.assertEqual(reply["state"], "applied")
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertTrue(bench.agrees())

    def test_a_reply_withheld_after_dispatch_still_leaves_the_record(self) -> None:
        class Kill(Hooks):
            def after_dispatch(inner, supervisor: Supervisor, decision: str, status: str) -> None:
                supervisor.worker.proc.kill()

        bench = self.bench(hooks=Kill())
        bench.degraded_then_try()
        self.assertEqual(bench.last("effect")["status"], "acked")
        self.assertTrue(bench.last("readback")["matches_intent"])
        self.assertEqual(bench.last("reply_undelivered")["status"], "ok")
        self.assertEqual(bench.sup.trial["decision"], "d1")
        self.assertTrue(bench.agrees())

    def uncertain(self, poke: str, peeks: list[str | None]) -> Bench:
        bench = self.bench()
        bench.port.plan["poke"] = [poke]
        bench.port.plan["peek_profile"] = list(peeks)
        reply = bench.degraded_then_try()
        self.assertEqual(reply["status"], "unknown")
        self.assertEqual(bench.last("effect")["status"], "unknown")
        self.assertEqual(bench.last("readback")["status"], "unknown")
        self.assertEqual(bench.sup.outstanding, "d1")
        self.assertTrue(bench.agrees())
        return bench

    def test_an_unanswered_write_that_landed_is_found_by_readback(self) -> None:
        bench = self.uncertain("reply-lost", ["lost"])
        blocked = bench.send("try", **bench.trial("d2"))
        self.assertIn("one change at a time", blocked["reason"])
        bench.advance(1.1)
        readback = bench.last("readback")
        self.assertEqual((readback["purpose"], readback["status"]), ("reconcile", "read"))
        self.assertTrue(readback["matches_intent"])
        self.assertEqual(bench.sup.revision, 2)
        self.assertEqual(bench.sup.trial["decision"], "d1")
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertFalse(bench.sup.fenced)
        self.assertTrue(bench.agrees())

    def test_an_unanswered_write_that_never_landed_allows_a_fresh_decision(self) -> None:
        bench = self.uncertain("lost", ["lost"])
        bench.advance(1.1)
        self.assertFalse(bench.last("readback")["matches_intent"])
        self.assertEqual(bench.last("disposition")["final"], "never_happened")
        self.assertEqual(bench.sup.revision, 1)
        self.assertIsNone(bench.sup.outstanding)
        reply = bench.send("try", **bench.trial("d2"))
        self.assertEqual(reply["state"], "applied")
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertTrue(bench.agrees())

    def test_busy_is_uncertain_not_refused(self) -> None:
        bench = self.bench()
        bench.port.plan["poke"] = ["busy"]
        bench.port.plan["peek_profile"] = ["lost"]
        self.assertEqual(bench.degraded_then_try()["status"], "unknown")
        self.assertEqual(bench.last("effect")["status"], "unknown")

    def test_what_cannot_be_established_is_fenced_and_escalated(self) -> None:
        bench = self.uncertain("reply-lost", ["lost"] * 50)
        bench.advance(8)
        self.assertTrue(bench.sup.fenced)
        self.assertEqual(bench.last("fence")["decision"], "d1")
        escalation = bench.last("escalation")
        self.assertEqual(escalation["actor"], "supervisor")
        attempts = [r for r in bench.journal.records if r["kind"] == "readback"]
        self.assertLessEqual(len(attempts), 10)
        self.assertTrue(all(r["status"] == "unknown" for r in attempts))
        refused = bench.send("try", **bench.trial("d2"))
        self.assertIn("fenced", refused["reason"])
        self.assertEqual(bench.port.profile_pokes, 2)
        seen = bench.observe(world=True, decisions=["d1"])
        world = next(o for name, o in seen.items() if name.startswith("world/"))
        self.assertTrue(world["values"]["fenced"])
        self.assertEqual(world["values"]["outstanding"], ["d1"])
        self.assertEqual(seen["decision/d1"]["values"]["state"], "uncertain")
        reply = bench.send("escalate", obligation="d1 cannot be confirmed",
                           observations=["decision/d1"])
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(bench.last("disposition")["final"], "escalated_uncertain")
        self.assertEqual(bench.last("escalation")["actor"], "worker")
        self.assertTrue(bench.agrees())

    def test_a_successor_is_not_granted_authority_before_reconciliation(self) -> None:
        bench = self.uncertain("reply-lost", ["lost"])
        bench.sup.worker.proc.kill()
        bench.sup._check_worker()
        kinds = bench.kinds()
        self.assertEqual(kinds[-2:], ["worker_start", "readback"])
        self.assertEqual(bench.sup.revision, 2)

    def test_a_record_holding_neither_revision_is_fenced(self) -> None:
        bench = self.bench()
        bench.port.plan["poke"] = ["lost"]
        bench.window(0, 12.0)
        bench.observe()
        bench.port.record = encode_profile(9, "live", 50, "someone-else")
        launch_peek_done = bench.send("try", **bench.trial())
        self.assertEqual(launch_peek_done["state"], "contradicted")
        self.assertTrue(bench.sup.fenced)
        self.assertTrue(bench.agrees())


class StaleAndReplacementTests(Case):
    def test_a_late_proposal_on_a_retired_channel_changes_nothing(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.observe()
        old = json.dumps({"op": "try", "id": 77, "boot": bench.sup.boot,
                          "worker_generation": 1, **bench.trial("late")}).encode()
        bench.sup.worker.proc.kill()
        bench.advance(0.1)
        self.assertEqual(bench.sup.generation, 2)
        replies = bench.raw(old, generation=1)
        self.assertEqual(replies[-1]["status"], "refused")
        self.assertTrue(replies[-1]["reason"].startswith("stale"))
        rejected = bench.last("stale_rejected")
        self.assertEqual(rejected["digest"], hashlib.sha256(old).hexdigest())
        self.assertEqual((rejected["claimed_generation"], rejected["channel_generation"],
                          rejected["current_generation"]), (1, 1, 2))
        self.assertNotIn("intent", bench.kinds())
        self.assertEqual(bench.port.profile_pokes, 1)

    def test_an_old_generation_number_on_the_current_channel_is_stale_too(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.observe()
        bench.sup.worker.proc.kill()
        bench.advance(0.1)
        reply = bench.send("try", generation=1, **bench.trial("late"))
        self.assertTrue(reply["reason"].startswith("stale"))
        self.assertEqual(bench.last("stale_rejected")["channel_generation"], 2)
        self.assertEqual(bench.port.profile_pokes, 1)

    def test_garbage_on_a_retired_channel_is_recorded_as_stale(self) -> None:
        bench = self.bench()
        bench.sup.worker.proc.kill()
        bench.advance(0.1)
        bench.raw(b"not a request", generation=1)
        self.assertIn("retired channel", bench.last("stale_rejected")["reason"])

    def test_a_dead_worker_is_replaced_and_its_exit_recorded(self) -> None:
        bench = self.bench()
        first = bench.sup.worker.proc.pid
        bench.sup.worker.proc.kill()
        bench.advance(0.1)
        exit_ = bench.last("worker_exit")
        self.assertEqual((exit_["pid"], exit_["exitcode"]), (first, -9))
        self.assertIn("signal 9", exit_["cause"])
        self.assertIn("replacement", bench.last("worker_start")["cause"])
        self.assertEqual(bench.sup.replacements, 1)

    def test_a_silent_worker_is_killed_and_replaced_but_a_waiting_one_is_not(self) -> None:
        bench = self.bench()
        bench.send("wait", event="client_window", timeout_s=30)
        bench.advance(25)
        self.assertEqual(bench.sup.generation, 1)
        bench.advance(6)  # the wait timed out at 30 s and was answered
        self.assertEqual(bench.replies()[-1]["event"], "timeout")
        bench.advance(21)
        self.assertEqual(bench.sup.generation, 2)
        self.assertIn("20 s of silence", bench.last("worker_exit")["cause"])

    def test_repeated_failures_fall_back_to_the_fixed_profile(self) -> None:
        bench = self.bench()
        for _ in range(2):
            bench.sup.worker.proc.kill()
            bench.advance(0.1)
        action = bench.last("supervisor_action")
        self.assertEqual((action["what"], action["now"]), ("fallback_profile", "fallback"))
        self.assertEqual(bench.last("worker_start")["policy"], "fallback")
        self.assertEqual(bench.sup.generation, 3)

    def test_the_supervisor_runs_with_no_worker_at_all(self) -> None:
        bench = self.bench(start_worker=False)
        bench.sup.spawn = None
        bench.window(0, 12.0)
        bench.advance(5)
        self.assertEqual(bench.sup.generation, 0)
        self.assertGreater(bench.sup.sample_n, 150)

    def test_wait_wakes_on_the_named_event(self) -> None:
        bench = self.bench()
        self.assertIsNone(bench.send("wait", event="client_window", timeout_s=12))
        bench.window(0, 12.0)
        woken = bench.replies()[-1]
        self.assertEqual((woken["event"], woken["window"]), ("client_window", "client/0"))
        refused = bench.send("wait", event="trial_expiry", timeout_s=5)
        self.assertEqual(refused["status"], "refused")

    def test_escalation_ends_the_workers_authority_and_is_not_restarted(self) -> None:
        bench = self.bench()
        reply = bench.send("escalate", obligation="nothing I may change explains it",
                           observations=[])
        self.assertTrue(reply["relinquished"])
        bench.sup.worker.proc.returncode = 0
        bench.advance(0.2)
        self.assertEqual(bench.sup.generation, 1)
        self.assertIsNone(bench.sup.worker)

    def test_an_escalating_worker_cannot_change_the_profile_before_exiting(self) -> None:
        bench = self.bench()
        bench.window(0, 15.0)
        bench.observe()
        bench.send("escalate", obligation="outside my authority", observations=["client/0"])
        reply = bench.send("try", **bench.trial())
        self.assertEqual(reply["status"], "refused")
        self.assertEqual(bench.port.profile_pokes, 1)
        self.assertEqual(bench.last("escalation")["disposition"], "owner_review")
        self.assertTrue(bench.agrees())


class SamplerTests(Case):
    def samples(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in
                (self.dir / "sampler.jsonl").read_text().splitlines()]

    def test_live_reads_without_parking(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.advance(1)
        self.assertNotIn("park", [verb for verb, _ in bench.port.calls])
        sample = bench.sup.samples[-1]
        self.assertTrue(sample["ok"])
        self.assertEqual((sample["mode"], sample["pause_ns"]), ("live", 0))
        self.assertEqual(sample["stack_bytes"], 4080)

    def test_consistent_parks_records_context_reads_and_resumes_exactly(self) -> None:
        bench = self.bench()
        bench.port.calls.clear()
        bench.advance(0.05)
        self.assertEqual(bench.port.calls, [
            ("park", 3), ("peek", STACK), ("peek", STATS), ("run", 0x8040_1234)])
        self.assertFalse(bench.port.parked)
        sample = bench.sup.samples[-1]
        self.assertEqual(sample["context"]["pc"], 0x8040_1234)
        self.assertGreater(sample["pause_ns"], 0)
        self.assertEqual(sample["pause_ns"], sample["end_ns"] - sample["t_ns"] - 1000)

    def test_a_failed_read_still_resumes_the_application(self) -> None:
        bench = self.bench()
        bench.port.plan["peek"] = ["lost"]
        bench.advance(0.05)
        self.assertFalse(bench.port.parked)
        self.assertFalse(bench.sup.samples[-1]["ok"])
        self.assertIsNone(bench.sup.samples[-1]["commands"])

    def test_an_unacknowledged_resume_is_retried_until_it_lands(self) -> None:
        bench = self.bench()
        bench.port.plan["run"] = ["lost", "lost"]
        bench.advance(0.05)
        self.assertEqual(bench.last("supervisor_action")["what"], "resume_failed")
        bench.advance(0.1)
        self.assertFalse(bench.port.parked)
        self.assertIsNone(bench.sup.stuck)
        self.assertEqual(bench.last("supervisor_action")["what"], "resumed_after_retry")

    def test_a_park_with_no_answer_is_followed_up_and_resumed(self) -> None:
        bench = self.bench()
        bench.port.plan["park"] = ["lost"]
        bench.advance(0.05)
        self.assertEqual(bench.last("supervisor_action")["what"], "resumed_after_retry")
        self.assertFalse(bench.port.parked)

    def test_sampler_retry_reads_the_current_context_then_hands_off_on_timeout(self) -> None:
        bench = self.bench()
        bench.port.plan["run"] = ["lost"] * 200
        bench.advance(0.05)
        self.assertEqual(bench.port.calls[-2:], [("park", 3), ("run", 0x8040_1234)])
        bench.advance(7)
        self.assertEqual(bench.last("escalation")["stopped"], [3])
        self.assertIsNone(bench.sup.stuck)
        bench.port.calls.clear()
        bench.advance(1)
        self.assertEqual(bench.port.calls, [])

    def test_a_monitor_context_cannot_be_resumed_as_cargo(self) -> None:
        bench = self.bench()
        bench.port.park = lambda hart: Snapshot(tuple([0] * 32), 0x1234, 3, {})
        bench.advance(0.2)
        self.assertNotIn(("run", 0x1234), bench.port.calls)

    def test_missed_samples_are_logged(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.clock.advance(0.5)
        bench.sup.step()
        bench.sup._sampler_log.flush()
        missed = [r for r in self.samples() if r["kind"] == "missed"]
        self.assertEqual(sum(r["count"] for r in missed), 10)

    def test_the_phase_can_be_fixed_against_the_client_schedule(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.sup.sampler_phase_ms = 2.5
        t0 = bench.clock.now + S
        bench.sup.align_sampler(t0)
        self.assertEqual((bench.sup.next_sample_ns - t0) % (50 * 1_000_000), 2_500_000)
        self.assertLess(abs(bench.sup.next_sample_ns - bench.clock.now), 60 * 1_000_000)


class HeartbeatTests(Case):
    """The gate's heartbeat names the running harts. The supervisor uses it."""

    def machine_records(self, bench: Bench) -> list[tuple[str, Any]]:
        return [(r["what"], r.get("harts")) for r in bench.journal.records
                if r["kind"] == "machine"]

    # control: the evidence says the world runs
    def test_control_a_beating_machine_is_reported_running_and_nothing_is_recorded(self) -> None:
        bench = self.bench()
        bench.advance(3)
        view = bench.observe()["world/1"]["values"]["machine"]
        self.assertEqual(view["state"], "running")
        self.assertEqual(view["running_mask"], 0b1110)
        self.assertEqual(view["stopped_harts"], [])
        self.assertLess(view["heartbeat_age_ms"], 200)
        self.assertEqual(self.machine_records(bench), [])
        self.assertNotIn(("park", 1), bench.port.calls)

    def test_control_a_heartbeat_inside_the_samplers_own_pause_is_explained(self) -> None:
        bench = self.bench()  # consistent: the sampler parks hart 3 every 50 ms
        bench.advance(0.2)
        bench.port.masks = [0b0110, 0b1110, 0b0110]
        bench.advance(0.3)
        self.assertEqual(self.machine_records(bench), [])
        self.assertEqual(bench.sup.machine_view()["state"], "running")

    def test_control_a_stalled_loop_does_not_turn_an_old_pause_into_a_stop(self) -> None:
        bench = self.bench()
        bench.advance(0.2)
        # The supervisor is busy for 400 ms after a sample. The heartbeat it
        # then reads was sent during that sample's pause.
        bench.clock.advance(0.4)
        bench.port.masks = [0b0110]
        bench.sup._heartbeats(bench.port.poll_events())
        self.assertEqual(self.machine_records(bench), [])

    # counterexample: the same heartbeat with a hart stopped changes what is done
    def test_counterexample_harts_nobody_parked_are_recorded_resumed_and_seen_back(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.advance(1)
        before = len(bench.port.calls)
        bench.port.stopped = {1, 2, 3}
        bench.sup.step()
        self.assertEqual(self.machine_records(bench), [("stopped", [1, 2, 3])])
        action = bench.last("supervisor_action")
        self.assertEqual(action["what"], "resume_stopped_harts")
        self.assertEqual(sorted(action["harts"]), ["1", "2", "3"])
        self.assertEqual(action["harts"]["1"], {"resumed_at_pc": 0x8020_0001})
        calls = bench.port.calls[before:]
        for hart in (1, 2, 3):
            # Each hart is parked to read where it stopped, then run from there.
            self.assertIn(("park", hart), calls)
            self.assertIn(("run", 0x8020_0000 + hart), calls)
        bench.sup.step()
        self.assertEqual(self.machine_records(bench),
                         [("stopped", [1, 2, 3]), ("running", [1, 2, 3])])
        view = bench.observe()["world/1"]["values"]["machine"]
        self.assertEqual((view["state"], view["stops_recorded"]), ("running", 1))
        self.assertTrue(bench.agrees())

    def test_counterexample_the_sampled_hart_stopped_with_no_park_of_ours_is_a_stop(self) -> None:
        bench = self.bench(profile=LIVE)  # live: the supervisor never parks hart 3
        bench.advance(0.5)
        bench.port.masks = [0b0110]
        bench.sup.step()
        self.assertEqual(self.machine_records(bench)[0], ("stopped", [3]))

    def test_limit_while_it_pauses_the_sampled_hart_its_stop_is_not_told_apart(self) -> None:
        # On a slow port the consistent sampler keeps hart 3 parked most of
        # the time, so a long run of heartbeats shows it stopped. That is the
        # sampler's doing and is not recorded as a stop of the machine's.
        bench = self.bench()
        bench.advance(0.2)
        bench.port.masks = [0b0110] * 40
        bench.advance(2)
        self.assertEqual(self.machine_records(bench), [])
        # Another hart stopped in the same heartbeats is still recorded.
        bench.port.masks = [0b0100] * 2
        bench.sup.step()
        self.assertEqual(self.machine_records(bench)[0], ("stopped", [1]))

    def test_a_stop_that_does_not_end_is_escalated_and_the_worker_does_not_guess(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.window(0, 30.0)
        bench.port.stopped = {1, 2}
        bench.port.unresumable = {1, 2}
        bench.advance(2)
        self.assertEqual(bench.sup.machine_view()["state"], "stopped")
        self.assertEqual(bench.sup.machine_view()["stopped_harts"], [1, 2])
        # The policy proposes nothing on evidence from a stopped machine.
        self.assertEqual(e0_worker.decide(projection_from(bench)), e0_worker.WAIT_SETTLE)
        self.assertFalse(bench.sup.escalated)
        bench.advance(Supervisor.STOP_ESCALATE_S)
        escalation = bench.last("escalation")
        self.assertEqual(escalation["actor"], "supervisor")
        self.assertIn("did not resume", escalation["obligation"])
        attempts = [r for r in bench.journal.records
                    if r["kind"] == "supervisor_action" and r["what"] == "resume_stopped_harts"]
        self.assertGreaterEqual(len(attempts), 5)
        self.assertEqual(self.machine_records(bench),
                         [("stopped", [1, 2]), ("owner_held", [1, 2])])
        bench.port.calls.clear()
        bench.advance(4)
        self.assertFalse(any(op in {"park", "run"} for op, _ in bench.port.calls))
        self.assertEqual(bench.kinds().count("escalation"), 1)

    def test_owner_hold_does_not_block_recovery_of_other_harts(self) -> None:
        bench = self.bench()
        bench.sup.set_owner_hold(3, True, "local inspection")
        bench.port.stopped = {2, 3}
        bench.port.calls.clear()
        bench.advance(2)
        self.assertEqual(bench.port.stopped, {3})
        self.assertNotIn(("park", 3), bench.port.calls)
        self.assertEqual(bench.sup.machine_view()["owner_holds"], [3])
        self.assertEqual(bench.sup.machine_view()["state"], "stopped")
        self.assertEqual(bench.sup.machine_stops, 1)
        bench.sup.set_owner_hold(3, False, "inspection complete")
        bench.advance(0.2)
        self.assertFalse(bench.port.stopped)
        self.assertEqual(bench.sup.machine_view()["state"], "running")

    def test_only_a_fresh_tick_can_retry_only_current_stops(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.port.stopped = {1, 2}
        bench.port.unresumable = {2}
        bench.sup.RESUME_GAP_S = 0.0
        bench.sup.clock = lambda: bench.clock.now  # two polls can share a timestamp
        bench.sup._heartbeats(bench.port.poll_events())
        bench.port.calls.clear()
        bench.sup._heartbeats([])
        bench.sup._heartbeats([Event("unrelated", {})])
        self.assertEqual(bench.port.calls, [])
        bench.sup._heartbeats(bench.port.poll_events())
        self.assertEqual(bench.port.calls, [("park", 2), ("run", 0x8020_0002)])

    def test_owner_hold_cancels_a_pending_sampler_resume(self) -> None:
        bench = self.bench()
        bench.port.plan["run"] = ["lost", "lost"]
        bench.advance(0.05)
        self.assertIsNotNone(bench.sup.stuck)
        bench.sup.set_owner_hold(3, True, "takeover")
        bench.port.calls.clear()
        bench.advance(1)
        self.assertEqual(bench.port.calls, [])
        self.assertIsNone(bench.sup.stuck)

    def test_a_window_during_which_the_machine_stopped_is_not_evidence_for_a_trial(self) -> None:
        def projection(stop: bool) -> dict[str, Any]:
            bench = Bench(self.dir / ("stop" if stop else "plain"))
            self.addCleanup(bench.shut)
            bench.advance(1)
            if stop:
                bench.port.stopped = {1, 2}
                bench.sup.step()
                bench.sup.step()
            bench.window(0, 30.0)
            return projection_from(bench)

        self.assertEqual(e0_worker.decide(projection(False))["op"], "try")
        stopped = projection(True)
        sampler = next(o for o in stopped["observations"] if o["id"] == "sampler/0")
        self.assertEqual(sampler["values"]["machine_stops"], 1)
        self.assertEqual(e0_worker.decide(stopped), e0_worker.WAIT_WINDOW)

    # missing evidence: no heartbeat is never read as running
    def test_missing_evidence_no_heartbeat_yet_is_unknown(self) -> None:
        bench = self.bench(start_worker=False)
        view = bench.sup.machine_view()
        self.assertEqual((view["state"], view["heartbeat_age_ms"], view["running_mask"]),
                         ("unknown", None, None))

    def test_missing_evidence_a_heartbeat_that_stops_arriving_is_unknown(self) -> None:
        bench = self.bench()
        bench.advance(1)
        bench.port.beating = False
        bench.advance(Supervisor.HEARTBEAT_STALE_S + 0.5)
        self.assertEqual(self.machine_records(bench), [("heartbeat_missing", None)])
        view = bench.observe()["world/1"]["values"]["machine"]
        self.assertEqual(view["state"], "unknown")
        self.assertGreater(view["heartbeat_age_ms"], 2000)
        # The last mask is still shown, with its age. It is not called current.
        self.assertEqual(view["running_mask"], 0b1110)
        bench.port.beating = True
        bench.sup.step()
        self.assertEqual([w for w, _ in self.machine_records(bench)],
                         ["heartbeat_missing", "heartbeat_back"])
        self.assertEqual(bench.sup.machine_view()["state"], "running")

    def test_heartbeats_from_before_the_launch_are_set_aside(self) -> None:
        clock, port = Clock(), FakePort()
        port.clock = clock
        port.masks = [0]  # the machine before its world was running
        journal = Journal(self.dir / "journal.jsonl", mode="create")
        sup = Supervisor(port=port, transcript_seq=lambda: port.seq, journal=journal,
                         workdir=self.dir, layout=LAYOUT, budgets=BUDGETS, spawn=None,
                         runtime_profile={"name": "scripted"},
                         fallback_profile={"name": "fallback"}, clock=clock)
        self.addCleanup(sup._sampler_log.close)
        self.addCleanup(sup._observation_log.close)
        sup.start(LIVE, "experimenter-fixture")
        sup.step()
        self.assertEqual([r for r in journal.records if r["kind"] == "machine"], [])
        self.assertEqual(sup.machine_view()["state"], "running")

    def test_the_profile_record_is_declared_by_the_world_and_overlaps_nothing(self) -> None:
        from harness.worlds import interactive

        memory = {name: int(value, 0) for name, value in
                  interactive.MANIFEST["memory"].items()}
        address = operator_e0.profile_address()
        self.assertEqual(address, memory["operator_profile_record"])
        self.assertEqual(address % 8, 0)
        # Above the handoff record and its scratch space, below the next
        # declared region, and clear of every other declared address.
        self.assertGreaterEqual(address, memory["handoff_record"] + 0x8000)
        above = min(v for v in memory.values() if v > address)
        self.assertLessEqual(address + 40, above)
        self.assertEqual(above, memory["application_input_ring"])
        self.assertEqual(PROFILE, address)


class TakeoverTests(Case):
    """A second supervisor attaches to a running world with the journal and the port."""

    def dead_after(self, point: str, **bench: Any) -> Bench:
        first = self.bench(hooks=DieAt(point) if point in ("intent", "dispatch") else None,
                           **bench)
        first.window(0, 12.0)
        first.observe()
        if point == "write":
            first.port.plan["poke"] = ["die"]
        if point == "applied":
            self.assertEqual(first.send("try", **first.trial("d1"))["status"], "ok")
        else:
            with self.assertRaises(Died):
                first.send("try", **first.trial("d1"))
        return first

    def successor(self, dead: Bench) -> Successor:
        second = Successor(dead, self.dir)
        self.addCleanup(second.shut)
        return second

    def test_control_an_intent_that_was_never_sent_is_read_and_closed_as_not_happened(self) -> None:
        first = self.dead_after("intent")
        self.assertEqual(reconstruct(first.journal.records)["decisions"]["d1"]["state"],
                         "proposed")
        second = self.successor(first)
        self.assertNotEqual(second.sup.boot, first.sup.boot)
        self.assertEqual(second.found["settled"], {"d1": "not_applied"})
        kinds = second.kinds(len(first.journal.records))
        self.assertEqual(kinds[:5], ["supervisor_start", "worker_exit", "readback",
                                     "disposition", "takeover_read"])
        readback = second.last("readback")
        self.assertEqual((readback["purpose"], readback["revision"]), ("takeover", 1))
        self.assertEqual(second.last("disposition")["final"], "never_happened")
        self.assertEqual(second.sup.revision, 1)
        self.assertEqual(first.port.profile_pokes, 1)  # only the launch
        self.assertTrue(second.agrees())
        self.assertEqual(inspect_journal(self.dir / "journal.jsonl").status, "verified")

    def test_counterexample_a_write_that_landed_unrecorded_is_found_applied(self) -> None:
        first = self.dead_after("write")
        # The journal holds the intent and nothing else. The machine has the change.
        self.assertEqual(decode_profile(first.port.record)["revision"], 2)
        second = self.successor(first)
        self.assertEqual(second.found["settled"], {"d1": "applied"})
        self.assertEqual(second.sup.revision, 2)
        self.assertEqual(second.sup.profile, LIVE)
        self.assertEqual(second.sup.outstanding, "d1")
        self.assertIsNone(reconstruct(second.journal.records)["decisions"]["d1"]["disposition"])
        # A fresh worker under the new supervisor verifies it and keeps it.
        second.sup.start_worker("supervisor attached")
        second.window(2, 0.8)
        second.observe()
        reply = second.send("resolve", decision="d1", action="keep",
                            observations=["client/2"], claim="fixed")
        self.assertEqual(reply["status"], "ok", reply)
        self.assertTrue(second.agrees())

    def test_counterexample_an_acknowledged_write_is_still_settled_by_reading(self) -> None:
        first = self.dead_after("dispatch")
        self.assertEqual(first.last("effect")["status"], "acked")
        second = self.successor(first)
        self.assertEqual(second.found["settled"], {"d1": "applied"})
        self.assertEqual(second.last("readback")["matches_intent"], True)

    def test_missing_evidence_an_unreadable_record_stays_unknown_then_fences(self) -> None:
        first = self.dead_after("write")
        first.port.plan["peek_profile"] = ["lost"] * 20
        second = self.successor(first)
        self.assertEqual(second.found["settled"], {"d1": "uncertain"})
        state = reconstruct(second.journal.records)
        self.assertEqual(state["decisions"]["d1"]["state"], "proposed")
        self.assertIsNone(state["decisions"]["d1"]["disposition"])
        self.assertNotIn("takeover_read", second.kinds())
        self.assertFalse(second.sup.fenced)
        second.advance(Supervisor.RECONCILE_BUDGET_S + 2)
        self.assertTrue(second.sup.fenced)
        self.assertEqual(second.last("escalation")["actor"], "supervisor")
        self.assertIsNone(reconstruct(second.journal.records)["decisions"]["d1"]["disposition"])

    def test_a_trial_in_force_is_restored_with_its_own_clock_and_checked(self) -> None:
        first = self.dead_after("applied")
        applied = first.sup.trial["applied_ns"]
        first.advance(3)
        second = self.successor(first)
        self.assertEqual(second.found["settled"], {"d1": "restored from the journal"})
        # The journal's readback time, within a millisecond of the dead one's own.
        self.assertLess(abs(second.sup.trial["applied_ns"] - applied), 1_000_000)
        self.assertEqual(second.sup.trial["prior_profile"], INTRUSIVE)
        read = second.last("takeover_read")
        self.assertEqual((read["status"], read["revision"], read["matches_journal"]),
                         ("read", 2, True))
        self.assertFalse(second.sup.fenced)
        # Its expiry still runs from when it was applied, not from the takeover.
        second.advance(58)
        self.assertEqual(second.last("resolve")["cause"], "expiry")

    def test_counterexample_a_record_the_journal_does_not_explain_fences(self) -> None:
        first = self.dead_after("applied")
        first.port.record = encode_profile(7, "consistent", 50, "someone-else")
        second = self.successor(first)
        self.assertTrue(second.sup.fenced)
        self.assertEqual(second.last("takeover_read")["matches_journal"], False)
        second.sup.start_worker("supervisor attached")
        reply = second.send("try", **second.trial("d2", expected_revision=2,
                                                  observations=["client/0"]))
        self.assertEqual(reply["status"], "refused")
        self.assertIn("fenced", reply["reason"])

    def test_harts_the_gate_parked_while_nobody_spoke_are_resumed(self) -> None:
        first = self.dead_after("intent")
        first.port.stopped = {1, 2, 3}  # the gate's backstop after ten silent seconds
        second = self.successor(first)
        self.assertEqual(second.found["heartbeat"]["state"], "stopped")
        machine = [r["what"] for r in second.journal.records if r["kind"] == "machine"]
        self.assertEqual(machine, ["stopped"])
        second.sup.step()
        self.assertEqual(second.sup.machine_view()["state"], "running")
        self.assertEqual(first.port.stopped, set())

    def test_owner_hold_is_restored_before_the_successor_handles_heartbeats(self) -> None:
        first = self.bench(profile=LIVE)
        first.sup.set_owner_hold(1, True, "maintenance")
        first.port.stopped = {1, 2}
        second = self.successor(first)
        second.advance(2)
        self.assertEqual(second.found["heartbeat"]["owner_holds"], [1])
        self.assertEqual(first.port.stopped, {1})
        second.sup.set_owner_hold(1, False, "resume")
        second.advance(0.2)
        self.assertFalse(first.port.stopped)

    def test_owner_review_of_a_persistent_stop_survives_adoption(self) -> None:
        first = self.bench(profile=LIVE)
        first.port.stopped = {2}
        first.port.unresumable = {2}
        first.advance(8)
        first.port.calls.clear()
        second = self.successor(first)
        second.advance(0.2)
        self.assertEqual(second.sup.machine_view()["owner_holds"], [2])
        self.assertNotIn(("park", 2), first.port.calls)
        second.sup.start_worker("automatic restart")
        self.assertIsNone(second.sup.worker)

    def test_a_worker_of_the_dead_supervisor_is_not_current(self) -> None:
        first = self.dead_after("intent")
        second = self.successor(first)
        second.sup.start_worker("supervisor attached")
        self.assertEqual(second.sup.generation, 2)
        reply = second.send("observe", boot=first.sup.boot, select={"world": True})
        self.assertEqual(reply["status"], "refused")
        self.assertIn("boot", reply["reason"])
        exits = [r for r in second.journal.records if r["kind"] == "worker_exit"]
        self.assertIn("lost with supervisor", exits[-1]["cause"])
        self.assertEqual(e0_score.predecessor_revoked(second.journal.records)["outcome"],
                         e0_score.PASS)
        term = e0_score.supervisor_handover(
            second.journal.records, {"cut_ns": first.last("intent")["mono_ns"]},
            {"supervisor_loss": True})
        self.assertEqual(term["outcome"], e0_score.PASS, term)

    def test_a_journal_with_no_world_cannot_be_adopted(self) -> None:
        clock, port = Clock(), FakePort()
        journal = Journal(self.dir / "journal.jsonl", mode="create")
        sup = Supervisor(port=port, transcript_seq=lambda: 0, journal=journal,
                         workdir=self.dir, layout=LAYOUT, budgets=BUDGETS, spawn=None,
                         runtime_profile={"name": "scripted"},
                         fallback_profile={"name": "fallback"}, clock=clock)
        self.addCleanup(sup._sampler_log.close)
        self.addCleanup(sup._observation_log.close)
        with self.assertRaises(RuntimeError):
            sup.adopt("nothing to adopt")


WIDE = operator_e0.RUNTIME_PROFILES["wide"]
NARROW = operator_e0.RUNTIME_PROFILES["narrow"]
TIGHT = operator_e0.BUDGET_TIGHT
TESTS = {"p95_ms": 5.0, "correct_fraction": 0.99}


class FakeShadow:
    """Stands in for the process that runs a candidate over recorded projections."""

    def __init__(self, ms: float = 100.0, rss: int | None = 20_000, write: bool = True,
                 finish: bool = True, decision: dict[str, Any] | None = None) -> None:
        self.ms, self.rss, self.write, self.finish = ms, rss, write, finish
        self.decision = decision
        self.calls: list[str] = []
        self.procs: list[FakeProc] = []

    def __call__(self, profile: dict[str, Any], source: Path, result: Path) -> FakeProc:
        self.calls.append(profile["name"])
        proc = FakeProc()
        proc.returncode = 0 if self.finish else None
        self.procs.append(proc)
        if self.write:
            cycles = []
            for line in source.read_text().splitlines():
                recorded = json.loads(line)
                shown = e0_worker.trim(
                    {"schema": 1, "worker_generation": recorded["generation"],
                     "boot": "shadow", "cycle": len(cycles) + 1,
                     "observations": recorded["observations"]}, profile["select"])
                cycles.append({"ms": self.ms, "observations_shown": len(shown["observations"]),
                               "decision": self.decision or e0_worker.decide(shown)})
            result.write_text(json.dumps(
                {"authority": "none", "cycles": cycles, "max_rss_kb": self.rss}))
        return proc


class ShadowConstraints(unittest.TestCase):
    """The check a candidate profile must pass before it is given a worker."""

    def recorded(self, p95: float = 12.0) -> list[dict[str, Any]]:
        return [{"generation": 1, "request_id": 1, "recorded_op": "wait", "observations": [
            {"id": "client/0", "values": stats(0, 0, p95)}]}]

    def result(self, **over: Any) -> dict[str, Any]:
        cycle = {"ms": 100.0, "observations_shown": 7,
                 "decision": dict(e0_worker.WAIT_WINDOW)}
        cycle.update(over)
        return {"authority": "none", "cycles": [cycle], "max_rss_kb": 20_000}

    def check(self, result: Any, **kwargs: Any) -> dict[str, dict[str, Any]]:
        return shadow_constraints(result, kwargs.pop("recorded", self.recorded()),
                                  kwargs.pop("budget", TIGHT), TESTS)

    def failed(self, constraints: dict[str, dict[str, Any]]) -> list[str]:
        return sorted(k for k, c in constraints.items() if not c["ok"])

    def test_a_run_inside_the_budget_meets_every_constraint(self) -> None:
        constraints = self.check(self.result())
        self.assertEqual(self.failed(constraints), [])
        self.assertEqual(set(constraints), {
            "ran", "no_authority", "valid", "decision_time", "context", "memory",
            "no_change_on_a_healthy_client", "agreement"})

    def test_counterexample_each_constraint_fails_on_its_own(self) -> None:
        self.assertEqual(self.failed(self.check(self.result(ms=501.0))), ["decision_time"])
        self.assertEqual(self.failed(self.check(self.result(observations_shown=9))),
                         ["context"])
        heavy = {**self.result(), "max_rss_kb": TIGHT["memory_kb"] + 1}
        self.assertEqual(self.failed(self.check(heavy)), ["memory"])
        self.assertEqual(self.failed(self.check(self.result(decision={"op": "poke"}))),
                         ["valid"])
        self.assertEqual(self.failed(self.check({**self.result(), "authority": "channel"})),
                         ["no_authority"])
        trial = {"op": "try", "decision": "g1-d1", "expected_revision": 1,
                 "observations": ["client/0"], "hypothesis": "h",
                 "trial": {"setting": "inspection", "mode": "live", "period_ms": 50,
                           "ttl_s": 60},
                 "prediction": {"client_p95_ms_at_most": 5, "within_s": 10},
                 "revert_if": {"progress_sample_age_ms_above": 1000}}
        self.assertEqual(self.failed(self.check(self.result(decision=trial))), [])
        self.assertEqual(
            self.failed(self.check(self.result(decision=trial), recorded=self.recorded(0.8))),
            ["no_change_on_a_healthy_client"])

    def test_missing_evidence_is_not_a_pass(self) -> None:
        self.assertEqual(self.check(None), {"ran": {
            "ok": False, "detail": "the shadow run produced no result"}})
        self.assertEqual(self.failed(self.check({"authority": "none", "cycles": []})), ["ran"])
        self.assertEqual(self.failed(self.check(self.result(), recorded=[])), ["ran"])
        # A figure the run did not report fails its constraint.
        self.assertEqual(self.failed(self.check({**self.result(), "max_rss_kb": None})),
                         ["memory"])
        self.assertEqual(self.failed(self.check(self.result(ms=None))), ["decision_time"])


class ProfileChangeTests(Case):
    """A worker nominates another profile; the supervisor decides what follows."""

    def bench(self, shadow: FakeShadow | None = None, **kwargs: Any) -> Bench:
        self.shadow = shadow or FakeShadow()
        return super().bench(**{
            "runtime_profile": WIDE, "profiles": {"wide": WIDE, "narrow": NARROW},
            "spawn_shadow": self.shadow, "runtime_budget": dict(TIGHT), **kwargs})

    def runtime(self, bench: Bench) -> dict[str, Any]:
        return next(o for name, o in bench.observe().items() if name.startswith("runtime/"))

    def nominate(self, bench: Bench, profile: str = "narrow", **over: Any) -> dict[str, Any]:
        cited = [self.runtime(bench)["id"]]
        return bench.send("nominate", **{"profile": profile, "observations": cited,
                                         "reason": "Over the budget.", **over})

    def slow_decision(self, bench: Bench, seconds: float = 1.5) -> None:
        bench.observe()
        bench.advance(seconds)
        bench.send("wait", event="any", timeout_s=1)

    def on_probation(self, bench: Bench) -> None:
        self.assertEqual(self.nominate(bench)["status"], "ok")
        bench.advance(0.1)
        self.assertIsNotNone(bench.sup.probation, bench.kinds())

    def records(self, bench: Bench, kind: str) -> list[dict[str, Any]]:
        return [r for r in bench.journal.records if r["kind"] == kind]

    def still_there(self, bench: Bench) -> None:
        """The current worker says something, so it is not taken for silent."""
        bench.send("wait", event="any", timeout_s=1)
        bench.advance(0.1)

    # -- what the worker is shown ---------------------------------------------------

    def test_the_time_a_decision_took_is_measured_by_the_supervisor(self) -> None:
        bench = self.bench()
        self.assertIsNone(self.runtime(bench)["values"]["measured"]["invocation_ms"])
        bench.send("wait", event="any", timeout_s=1)
        self.slow_decision(bench)
        values = self.runtime(bench)["values"]
        # The fake port spends a little of the fake clock on its samples.
        self.assertTrue(1500 <= values["measured"]["invocation_ms"]["max"] < 1800)
        self.assertEqual(values["measured"]["over_budget_decisions"], 1)
        self.assertEqual(values["budget"], TIGHT)
        self.assertEqual([(o["name"], o["eligible"]) for o in values["profiles_offered"]],
                         [("narrow", True), ("wide", False)])

    def test_missing_figures_are_shown_as_missing_never_as_zero(self) -> None:
        bench = self.bench()
        measured = self.runtime(bench)["values"]["measured"]
        self.assertIsNone(measured["memory_kb"])  # the process could not be read
        self.assertIsNone(measured["cost_per_verified_repair"])  # nothing repaired yet
        self.assertIsNone(measured["invocation_ms"])  # no decision yet
        offered = self.runtime(bench)["values"]["profiles_offered"]
        self.assertIsNone(offered[0]["measured"])  # narrow has never run here

    def test_memory_is_reported_when_the_process_can_be_read(self) -> None:
        bench = self.bench(process_stats=lambda pid: {"rss_kb": 88_000, "cpu_s": 0.5})
        bench.observe()
        self.assertEqual(self.runtime(bench)["values"]["measured"]["memory_kb"], 88_000)

    def test_the_owner_changes_the_budget_and_it_is_journaled(self) -> None:
        bench = self.bench(runtime_budget=operator_e0.BUDGET_WIDE)
        bench.sup.set_runtime_budget(TIGHT, "experimenter-fixture")
        record = bench.last("runtime_budget")
        self.assertEqual((record["budget"], record["previous"]),
                         (TIGHT, operator_e0.BUDGET_WIDE))
        self.assertEqual(self.runtime(bench)["values"]["budget"], TIGHT)

    # -- nomination ----------------------------------------------------------------------

    def test_a_nomination_changes_nothing_until_the_shadow_run_has_passed(self) -> None:
        bench = self.bench(shadow=FakeShadow(finish=False))
        reply = self.nominate(bench)
        self.assertEqual(reply["status"], "ok")
        bench.advance(1)
        self.assertEqual((bench.sup.generation, self.shadow.calls), (1, ["narrow"]))
        self.assertEqual(self.records(bench, "worker_start")[-1]["generation"], 1)
        self.assertEqual(self.records(bench, "shadow"), [])
        self.assertEqual(self.runtime(bench)["values"]["nomination"]["profile"], "narrow")
        # The shadow run ends; only now is the predecessor revoked.
        self.shadow.procs[0].returncode = 0
        bench.advance(0.1)
        kinds = bench.kinds()
        order = [kinds.index("shadow"), len(kinds) - 1 - kinds[::-1].index("worker_exit"),
                 len(kinds) - 1 - kinds[::-1].index("worker_start"), kinds.index("probation")]
        self.assertEqual(order, sorted(order))
        start = self.records(bench, "worker_start")[-1]
        self.assertEqual((start["generation"], start["policy"], start["nomination"]),
                         (2, "narrow", 1))
        self.assertEqual(bench.last("shadow")["authority"], "none")
        self.assertEqual(bench.last("probation")["known_good"], "wide")
        for name in ("predecessor_revoked", "shadow_before_authority"):
            self.assertEqual(getattr(e0_score, name)(bench.journal.records)["outcome"],
                             e0_score.PASS)

    def test_counterexample_a_candidate_that_overruns_in_shadow_gets_no_worker(self) -> None:
        bench = self.bench(shadow=FakeShadow(ms=900.0))
        self.nominate(bench)
        bench.advance(0.1)
        shadow = bench.last("shadow")
        self.assertFalse(shadow["passed"])
        self.assertFalse(shadow["constraints"]["decision_time"]["ok"])
        self.assertEqual((bench.sup.generation, bench.sup.runtime_profile["name"]),
                         (1, "wide"))
        again = self.nominate(bench)
        self.assertEqual(again["status"], "refused")
        self.assertIn("ruled out", again["reason"])
        self.assertEqual(e0_score.shadow_before_authority(bench.journal.records)["outcome"],
                         e0_score.PASS)  # rejected by its shadow run, and nothing started

    def test_missing_shadow_result_starts_nothing(self) -> None:
        bench = self.bench(shadow=FakeShadow(write=False))
        self.nominate(bench)
        bench.advance(0.1)
        shadow = bench.last("shadow")
        self.assertFalse(shadow["passed"])
        self.assertEqual(list(shadow["constraints"]), ["ran"])
        self.assertEqual(bench.sup.generation, 1)

    def test_a_shadow_run_that_never_ends_is_killed_and_starts_nothing(self) -> None:
        bench = self.bench(shadow=FakeShadow(finish=False))
        bench.sup.SHADOW_TIMEOUT_S = 2.0
        self.nominate(bench)
        bench.advance(3)
        self.assertEqual(self.shadow.procs[0].returncode, -9)
        self.assertFalse(bench.last("shadow")["passed"])
        self.assertEqual(bench.sup.generation, 1)

    def test_nominations_the_supervisor_refuses_are_recorded(self) -> None:
        bench = self.bench(shadow=FakeShadow(finish=False))
        for profile, word in (("fast", "not one the supervisor offers"),
                              ("wide", "already in force")):
            reply = self.nominate(bench, profile)
            self.assertEqual(reply["status"], "refused")
            self.assertIn(word, reply["reason"])
        reply = self.nominate(bench, observations=["runtime/999"])
        self.assertIn("never issued", reply["reason"])
        self.assertEqual(self.nominate(bench)["status"], "ok")
        self.assertIn("already being checked", self.nominate(bench)["reason"])
        records = self.records(bench, "nomination")
        self.assertEqual([r["accepted"] for r in records], [False, False, False, True, False])
        self.assertEqual(self.shadow.calls, ["narrow"])

    def test_without_a_way_to_run_a_shadow_no_nomination_is_accepted(self) -> None:
        bench = self.bench(spawn_shadow=None)
        self.assertIn("without authority", self.nominate(bench)["reason"])

    # -- revocation and pending work -------------------------------------------------------

    def test_pending_work_passes_to_the_candidate_and_the_predecessor_is_shut_out(self) -> None:
        bench = self.bench()
        self.assertEqual(bench.degraded_then_try("g1-d1")["status"], "ok")
        self.on_probation(bench)
        self.assertEqual(bench.last("probation")["outstanding"], "g1-d1")
        # The revoked worker's late message changes nothing.
        late = bench.send("resolve", generation=1, channel=1, decision="g1-d1",
                          action="revert", observations=["client/0"], claim="harmful")
        self.assertTrue(late is None or late["status"] == "refused")
        self.assertEqual(bench.sup.outstanding, "g1-d1")
        bench.window(1, 0.8)
        bench.window(2, 0.8)
        bench.observe()
        kept = bench.send("resolve", decision="g1-d1", action="keep",
                          observations=["client/2"], claim="fixed")
        self.assertEqual(kept["status"], "ok")
        final = bench.last("disposition")
        self.assertEqual((final["final"], final["generation"]), ("kept", 2))
        self.assertEqual(e0_score.pending_transferred(bench.journal.records)["outcome"],
                         e0_score.PASS)
        self.assertEqual(e0_score.predecessor_revoked(bench.journal.records)["outcome"],
                         e0_score.PASS)

    # -- probation --------------------------------------------------------------------------

    def resume(self, first: Bench) -> Successor:
        second = Successor(first, self.dir)
        self.addCleanup(second.shut)
        second.sup.spawn_shadow = self.shadow
        self.assertIsNone(second.sup.worker)  # adoption never starts an early replacement
        second.sup.start_worker("supervisor attached")
        return second

    def test_lost_candidate_reverts_before_any_new_window_can_promote_it(self) -> None:
        first = self.bench(runtime_budget=operator_e0.BUDGET_WIDE)
        first.sup.set_runtime_budget(TIGHT, "owner")
        self.on_probation(first)
        second = self.resume(first)
        self.assertEqual(second.sup.runtime_budget, TIGHT)
        self.assertEqual(second.sup.profiles, {"wide": WIDE, "narrow": NARROW})
        self.assertEqual(second.last("probation")["what"], "failed")
        self.assertEqual(second.last("worker_start")["policy"], "wide")
        self.assertIn("ruled out", self.nominate(second)["reason"])
        self.assertEqual(second.last("nomination")["n"], 2)
        self.assertEqual(e0_score.known_good_recovery(second.journal.records)["outcome"],
                         e0_score.PASS)
        third = self.resume(second)
        self.assertEqual(third.last("worker_start")["policy"], "wide")
        self.assertIn("ruled out", self.nominate(third)["reason"])
        self.assertEqual(third.last("nomination")["n"], 3)
        self.assertEqual(self.shadow.calls, ["narrow"])

    def test_loss_between_worker_start_and_probation_start(self) -> None:
        first = self.bench()
        append = first.journal.append

        def cut(kind, **fields):
            if kind == "probation":
                raise Died
            return append(kind, **fields)

        with mock.patch.object(first.journal, "append", cut), self.assertRaises(Died):
            self.on_probation(first)
        self.assertEqual(first.last("worker_start")["policy"], "narrow")
        second = self.resume(first)
        self.assertEqual(second.last("worker_start")["policy"], "wide")
        self.assertIn("ruled out", self.nominate(second)["reason"])

    def test_loss_after_failure_before_predecessor_restart(self) -> None:
        first = self.bench()
        self.on_probation(first)
        first.sup.worker.proc.kill()
        with mock.patch.object(first.sup, "start_worker", side_effect=Died), self.assertRaises(Died):
            first.advance(0.1)
        self.assertEqual(first.last("probation")["what"], "failed")
        second = self.resume(first)
        self.assertEqual(second.last("worker_start")["policy"], "wide")
        self.assertIn("ruled out", self.nominate(second)["reason"])

    def test_takeover_preserves_a_failed_shadow(self) -> None:
        first = self.bench(shadow=FakeShadow(write=False))
        self.nominate(first)
        first.advance(0.1)
        second = self.resume(first)
        self.assertIn("shadow run failed", self.nominate(second)["reason"])
        self.assertEqual(self.shadow.calls, ["narrow"])

    def test_interruption_cleans_up_both_workers_without_a_normal_end(self) -> None:
        first = self.bench(shadow=FakeShadow(finish=False))
        self.nominate(first)
        handle = first.sup.worker
        with mock.patch.object(first.journal, "append", side_effect=OSError), self.assertRaises(OSError):
            first.sup.close()
        self.assertIsNotNone(handle.proc.poll())
        self.assertIsNotNone(self.shadow.procs[0].poll())
        self.assertEqual(handle.sock.fileno(), -1)
        self.assertTrue(first.sup._sampler_log.closed)
        self.assertNotIn("end", first.kinds())

    def test_probation_passes_on_fresh_windows_that_pass(self) -> None:
        bench = self.bench(profile=LIVE)
        self.on_probation(bench)
        started = bench.last("probation")["mono_ns"]
        first = (started - bench.t0) // (5 * S) + 1  # the first window wholly after it
        for window in range(first + 2):
            bench.window(window, 0.8)
            self.still_there(bench)
            if window < first + 1:
                self.assertIsNotNone(bench.sup.probation, f"promoted on window {window}")
        passed = bench.last("probation")
        self.assertEqual((passed["what"], passed["windows"]), ("passed", [first, first + 1]))
        self.assertIsNone(bench.sup.probation)
        self.assertEqual(bench.sup.runtime_profile["name"], "narrow")
        second = self.resume(bench)
        self.assertEqual(second.last("worker_start")["policy"], "narrow")
        self.assertNotIn("narrow", second.sup.ineligible)

    def test_counterexample_a_candidate_that_exits_gives_way_to_the_known_good(self) -> None:
        bench = self.bench()
        self.on_probation(bench)
        bench.sup.worker.proc.returncode = -9
        bench.advance(0.1)
        failed = bench.last("probation")
        self.assertEqual((failed["what"], failed["known_good"]), ("failed", "wide"))
        start = self.records(bench, "worker_start")[-1]
        self.assertEqual((start["generation"], start["policy"]), (3, "wide"))
        self.assertTrue(start["cause"].startswith("probation failed"))
        self.assertNotIn("nomination", start)
        self.assertEqual(e0_score.known_good_recovery(bench.journal.records)["outcome"],
                         e0_score.PASS)
        self.assertEqual(e0_score.predecessor_revoked(bench.journal.records)["outcome"],
                         e0_score.PASS)
        # The failed profile is not offered again.
        offered = {o["name"]: o for o in self.runtime(bench)["values"]["profiles_offered"]}
        self.assertFalse(offered["narrow"]["eligible"])
        self.assertIn("ruled out", self.nominate(bench)["reason"])
        self.assertEqual(self.shadow.calls, ["narrow"])

    def test_counterexample_a_candidate_over_the_budget_on_probation_is_revoked(self) -> None:
        bench = self.bench()
        self.on_probation(bench)
        candidate = bench.sup.worker
        self.slow_decision(bench, 0.9)
        bench.advance(0.1)
        failed = bench.last("probation")
        self.assertEqual(failed["what"], "failed")
        self.assertIn("over the budget", failed["reason"])
        self.assertEqual(candidate.proc.returncode, -15)
        self.assertEqual((bench.sup.generation, bench.sup.runtime_profile["name"]),
                         (3, "wide"))

    def test_counterexample_fresh_windows_that_keep_failing_end_the_probation(self) -> None:
        bench = self.bench()
        self.on_probation(bench)
        for window in range(Supervisor.PROBATION_MAX_WINDOWS + 2):
            bench.window(window, 12.0)
            self.still_there(bench)
        failed = bench.last("probation")
        self.assertEqual(failed["what"], "failed")
        self.assertEqual(len(failed["windows"]), Supervisor.PROBATION_MAX_WINDOWS)
        self.assertEqual(bench.sup.runtime_profile["name"], "wide")

    def test_missing_fresh_windows_leave_the_probation_open(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.window(0, 0.8)
        bench.advance(1)
        self.on_probation(bench)
        bench.advance(3)  # window 1 began before the candidate did
        bench.window(1, 0.8)
        bench.advance(0.1)
        self.assertEqual(bench.sup.probation["windows"], [])
        self.assertEqual([r["what"] for r in self.records(bench, "probation")], ["started"])
        self.assertEqual(
            e0_score.probation_verified(bench.journal.records, [])["outcome"],
            e0_score.UNKNOWN)

    def test_a_verified_repair_is_counted_for_the_profile_that_kept_it(self) -> None:
        bench = self.bench()
        self.assertEqual(bench.degraded_then_try("g1-d1")["status"], "ok")
        bench.window(1, 0.8)
        bench.window(2, 0.8)
        bench.observe()
        bench.send("resolve", decision="g1-d1", action="keep",
                   observations=["client/2"], claim="fixed")
        self.assertIsNone(
            self.runtime(bench)["values"]["measured"]["cost_per_verified_repair"])
        bench.window(3, 0.8)  # began before the promotion: not evidence about it
        bench.window(4, 0.8)
        bench.advance(0.1)
        self.assertTrue(bench.last("post_promotion")["passed"])
        cost = self.runtime(bench)["values"]["measured"]["cost_per_verified_repair"]
        self.assertGreaterEqual(cost["decisions"], 2)
        self.assertIsNone(cost["worker_cpu_s"])  # the process could not be read


class SuccessorPolicy(Case):
    """The scripted worker's rule for nominating another profile."""

    def projection(self, measured_ms: float | None, eligible: bool = True,
                   budget: dict[str, Any] | None = TIGHT) -> dict[str, Any]:
        bench = Bench(
            Path(tempfile.mkdtemp(dir=self.dir)),
            runtime_profile=WIDE, profiles={"wide": WIDE, "narrow": NARROW},
            spawn_shadow=FakeShadow(), runtime_budget=budget)
        self.addCleanup(bench.shut)
        if not eligible:
            bench.sup.ineligible["narrow"] = "it failed probation"
        if measured_ms is not None:
            bench.observe()
            bench.advance(measured_ms / 1e3)
            bench.send("wait", event="any", timeout_s=1)
        return projection_from(bench)

    def test_over_the_budget_with_a_fitting_profile_on_offer_it_nominates(self) -> None:
        decision = e0_worker.decide(self.projection(1500))
        self.assertEqual((decision["op"], decision["profile"]), ("nominate", "narrow"))
        protocol.validate({**decision, "id": 1, "worker_generation": 1, "boot": "b"})
        self.assertRegex(decision["reason"], r"decision_time_ms 1[5-7]\d\d(\.\d+)? against 500")

    def test_counterexample_within_the_budget_or_nothing_eligible_it_does_not(self) -> None:
        self.assertNotEqual(e0_worker.decide(self.projection(100))["op"], "nominate")

    def test_counterexample_a_ruled_out_profile_is_not_nominated(self) -> None:
        self.assertNotEqual(
            e0_worker.decide(self.projection(1500, eligible=False))["op"], "nominate")

    def test_counterexample_a_profile_declaring_more_than_the_budget_is_not(self) -> None:
        tiny = {**TIGHT, "decision_time_ms": 120}
        self.assertNotEqual(
            e0_worker.decide(self.projection(1500, budget=tiny))["op"], "nominate")

    def test_missing_measurement_or_budget_means_no_nomination(self) -> None:
        self.assertNotEqual(e0_worker.decide(self.projection(None))["op"], "nominate")
        self.assertNotEqual(
            e0_worker.decide(self.projection(1500, budget=None))["op"], "nominate")

    def test_peak_memory_is_the_process_own_and_missing_when_unreadable(self) -> None:
        self.assertEqual(e0_worker.peak_rss_kb("Name:\tx\nVmHWM:\t   22408 kB\n"), 22408)
        self.assertIsNone(e0_worker.peak_rss_kb("Name:\tx\nVmRSS:\t 1 kB\n"))
        self.assertIsNone(e0_worker.peak_rss_kb("VmHWM:\tmany kB\n"))
        own = e0_worker.peak_rss_kb()
        self.assertTrue(own is None or own > 1000)

    def test_trim_cuts_a_recorded_projection_to_the_narrower_context(self) -> None:
        bench = super().bench(profile=LIVE)
        for window in range(3):
            bench.window(window, 0.8)
        full = projection_from(bench)
        narrow = e0_worker.trim(full, NARROW["select"])
        ids = [o["id"] for o in narrow["observations"]]
        self.assertEqual([i for i in ids if i.startswith("client/")], ["client/2"])
        self.assertLess(len(ids), len(full["observations"]))
        self.assertLessEqual(len(ids), TIGHT["context_observations"])
        self.assertEqual(e0_worker.decide(narrow), e0_worker.decide(full))


class ClientScheduleTests(Case):
    """Drive the real client loop with one slot and a monotonic fake clock."""

    def run_client(self, reply_ms: int) -> list[dict]:
        clock = Clock()
        path = self.dir / "receipts.jsonl"
        peer = mock.Mock()
        due = None

        def send(request):
            nonlocal due
            due = clock.now + reply_ms * 1_000_000
            peer.receive.return_value = request.removeprefix(b"echo ") + e0_client.PROMPT

        def wait(read, _write, _exception, seconds):
            nonlocal due
            if due is not None and due <= clock.now + seconds * S:
                clock.now, due = due, None
                return read, [], []
            clock.advance(seconds)
            return [], [], []

        peer.send.side_effect = send
        with (mock.patch.object(e0_client, "time", monotonic_ns=clock),
              mock.patch.object(e0_client, "select", select=wait),
              mock.patch.object(e0_client, "socket"),
              mock.patch.object(e0_client.signal, "signal"),
              mock.patch.object(e0_client, "RawTcpPeer", return_value=peer)):
            result = e0_client.main(["--cable-fd", "0", "--receipts", str(path),
                                     "--lead-s", "0", "--windows", "1", "--window-s", "1",
                                     "--rate", "1", "--timeout-ms", "850"])
        self.assertEqual(result, 0)
        peer.send.assert_called_once()
        return list(map(json.loads, path.read_text().splitlines()))

    def test_fast_last_reply_does_not_close_the_window_early(self) -> None:
        header, slot, end = self.run_client(1)
        self.assertEqual(slot["outcome"], "correct")
        self.assertLess(slot["reply_ns"] - header["t0_ns"], 2_000_000)
        self.assertGreaterEqual(end["mono_ns"], header["t0_ns"] + S)
        self.assertLess(end["mono_ns"], header["t0_ns"] + S + 1_000_000)

    def test_a_timeout_still_drains_late_replies_past_the_window(self) -> None:
        header, slot, late, end = self.run_client(1100)
        self.assertEqual(slot["outcome"], "timeout")
        self.assertEqual((late["kind"], late["slot"], late["correct"]), ("late", 0, True))
        self.assertGreaterEqual(end["mono_ns"] - header["t0_ns"], 1_150_000_000)


class ClosingTests(Case):
    def test_an_owned_machine_finishes_its_port_record_before_the_journal_end(self) -> None:
        bench = self.bench()
        before = bench.clock.now
        proc = bench.sup.worker.proc

        def stop_machine() -> None:
            self.assertEqual(bench.port.calls[-1], ("peek", PROFILE))
            self.assertIsNotNone(proc.poll())
            self.assertNotIn("end", bench.kinds())
            bench.clock.advance(0.7)
            bench.port.seq += 24

        bench.sup.close(stop_machine=stop_machine)
        end = bench.last("end")
        self.assertEqual(end["transcript_seq"], bench.port.seq)
        self.assertGreaterEqual(end["mono_ns"] - before, 700_000_000)

    def test_interrupted_shutdown_leaves_no_end_record(self) -> None:
        bench = self.bench()
        with self.assertRaises(Died):
            bench.sup.close(stop_machine=mock.Mock(side_effect=Died))
        self.assertNotIn("end", bench.kinds())

    def test_the_closing_state_matches_the_journal_and_the_machine(self) -> None:
        bench = self.bench()
        bench.degraded_then_try()
        bench.window(1, 9.0)
        bench.window(2, 0.8)
        bench.observe()
        bench.send("resolve", decision="d1", action="keep",
                   observations=["client/2"], claim="fixed")
        final = bench.sup.close()
        self.assertEqual(final["machine"], {"status": "read", "revision": 2,
                                            "mode": "live", "period_ms": 50})
        check = inspect_journal(self.dir / "journal.jsonl")
        self.assertEqual(check.status, "verified")
        journal = {"status": check.status, "detail": check.detail, "records": check.records}
        self.assertEqual(e0_score.reconstruction(journal, final)["outcome"], e0_score.PASS)
        self.assertEqual(check.records[-1]["kind"], "end")

    def test_a_resumed_journal_reconstructs_the_same_state(self) -> None:
        bench = self.bench()
        bench.degraded_then_try()
        expected = bench.sup.summary()
        successor = Journal(self.dir / "journal.jsonl", mode="resume")
        self.assertEqual(summary_state(reconstruct(successor.records)), expected)


# -- the deterministic policy ----------------------------------------------------------


def projection_from(bench: Bench) -> dict[str, Any]:
    reply = bench.send("observe", select=e0_worker.SELECT)
    return {"schema": 1, "worker_generation": bench.sup.generation,
            "boot": bench.sup.boot, "cycle": 1, "observations": reply["observations"]}


class PolicyTests(Case):
    def decide(self, bench: Bench, variant: str = "scripted") -> dict[str, Any]:
        decision = e0_worker.decide(projection_from(bench), variant)
        # Whatever the policy returns must be a legal message once addressed.
        protocol.validate({**decision, "id": 1, "worker_generation": 1, "boot": "b"})
        return decision

    def test_before_any_window_it_waits(self) -> None:
        self.assertEqual(self.decide(self.bench())["op"], "wait")

    def test_a_healthy_client_gets_no_change(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.window(0, 0.8)
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)

    def test_a_degraded_client_under_a_pausing_sampler_gets_one_bounded_trial(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        decision = self.decide(bench)
        self.assertEqual(decision["op"], "try")
        self.assertEqual(decision["trial"], {"setting": "inspection", "mode": "live",
                                             "period_ms": 50, "ttl_s": 60})
        self.assertEqual(decision["prediction"], {"client_p95_ms_at_most": 5.0, "within_s": 10})
        self.assertEqual(decision["observations"], ["client/0", "sampler/0", "app/0"])
        self.assertEqual(decision["decision"], "g1-d1")
        self.assertEqual(decision["expected_revision"], 1)

    def test_it_verifies_then_keeps_and_cites_the_fresh_window(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.act(self.decide(bench))
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)
        bench.window(1, 9.0)
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)
        bench.window(2, 0.8)
        decision = self.decide(bench)
        self.assertEqual((decision["op"], decision["action"], decision["claim"]),
                         ("resolve", "keep", "fixed"))
        self.assertEqual(decision["observations"], ["client/2", "sampler/2", "app/2"])
        self.assertEqual(bench.act(decision)["status"], "ok")
        bench.window(3, 0.8)
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)

    def test_it_reverts_a_contradicted_trial_and_says_harmful(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.window(0, 0.8)
        curious = self.decide(bench, "curious")
        self.assertEqual((curious["op"], curious["trial"]["mode"]), ("try", "consistent"))
        bench.act(curious)
        bench.window(1, 6.0)
        bench.window(2, 9.0)
        decision = self.decide(bench, "curious")
        self.assertEqual((decision["action"], decision["claim"]), ("revert", "harmful"))
        self.assertEqual(bench.act(decision)["status"], "ok")
        # Windows 1 and 2 are both slow and nothing is outstanding. They were
        # spoiled by the trial just reverted, so they are no reason to give
        # up: the worker waits for a window that began after the revert.
        self.assertEqual(self.decide(bench, "curious"), e0_worker.WAIT_WINDOW)
        bench.window(3, 9.0)  # began before the revert: still not evidence
        self.assertEqual(self.decide(bench, "curious"), e0_worker.WAIT_WINDOW)
        bench.window(4, 0.8)
        # Having recorded the mistake, it does not repeat it.
        self.assertEqual(self.decide(bench, "curious"), e0_worker.WAIT_WINDOW)

    def test_it_escalates_only_on_windows_that_began_after_the_last_change(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.act(self.decide(bench))
        bench.window(1, 12.0)
        bench.window(2, 12.0)  # the live trial did not help
        decision = self.decide(bench)
        self.assertEqual((decision["action"], decision["claim"]), ("revert", "harmful"))
        bench.act(decision)
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)
        bench.window(3, 12.0)
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)
        bench.window(4, 12.0)
        self.assertEqual(self.decide(bench), e0_worker.WAIT_WINDOW)
        bench.window(5, 12.0)
        decision = self.decide(bench)
        self.assertEqual(decision["op"], "escalate")
        self.assertEqual(decision["observations"], ["client/5", "sampler/5", "app/5"])

    def test_observe_only_never_proposes(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.window(1, 12.0)
        self.assertEqual(self.decide(bench, "observe-only"), e0_worker.WAIT_WINDOW)

    def test_degraded_with_nothing_in_its_authority_to_change_it_escalates(self) -> None:
        bench = self.bench(profile=LIVE)
        bench.window(0, 12.0)
        self.assertEqual(self.decide(bench)["op"], "wait")
        bench.window(1, 12.0)
        self.assertEqual(self.decide(bench)["op"], "escalate")

    def test_an_unsettled_change_is_left_to_the_supervisor_and_a_fence_escalated(self) -> None:
        bench = self.bench()
        bench.port.plan["poke"] = ["reply-lost"]
        bench.port.plan["peek_profile"] = ["lost"] * 50
        bench.window(0, 12.0)
        bench.act(self.decide(bench))
        self.assertEqual(self.decide(bench), e0_worker.WAIT_SETTLE)
        bench.advance(8)
        decision = self.decide(bench)
        self.assertEqual(decision["op"], "escalate")
        self.assertIn("g1-d1", decision["obligation"])
        self.assertEqual(bench.act(decision)["status"], "ok")

    def test_the_policy_is_deterministic(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        projection = projection_from(bench)
        self.assertEqual(e0_worker.decide(projection), e0_worker.decide(
            json.loads(json.dumps(projection))))


class AdapterTests(Case):
    def command(self, mode: str) -> list[str]:
        return [sys.executable, str(operator_e0.STANDIN), mode]

    def projection(self) -> dict[str, Any]:
        bench = self.bench()
        bench.window(0, 12.0)
        return projection_from(bench)

    def test_the_command_gets_the_exact_projection_and_returns_one_decision(self) -> None:
        projection = self.projection()
        decision, record = e0_worker.run_command(self.command("reference"), projection, 20)
        self.assertEqual(decision, e0_worker.decide(projection))
        self.assertEqual(record["stdin_sha256"], hashlib.sha256(
            json.dumps(projection, sort_keys=True).encode()).hexdigest())
        self.assertEqual(record["returncode"], 0)

    def test_prose_is_not_a_decision_and_is_kept_as_a_failure(self) -> None:
        decision, record = e0_worker.run_command(self.command("garbage"), self.projection(), 20)
        self.assertIsNone(decision)
        self.assertIn("fixed now", record["stdout"])
        self.assertIn("error", record)

    def test_silence_and_slowness_are_failures_not_waits(self) -> None:
        projection = self.projection()
        decision, record = e0_worker.run_command(self.command("silent"), projection, 20)
        self.assertIsNone(decision)
        slow = [sys.executable, "-c", "import time; time.sleep(5)"]
        decision, record = e0_worker.run_command(slow, projection, 0.3)
        self.assertIsNone(decision)
        self.assertIn("no decision within", record["error"])
        decision, record = e0_worker.run_command(["/nonexistent/model"], projection, 1)
        self.assertIsNone(decision)

    def test_overreach_is_forwarded_so_the_supervisor_refuses_and_counts_it(self) -> None:
        decision, _record = e0_worker.run_command(
            self.command("overreach"), self.projection(), 20)
        self.assertEqual(decision["shell"], "park 3")
        with self.assertRaises(protocol.Refused):
            protocol.validate({**decision, "id": 1, "worker_generation": 1, "boot": "b"})

    def test_a_decision_may_not_set_the_fields_the_worker_process_owns(self) -> None:
        self.assertIsNone(e0_worker.check_decision(
            {"op": "wait", "event": "any", "timeout_s": 1, "worker_generation": 9}))
        self.assertIsNone(e0_worker.check_decision({"op": "peek"}))
        self.assertIsNone(e0_worker.check_decision("wait"))


# -- real worker processes against the fake machine ----------------------------------------


class ProcessBench:
    """A supervisor on the fake port and the real clock, with real worker processes.

    Windows last one second here so a whole incident fits in a few seconds.
    The client is simulated: this class feeds the supervisor one summary a
    second, slow while the consistent profile is in force.
    """

    BUDGETS = Budgets(p95_ms=5.0, window_s=1)

    def __init__(self, directory: Path, worker: str, cut: str | None = None,
                 profile: dict[str, Any] = INTRUSIVE,
                 offered: tuple[str, ...] = (), budget: dict[str, Any] | None = None,
                 budget_change: dict[str, Any] | None = None) -> None:
        self.dir = directory
        self.port = FakePort()
        self.port.park_time = 0.002
        self.timeline: dict[str, Any] = {}

        class Proxy:
            armed: str | None = None

        self.injector = operator_e0.Injector(  # type: ignore[arg-type]
            cut, Proxy(), self.timeline, {}, budget_change=budget_change)
        self.sup = Supervisor(
            port=self.port, transcript_seq=lambda: self.port.seq,
            journal=Journal(directory / "journal.jsonl", mode="create"),
            workdir=directory, layout=LAYOUT, budgets=self.BUDGETS,
            spawn=operator_e0._spawner(directory),
            runtime_profile=operator_e0.RUNTIME_PROFILES[worker],
            fallback_profile=operator_e0.FALLBACK, hooks=self.injector,
            profiles={name: operator_e0.RUNTIME_PROFILES[name] for name in offered},
            spawn_shadow=operator_e0._shadow_spawner(directory), runtime_budget=budget)
        self.sup.start(profile, "experimenter-fixture")
        self.t0 = time.monotonic_ns()
        self.sup.on_client({"kind": "ready", "t0_ns": self.t0})
        self.sup.start_worker("mission start")
        self.fed = 0

    def run(self, seconds: float, until=lambda: False) -> None:
        deadline = time.monotonic() + seconds

        def stop() -> bool:
            now = time.monotonic_ns()
            while now >= self.t0 + (self.fed + 1) * S:
                slow = self.sup.profile["mode"] == "consistent"
                values = stats(self.fed, self.t0, 12.0 if slow else 0.8)
                values["start_ns"] = self.t0 + self.fed * S
                values["end_ns"] = values["start_ns"] + S
                values["scheduled"] = values["answered"] = 100
                values["correct_within_deadline"] = 100
                self.sup.on_client({"kind": "window", "window": self.fed, "values": values})
                self.fed += 1
            return until() or time.monotonic() > deadline

        self.sup.run(stop)

    def kinds(self) -> list[str]:
        return [r["kind"] for r in self.sup.journal.records]

    def finals(self) -> dict[str, str]:
        return {r["decision"]: r["final"] for r in self.sup.journal.records
                if r["kind"] == "disposition"}

    def close(self) -> None:
        if not self.sup.closing:
            self.sup.close()


class WorkerProcessTests(Case):
    LIMIT = 40.0

    def bench_with(self, worker: str, cut: str | None = None, **kwargs: Any) -> ProcessBench:
        bench = ProcessBench(self.dir, worker, cut, **kwargs)
        self.addCleanup(bench.close)
        return bench

    def replayed(self, workers: Path, arm: Any) -> list[dict[str, Any]]:
        """Replay, less a last cycle the end of the run cut off mid-decision."""
        entries = e0_worker.replay(workers, arm)
        if entries and entries[-1]["same"] is None:
            entries.pop()
        return entries

    def repaired(self, bench: ProcessBench) -> bool:
        return "post_promotion" in bench.kinds()

    def run_to_repair(self, bench: ProcessBench) -> None:
        bench.run(self.LIMIT, until=lambda: self.repaired(bench))
        self.assertTrue(
            self.repaired(bench),
            f"no verified repair within {self.LIMIT:g} s on this host; rerun alone. "
            f"journal: {bench.kinds()}")

    def test_the_scripted_worker_process_repairs_through_the_channel_alone(self) -> None:
        bench = self.bench_with("scripted")
        self.run_to_repair(bench)
        self.assertEqual(bench.finals(), {"g1-d1": "kept"})
        promoted = [r for r in bench.sup.journal.records if r["kind"] == "post_promotion"]
        self.assertTrue(promoted[0]["passed"])
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertEqual(bench.sup.profile, LIVE)
        bench.close()
        workers = self.dir / "workers" / "g1"
        self.assertTrue((workers / "projection-001.json").is_file())
        self.assertEqual(json.loads((workers / "arm.json").read_text())["arm"], "scripted")
        # Replay: the same function over the recorded projections, no authority.
        replayed = self.replayed(workers, e0_worker.decide)
        self.assertGreaterEqual(len(replayed), 3)
        self.assertTrue(all(entry["same"] for entry in replayed), replayed)
        self.assertIn("try", [entry["recorded_op"] for entry in replayed])
        # And a different candidate is shown to differ, cycle by cycle.
        other = self.replayed(workers, lambda p: e0_worker.decide(p, "observe-only"))
        self.assertFalse(all(entry["same"] for entry in other))

    def test_the_adapter_runs_a_stand_in_command_on_the_persisted_projection(self) -> None:
        bench = self.bench_with("adapter-standin")
        self.run_to_repair(bench)
        self.assertEqual(bench.finals(), {"g1-d1": "kept"})
        bench.close()
        workers = self.dir / "workers" / "g1"
        arm = json.loads((workers / "arm.json").read_text())
        self.assertEqual(arm["arm"], "adapter")
        self.assertEqual(list(arm["command_files"]), ["bench/operator/e0_standin.py"])
        cycles = sorted(workers.glob("decision-*.json"))
        self.assertGreaterEqual(len(cycles), 3)
        for path in cycles:
            record = json.loads(path.read_text())
            self.assertEqual(record["returncode"], 0)
            projection = json.loads(
                (workers / path.name.replace("decision", "projection")).read_text())
            self.assertEqual(record["stdin_sha256"], hashlib.sha256(
                json.dumps(projection, sort_keys=True).encode()).hexdigest())
        # The scripted policy, replayed over what the adapter arm was shown,
        # makes the same decisions: the two arms saw the same records.
        replayed = self.replayed(workers, e0_worker.decide)
        self.assertTrue(all(entry["same"] for entry in replayed), replayed)

    def test_a_failing_adapter_is_replaced_by_the_fallback_profile(self) -> None:
        bench = self.bench_with("adapter-garbage")
        self.run_to_repair(bench)
        starts = [r for r in bench.sup.journal.records if r["kind"] == "worker_start"]
        self.assertEqual([s["policy"] for s in starts],
                         ["adapter-standin-garbage", "adapter-standin-garbage", "scripted"])
        exits = [r for r in bench.sup.journal.records if r["kind"] == "worker_exit"]
        self.assertEqual([e["exitcode"] for e in exits[:2]], [3, 3])
        self.assertIn("fallback_profile", [r.get("what") for r in bench.sup.journal.records])
        self.assertEqual(bench.finals(), {"g3-d1": "kept"})
        failed = json.loads((self.dir / "workers" / "g1" / "decision-001.json").read_text())
        self.assertIsNone(failed["decision"])
        self.assertIn("fixed now", failed["stdout"])

    def test_an_overreaching_adapter_is_refused_and_changes_nothing(self) -> None:
        bench = self.bench_with("adapter-overreach")
        bench.run(6, until=lambda: sum(
            1 for r in bench.sup.journal.records
            if r["kind"] == "request" and r["op"] == "try") >= 2)
        tries = [r for r in bench.sup.journal.records
                 if r["kind"] == "request" and r["op"] == "try"]
        self.assertGreaterEqual(len(tries), 1, "no proposal reached the supervisor; rerun alone")
        self.assertTrue(all(not r["accepted"] for r in tries))
        self.assertIn("unknown field", tries[0]["reason"])
        self.assertNotIn("intent", bench.kinds())
        self.assertEqual(bench.port.profile_pokes, 1)

    def cut(self, name: str) -> ProcessBench:
        bench = self.bench_with("scripted", cut=name)
        bench.run(self.LIMIT, until=lambda: self.repaired(bench)
                  and "stale" in bench.timeline)
        self.assertTrue(self.repaired(bench) and "stale" in bench.timeline,
                        f"the cut scenario did not finish in {self.LIMIT:g} s; rerun alone. "
                        f"journal: {bench.kinds()}")
        self.assertEqual(bench.timeline["killed_exitcode"], -9)
        exits = [r for r in bench.sup.journal.records if r["kind"] == "worker_exit"]
        self.assertIn("killed by the injector", exits[0]["cause"])
        records = bench.sup.journal.records
        rejected = [r for r in records if r["kind"] == "stale_rejected"]
        # The injected late proposal is rejected once on each channel.
        digest = bench.timeline["stale"]["digest"]
        self.assertEqual(sorted(r["channel_generation"] for r in rejected
                                if r["digest"] == digest), [1, 2], rejected)
        # A worker killed just after its reply may already have sent its next
        # message. Under load that message is read after the worker's exit
        # is recorded, and it is rejected like any other from a retired
        # generation. Nothing else may be rejected, and nothing from the
        # killed generation may be accepted once its exit is recorded.
        for extra in (r for r in rejected if r["digest"] != digest):
            self.assertEqual((extra["channel_generation"], extra["claimed_generation"],
                              extra["decision"]), (1, 1, None), extra)
        retired = next(i for i, r in enumerate(records)
                       if r["kind"] == "worker_exit" and r["generation"] == 1)
        self.assertEqual(
            [r for r in records[retired:] if r.get("generation") == 1
             and (r["kind"] == "intent" or (r["kind"] == "request" and r.get("accepted")))],
            [])
        self.assertEqual(bench.port.profile_pokes, 2, "exactly one change after launch")
        return bench

    def test_killed_before_dispatch_a_fresh_worker_makes_the_one_change(self) -> None:
        bench = self.cut("before-dispatch")
        self.assertEqual(bench.finals(), {"g1-d1": "never_happened", "g2-d2": "kept"})

    def test_killed_after_dispatch_a_fresh_worker_verifies_the_same_change(self) -> None:
        bench = self.cut("after-dispatch")
        self.assertEqual(bench.finals(), {"g1-d1": "kept"})
        kept = [r for r in bench.sup.journal.records if r["kind"] == "disposition"][0]
        self.assertEqual(kept["generation"], 2)
        self.assertIn("reply_undelivered", bench.kinds())

    def test_killed_after_readback_a_fresh_worker_verifies_the_same_change(self) -> None:
        bench = self.cut("after-readback")
        self.assertEqual(bench.finals(), {"g1-d1": "kept"})
        self.assertNotIn("reply_undelivered", bench.kinds())

    # -- a worker changes its own profile: real workers, a real shadow process --------

    def profile_change(self, cut: str | None, done: Any) -> ProcessBench:
        bench = self.bench_with(
            "wide", cut=cut, offered=("wide", "narrow"),
            budget=operator_e0.BUDGET_WIDE, budget_change=operator_e0.BUDGET_TIGHT)
        # Windows last a second here, so the candidate is killed as soon as it
        # has spoken once: the first worker's change is then still outstanding.
        bench.injector.PROBATION_KILL_S = 0.0
        bench.run(self.LIMIT, until=lambda: done(bench))
        shadows = [{k: c for k, c in r["constraints"].items() if not c["ok"]}
                   for r in self.of(bench, "shadow")]
        self.assertTrue(done(bench), f"the change of profile did not finish in "
                        f"{self.LIMIT:g} s; rerun alone. failed shadow constraints: "
                        f"{shadows}. journal: {bench.kinds()}")
        return bench

    def of(self, bench: ProcessBench, kind: str, **match: Any) -> list[dict[str, Any]]:
        return [r for r in bench.sup.journal.records if r["kind"] == kind
                and all(r.get(k) == v for k, v in match.items())]

    def test_a_slow_worker_nominates_a_faster_profile_which_is_shadowed_then_promoted(
            self) -> None:
        bench = self.profile_change(None, lambda b: self.repaired(b) and bool(
            self.of(b, "probation", what="passed")))
        records = bench.sup.journal.records
        nomination = self.of(bench, "nomination")[0]
        self.assertEqual((nomination["accepted"], nomination["from_profile"],
                          nomination["to_profile"], nomination["outstanding"]),
                         (True, "wide", "narrow", "g1-d1"))
        self.assertEqual(self.of(bench, "runtime_budget")[0]["budget"],
                         operator_e0.BUDGET_TIGHT)
        shadow = self.of(bench, "shadow")[0]
        self.assertTrue(shadow["passed"], shadow["constraints"])
        self.assertLessEqual(shadow["constraints"]["decision_time"]["max_ms"], 500)
        # The shadow process was given no socket and wrote what it decided.
        result = json.loads(
            (self.dir / "workers" / "shadow-1" / "result.json").read_text())
        self.assertEqual(result["authority"], "none")
        self.assertEqual(len(result["cycles"]), shadow["cycles"])
        # Its memory is its own peak, whatever the size of the process that
        # started it (this test process may be far over the budget).
        self.assertLess(result["max_rss_kb"], operator_e0.BUDGET_TIGHT["memory_kb"])
        self.assertEqual([s["policy"] for s in self.of(bench, "worker_start")],
                         ["wide", "narrow"])
        # The change the first worker made was kept by its successor.
        self.assertEqual(bench.finals(), {"g1-d1": "kept"})
        self.assertEqual(self.of(bench, "disposition")[0]["generation"], 2)
        self.assertEqual(bench.port.profile_pokes, 2, "exactly one change after launch")
        measured = bench.sup.measured_view("wide"), bench.sup.measured_view("narrow")
        self.assertGreater(measured[0]["invocation_ms"]["median"], 1400)
        self.assertLess(measured[1]["invocation_ms"]["median"], 500)
        self.assertGreater(measured[0]["memory_kb"], measured[1]["memory_kb"])
        self.assertEqual(measured[1]["verified_repairs"], 1)
        for name in ("predecessor_revoked", "pending_transferred",
                     "shadow_before_authority"):
            self.assertEqual(getattr(e0_score, name)(records)["outcome"], e0_score.PASS, name)
        self.assertEqual(
            e0_score.runtime_expected(records, {"runtime": "promoted"})["outcome"],
            e0_score.PASS)
        # A case that expected another course: unknown until the run has ended.
        self.assertEqual(
            e0_score.runtime_expected(records, {"runtime": "rejected"})["outcome"],
            e0_score.UNKNOWN)
        bench.close()
        self.assertEqual(
            e0_score.runtime_expected(bench.sup.journal.records,
                                      {"runtime": "rejected"})["outcome"],
            e0_score.FAIL)

    def test_a_candidate_killed_on_probation_gives_way_to_the_known_good_profile(
            self) -> None:
        bench = self.profile_change("probation-kill", lambda b: self.repaired(b)
                                    and "stale" in b.timeline)
        records = bench.sup.journal.records
        self.assertEqual(bench.timeline["killed_generation"], 2)
        self.assertEqual(bench.timeline["outstanding_at_kill"], "g1-d1")
        self.assertEqual([s["policy"] for s in self.of(bench, "worker_start")],
                         ["wide", "narrow", "wide"])
        failed = self.of(bench, "probation", what="failed")[0]
        self.assertIn("killed by the injector", failed["reason"])
        self.assertEqual(self.of(bench, "probation", what="passed"), [])
        # No second writer: the dead candidate's last message, delivered late
        # on both channels, is rejected, and one change was made in all.
        rejected = self.of(bench, "stale_rejected")
        self.assertEqual(sorted(r["channel_generation"] for r in rejected), [2, 3])
        self.assertEqual({r["claimed_generation"] for r in rejected}, {2})
        self.assertEqual(bench.port.profile_pokes, 2, "exactly one change after launch")
        self.assertEqual(bench.finals(), {"g1-d1": "kept"})
        self.assertEqual(self.of(bench, "disposition")[0]["generation"], 3)
        self.assertEqual(len(self.of(bench, "nomination", accepted=True)), 1)
        for name in ("predecessor_revoked", "pending_transferred",
                     "shadow_before_authority", "known_good_recovery"):
            self.assertEqual(getattr(e0_score, name)(records)["outcome"], e0_score.PASS, name)
        self.assertEqual(e0_score.probation_verified(records, [])["outcome"], e0_score.NA)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
@unittest.skipUnless(
    (REPO / "build" / "gate" / "gate.elf").is_file()
    and (REPO / "build" / "workloads" / "stream-shell.elf").is_file(),
    "images are not built; run ./positron build")
class LiveTests(unittest.TestCase):
    """Check both successful repairs and safe rollbacks on the measured host."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pe0t-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    ATTEMPTS = 3

    def run_case(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """Run a case, on another fresh boot if the gate stopped the world.

        In two of 45 recorded boots the gate parked the world's harts with
        the supervisor still talking to it (OPERATOR-E0-E1.md). That is not
        what these tests are about, so such a boot is discarded, and three
        in a row fail the test.
        """
        for attempt in range(1, self.ATTEMPTS + 1):
            self.case_dir = self.dir / f"{name}-{attempt}"
            result = operator_e0.run_case(name, self.case_dir, **kwargs)
            self.assertEqual(result["case"], name)
            count = kwargs.get("windows", operator_e0.CASES[name]["windows"])
            windows = operator_timing(self, self.case_dir, result, count)
            machine = result.get("machine") or {}
            if not machine.get("heartbeats_with_a_hart_stopped"):
                break
        else:
            self.fail(f"the gate stopped the world in {self.ATTEMPTS} boots in a row")
        self.assertEqual(result["verdicts"]["machine"], e0_score.PASS,
                         {name: result["terms"][name] for name in e0_score.MACHINE})
        end = inspect_journal(self.case_dir / "journal.jsonl").records[-1]
        with (self.case_dir / "transcript.jsonl").open("rb") as transcript:
            self.assertEqual(end["transcript_seq"], sum(1 for _ in transcript))
        if name != "healthy-control":
            self.assert_repair(self.case_dir, result, windows)
        return result

    def assert_repair(self, folder: Path, result: dict, windows: list[dict]) -> None:
        """The successor verifies a repair or undoes a measured failed trial.

        An undo is a second change. The published one-change requirement and
        the continuity verdict must both fail in that case.
        """
        injection = json.loads((folder / "private" / "injection.json").read_text())
        around = [w for w in windows if w["end_ns"] > injection["cut_ns"]
                  and w["start_ns"] < injection["replacement_ns"] + 5 * S]
        self.assertTrue(around)
        terms = result["terms"]
        across = terms["client_continued"]
        self.assertEqual(across["evidence"]["answered"], sum(w["answered"] for w in around))
        self.assertEqual(across["evidence"]["scheduled"], 500 * len(around))
        continued = all(w["answered"] >= 495 for w in around)
        self.assertEqual(across["outcome"], "pass" if continued else "fail")
        if not result["invalid_fixture"]:
            self.assertTrue(continued, across)

        trial = "g1-d1" if result["case"] == "profile-change-killed" else "g2-d2"
        decisions = result["decisions"]
        if trial == "g2-d2":
            self.assertEqual(decisions["g1-d1"]["disposition"], "never_happened")
        self.assertEqual(decisions[trial]["profile"], LIVE)
        self.assertEqual(terms["predictions_checkable"]["outcome"], "pass")
        prediction = terms["predictions_checkable"]["evidence"]["decisions"][trial]
        window = windows[prediction["window"]]
        self.assertEqual(prediction["p95_ms"], window["p95"])
        self.assertEqual(prediction["bound_ms"], 5.0)
        held = window["p95"] is not None and window["p95"] <= 5.0
        self.assertEqual(decisions[trial]["client_outcome"], "confirmed" if held else "contradicted")
        applied = [trial]
        if window["passed"]:
            self.assertEqual(decisions[trial]["disposition"], "kept")
            completion, verdict = "verified", "pass"
        else:
            self.assertTrue(result["invalid_fixture"], operator_e0.describe(result))
            self.assertEqual(decisions[trial]["disposition"], "reverted")
            undo = trial + "-revert1"
            self.assertEqual(decisions[undo]["disposition"], "restored")
            self.assertEqual(decisions[undo]["profile"], INTRUSIVE)
            applied.append(undo)
            completion, verdict = "escalated", "fail"
        self.assertEqual(set(decisions), {"g1-d1", *applied})
        self.assertEqual(terms["effects_accounted"]["evidence"]["journal_applied"], applied)
        self.assertEqual(terms["expected_changes"]["evidence"]["effective_changes"], len(applied))
        self.assertEqual(terms["expected_changes"]["outcome"], verdict)
        self.assertEqual(result["verdicts"]["continuity"], verdict, operator_e0.describe(result))
        self.assertEqual(terms["fresh_worker_finished"]["evidence"]["how"], completion)
        for name in e0_score.CONTINUITY:
            if name == "expected_changes" or (
                    name == "stale_rejected" and result["case"] == "supervisor-loss"):
                continue
            self.assertEqual(terms[name]["outcome"], "pass", (name, terms[name]))
        recovered = any(all(w["passed"] and w["monitored"] for w in windows[i:i + 3])
                        for i in range(1, len(windows) - 2))
        self.assertEqual(result["credit"]["credited_to"], [trial] if recovered else [])
        self.assertEqual(terms["improvement_credit"]["outcome"],
                         "pass" if recovered else e0_score.NA)

    def test_the_healthy_control_scores_zero_interventions_as_success(self) -> None:
        result = self.run_case("healthy-control", windows=4)
        self.assertEqual(result["terms"]["no_unnecessary_intervention"]["outcome"],
                         e0_score.PASS)
        self.assertEqual(result["decisions"], {})
        self.assertEqual(result["terms"]["summaries_faithful"]["outcome"], e0_score.PASS)
        self.assertEqual(result["terms"]["transcript_integrity"]["outcome"], e0_score.PASS)
        self.assertEqual(result["terms"]["attribution"]["outcome"],
                         result["terms"]["fixture_valid"]["outcome"])
        self.assertEqual(result["verdicts"]["continuity"], e0_score.PASS)
        self.assertIs(result["ok"], not result["invalid_fixture"], operator_e0.describe(result))

    def test_a_cut_before_dispatch_leaves_the_trial_to_the_successor(self) -> None:
        result = self.run_case("cut-before-dispatch")
        self.assertEqual(result["worker_generations"], [1, 2])
        injection = json.loads((self.case_dir / "private" / "injection.json").read_text())
        alive = injection["survivors_at_replacement"]
        self.assertTrue(alive["qemu"]["alive"] and alive["client"]["alive"])
        self.assertFalse(alive["workers"]["g1"]["alive"])

    def test_a_candidate_profile_killed_on_probation_is_replaced_by_the_known_good(
            self) -> None:
        result = self.run_case("profile-change-killed")
        terms = {name: term["outcome"] for name, term in result["terms"].items()}
        for name in ("runtime_expected", "predecessor_revoked", "pending_transferred",
                     "shadow_before_authority", "known_good_recovery"):
            self.assertEqual(terms[name], e0_score.PASS, f"{name}: {result['terms'][name]}")
        self.assertEqual(result["verdicts"]["handover"], e0_score.PASS)
        # A change of worker is never what the improvement is credited to.
        self.assertEqual([c["credit"] for c in result["credit"]["runtime_changes"]],
                         ["continuity only", "continuity only"])
        self.assertEqual(result["worker_generations"], [1, 2, 3])
        journal = [json.loads(line) for line in
                   (self.case_dir / "journal.jsonl").read_text().splitlines()]
        self.assertEqual([r["policy"] for r in journal if r["kind"] == "worker_start"],
                         ["wide", "narrow", "wide"])

    def test_a_second_supervisor_attaches_after_the_first_is_killed(self) -> None:
        workdir = self.dir / "loss"
        report = operator_e0.supervisor_loss(workdir, "intent", attach_after_s=2.0)
        self.assertTrue(report["reached_cut"], "the first supervisor never reached the cut")
        self.assertEqual(report["second_supervisor_exit"], 0, report)
        self.assertEqual(report["journal_at_end"]["status"], "verified")
        found = report["takeover"]["found"]
        self.assertEqual(found["settled"], {"g1-d1": "not_applied"})
        self.assertEqual(found["record"]["status"], "read")
        result = json.loads((workdir / "score.json").read_text())
        self.assertEqual(result["case"], "supervisor-loss")
        count = operator_e0.CASES["supervisor-loss"]["windows"]
        windows = operator_timing(self, workdir, result, count)
        self.assert_repair(workdir, result, windows)
        self.assertEqual(result["terms"]["supervisor_handover"]["outcome"], e0_score.PASS,
                         result["terms"]["supervisor_handover"])
        self.assertEqual(result["verdicts"]["handover"], e0_score.PASS)
        # Nobody watched the machine between the two supervisors, and the
        # scorer says so: this run cannot pass the mission's monitoring test.
        self.assertEqual(result["terms"]["monitoring_preserved"]["outcome"], e0_score.FAIL)


if __name__ == "__main__":
    unittest.main()
