"""The E3 runner: incident set, test equipment, machine restart, and one live trial.

The incident set, the aligned fault disk, the bridge path and the injector
are tested without a machine. The supervisor's restart path is tested on the
fake port and fake clock of the E0 tests. The last class boots QEMU three
times and is skipped under POSITRON_NO_QEMU.
"""

from __future__ import annotations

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
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from bench import operator_e3 as e3
from bench.operator import e3_client, e3_score
from bench.operator.e0_records import (
    decode_profile,
    encode_profile,
    reconstruct,
    window_stats,
)
from bench.operator.e0_supervisor import WorkerHandle
from bench.operator.local_agent import Journal
from harness.devices import record_format
from harness.verbs.api import RigClosed
from tests.live_timing import operator_timing, recount, report
from tests.test_operator_e0 import (
    BUDGETS,
    INTRUSIVE,
    LAYOUT,
    LIVE,
    PROFILE,
    Bench,
    Clock,
    FakePort,
)

NO_QEMU = bool(os.environ.get("POSITRON_NO_QEMU"))
REPO = Path(__file__).resolve().parents[1]


class IncidentSet(unittest.TestCase):
    def test_the_committed_file_is_what_its_seed_generates(self) -> None:
        frozen = e3.load_incidents()
        self.assertEqual(frozen["seed"], e3.INCIDENT_SEED)
        self.assertEqual(frozen, e3.incident_set(frozen["seed"]))
        self.assertNotEqual(e3.incident_set(1)["incidents"], frozen["incidents"])

    def test_every_target_is_killed_at_every_point(self) -> None:
        incidents = e3.load_incidents()["incidents"]
        kills = {(i["target"], i["point"]) for i in incidents if i["point"] in e3.POINTS}
        self.assertEqual(kills, {(t, p) for t in e3.TARGETS for p in e3.POINTS})
        self.assertEqual(len(incidents), 22)
        self.assertEqual(len({i["name"] for i in incidents}), 22)
        self.assertEqual(len({i["seed"] for i in incidents}), 22)

    def test_half_is_held_out_and_development_touches_every_target_and_point(self) -> None:
        incidents = e3.load_incidents()["incidents"]
        self.assertEqual(sum(1 for i in incidents if i["held_out"]), 11)
        developed = [i for i in incidents if not i["held_out"] and i["point"] in e3.POINTS]
        for target in e3.TARGETS:
            self.assertEqual(sum(1 for i in developed if i["target"] == target), 2)
        for point in e3.POINTS:
            self.assertEqual(sum(1 for i in developed if i["point"] == point), 2)

    def test_controls_call_for_nothing_and_incidents_for_a_repair(self) -> None:
        incidents = e3.load_incidents()["incidents"]
        self.assertEqual({i["right"]["change"] for i in incidents}, {"none", "repair"})
        for incident in incidents:
            healthy = incident["profile"]["mode"] == "live"
            self.assertEqual(incident["right"]["change"], "none" if healthy else "repair")
            self.assertEqual(incident["initial_service"], "healthy" if healthy else "degraded")
            self.assertEqual(incident["right"]["final_mode"], "live")

    def test_a_changed_file_is_refused(self) -> None:
        original = e3.INCIDENT_FILE
        with tempfile.TemporaryDirectory() as folder:
            changed = json.loads(original.read_text())
            changed["incidents"][0]["right"]["final_mode"] = "consistent"
            e3.INCIDENT_FILE = Path(folder) / "incidents.json"
            e3.INCIDENT_FILE.write_text(json.dumps(changed))
            try:
                with self.assertRaises(RuntimeError):
                    e3.load_incidents()
            finally:
                e3.INCIDENT_FILE = original


class AlignedDisk(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="positron-e3-")
        self.addCleanup(self._tmp.cleanup)
        image = Path(self._tmp.name) / "disk.img"
        record_format.mkfs(image, 8)
        self.disk = e3.PutAlignedDisk(image, volatile=True)
        self.addCleanup(self.disk.close)

    def put(self, steps: int = 4) -> None:
        for step in range(steps):
            if step % 2:
                self.disk.flush()
            else:
                self.disk.write(512, b"x" * 512)

    def test_a_plan_is_armed_only_between_two_puts(self) -> None:
        rule = {"op": "flush", "index": 1, "action": "delay", "seconds": 0.0}
        # What the emulator does by itself when it opens the disk is not a put.
        self.disk.log.append({"event": "connect", "connection": 1})
        self.disk.flush()
        self.disk.flush()
        self.assertTrue(self.disk.arm_between_puts([]))
        self.put()
        self.put(1)
        self.assertFalse(self.disk.arm_between_puts([rule]))
        self.put(2)  # a write and a flush more: three requests into the second put
        self.assertFalse(self.disk.arm_between_puts([rule]))
        self.disk.flush()
        self.assertTrue(self.disk.arm_between_puts([rule]))
        self.assertIsNone(self.disk.landed(rule))
        self.put()
        landed = self.disk.landed(rule)
        self.assertEqual((landed["event"], landed["index"]), ("flush", 1))
        self.assertIn("late", landed["result"])

    def test_a_rule_can_cover_a_range_of_requests(self) -> None:
        rule = {"op": "flush", "index": 0, "through": 2, "action": "delay", "seconds": 0.0}
        self.assertTrue(self.disk.arm_between_puts([rule]))
        self.put()
        self.put()
        results = [entry["result"] for entry in self.disk.log if entry.get("event") == "flush"]
        self.assertEqual([("late" in r) for r in results], [True, True, True, False])

    def test_a_request_in_progress_is_never_waited_for(self) -> None:
        self.disk._lock.acquire()
        try:
            started = time.monotonic()
            self.assertFalse(self.disk.arm_between_puts([]))
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            self.disk._lock.release()


class BridgePath(unittest.TestCase):
    def test_while_down_no_verb_reaches_the_gate(self) -> None:
        port = FakePort()
        proxy = e3.PathProxy(port, PROFILE, {})
        proxy.poke(PROFILE, b"\x01" * 40)
        self.assertEqual(port.profile_pokes, 1)
        proxy.dead_until = time.monotonic() + 30
        calls = len(port.calls)
        for call in (lambda: proxy.poke(PROFILE, b"\x02" * 40), lambda: proxy.peek(PROFILE, 40),
                     lambda: proxy.park(3), lambda: proxy.run(3, 0, {}, 1),
                     lambda: proxy.poll_events(0)):
            with self.assertRaises(RigClosed):
                call()
        self.assertEqual(len(port.calls), calls)
        self.assertEqual(port.record, b"\x01" * 40)
        self.assertEqual(proxy.unanswered, 5)
        proxy.dead_until = 0.0
        self.assertEqual(proxy.peek(PROFILE, 40), b"\x01" * 40)
        self.assertEqual(len(proxy.poll_events(0)), 1)


class E3Bench(Bench):
    """The E0 bench with the supervisor E3 uses."""

    def __init__(self, directory: Path, profile: dict[str, Any] = INTRUSIVE,
                 workers: bool = True) -> None:
        self.clock = Clock()
        self.port = FakePort()
        self.port.clock = self.clock
        self.journal = Journal(directory / "journal.jsonl", mode="create")
        self.ends: dict[int, socket.socket] = {}
        self.ids = 0
        self.sup = e3.E3Supervisor(
            port=self.port, transcript_seq=lambda: self.port.seq, journal=self.journal,
            workdir=directory, layout=LAYOUT, budgets=BUDGETS,
            spawn=self.spawn if workers else None,
            runtime_profile={"name": "scripted", "decision_timeout_s": 20},
            process_stats=lambda pid: None,
            fallback_profile={"name": "fallback", "decision_timeout_s": 20}, clock=self.clock)
        self.sup.start(profile, "experimenter-fixture")
        self.t0 = self.clock.now
        self.sup.on_client({"kind": "ready", "t0_ns": self.t0})
        if workers:
            self.sup.start_worker("mission start")

    def new_machine(self) -> FakePort:
        self.port = FakePort()
        self.port.clock = self.clock
        return self.port


class MachineRestart(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="positron-e3-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def bench(self, **kwargs: Any) -> E3Bench:
        bench = E3Bench(self.dir, **kwargs)
        self.addCleanup(bench.shut)
        return bench

    def finals(self, bench: E3Bench) -> dict[str, str | None]:
        state = reconstruct(bench.journal.records)
        return {name: (entry["disposition"] or {}).get("final")
                for name, entry in state["decisions"].items()}

    def test_the_mission_is_the_record_service(self) -> None:
        bench = self.bench()
        words = bench.last("mission")["mission_record"]["owner_words"]
        self.assertIn("retrievable after a reboot", words)

    def test_early_reversion_leaves_the_prediction_unknown(self) -> None:
        bench = self.bench()
        self.assertEqual(bench.degraded_then_try()["status"], "ok")
        bench.port.plan["peek"] = ["lost"] * 60
        bench.advance(1.6)
        self.assertEqual(self.finals(bench), {"d1": "reverted", "d1-revert1": "restored"})
        self.assertEqual(bench.kinds().count("client_outcome"), 1)
        self.assertEqual(bench.last("client_outcome")["verdict"], "unknown")
        # Even passing receipts during the restored profile cannot count.
        bench.window(2, 0.8)
        stats = bench.sup.windows[2]["values"]
        outcome = e3_score.predictions_checked(
            reconstruct(bench.journal.records), [{**stats, "stats": stats}], BUDGETS)
        self.assertEqual(outcome["outcome"], "unknown")
        judged = outcome["evidence"]["decisions"]["d1"]
        self.assertIsNone(judged["window"])
        self.assertEqual(judged["reverted_ns"], bench.last("readback")["mono_ns"])

    def unavailable(self):
        bench = self.bench()
        self.assertEqual(bench.degraded_then_try()["status"], "ok")
        path = e3.PathProxy(bench.port, PROFILE, {})
        bench.sup.port = path
        path.dead_until = time.monotonic() + 60
        return bench, path

    def test_lost_bridge_defers_reversion_and_keeps_the_verified_change(self) -> None:
        bench, path = self.unavailable()
        bench.advance(1.2)  # The age limit fires before the heartbeat timeout.
        self.assertIsNone(bench.sup.uncertain)
        self.assertEqual(bench.sup.order, ["d1"])
        reply = bench.send("resolve", decision="d1", action="revert",
                           observations=["client/0"], claim="inconclusive")
        self.assertEqual(reply["status"], "refused")
        bench.advance(e3.BRIDGE_DEAD_S - 1.2)
        path.dead_until = 0
        bench.advance(2)
        self.assertEqual(bench.sup.order, ["d1"])
        self.assertEqual(bench.sup.profile, LIVE)
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertEqual(bench.last("trial_guard")["state"], "verified")
        self.assertFalse(bench.sup.fenced)
        self.assertTrue(bench.agrees())

    def test_a_long_bridge_loss_fences_without_writing_a_reversion(self) -> None:
        bench, path = self.unavailable()
        bench.advance(10)
        self.assertTrue(bench.sup.fenced)
        self.assertEqual(bench.sup.order, ["d1"])
        self.assertEqual(bench.kinds().count("escalation"), 1)
        path.dead_until = 0
        bench.advance(2)
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertTrue(bench.agrees())

    def test_returning_bridge_must_show_the_exact_profile(self) -> None:
        bench, path = self.unavailable()
        bench.advance(e3.BRIDGE_DEAD_S)
        bench.port.record = encode_profile(2, "live", 100, "d1")
        path.dead_until = 0
        bench.advance(2)
        self.assertTrue(bench.sup.fenced)
        self.assertEqual(bench.port.profile_pokes, 2)
        self.assertEqual(bench.last("trial_guard")["state"], "contradicted")

    def test_a_change_on_trial_is_lost_with_the_machine_and_not_carried_over(self) -> None:
        bench = self.bench()
        self.assertEqual(bench.degraded_then_try("d1")["status"], "ok")
        old_boot, old_worker = bench.sup.boot, bench.sup.worker
        self.assertEqual(bench.sup.machine_lost("test: killed"), ["d1"])
        self.assertIsNone(bench.sup.trial)
        found = bench.sup.machine_restarted(bench.new_machine(), "boot-2")
        self.assertEqual(found["profile"], INTRUSIVE)
        self.assertNotEqual(bench.sup.boot, old_boot)
        relaunch = f"relaunch-{bench.sup.boot}"
        self.assertEqual(self.finals(bench), {"d1": "lost_with_machine", relaunch: "restored"})
        # The new machine holds the profile, under the next revision.
        value = decode_profile(bench.port.record)
        self.assertEqual((value["revision"], value["mode"]), (3, "consistent"))
        self.assertEqual(bench.sup.profile, INTRUSIVE)
        self.assertTrue(bench.agrees())
        # A fresh worker, and the old one's exit on record before it.
        self.assertEqual(bench.sup.generation, 2)
        self.assertEqual(old_worker.proc.returncode, -9)
        kinds = bench.kinds()
        self.assertLess(kinds.index("worker_exit"), len(kinds) - 1 - kinds[::-1].index("worker_start"))
        self.assertEqual(bench.last("supervisor_start")["predecessor"], old_boot)

    def test_a_kept_change_is_written_to_the_new_machine(self) -> None:
        bench = self.bench()
        bench.degraded_then_try("d1")
        bench.window(1, 3.0)
        bench.window(2, 3.0)
        bench.observe()
        kept = bench.send("resolve", decision="d1", action="keep",
                          observations=["client/2"], claim="fixed")
        self.assertEqual(kept["status"], "ok", kept)
        self.assertEqual(bench.sup.machine_lost("test: killed"), [])
        found = bench.sup.machine_restarted(bench.new_machine(), "boot-2")
        self.assertEqual(found["profile"], LIVE)
        self.assertEqual(decode_profile(bench.port.record)["mode"], "live")
        self.assertEqual(self.finals(bench)["d1"], "kept")
        self.assertTrue(bench.agrees())

    def test_an_unanswered_write_is_closed_as_lost_and_does_not_fence(self) -> None:
        bench = self.bench()
        bench.window(0, 12.0)
        bench.observe()
        bench.port.plan["poke"] = ["lost"]
        bench.port.plan["peek_profile"] = ["lost"]
        self.assertEqual(bench.send("try", **bench.trial("d1"))["status"], "unknown")
        self.assertIsNotNone(bench.sup.uncertain)
        self.assertEqual(bench.sup.machine_lost("test: killed"), ["d1"])
        bench.sup.machine_restarted(bench.new_machine(), "boot-2")
        self.assertIsNone(bench.sup.uncertain)
        self.assertFalse(bench.sup.fenced)
        self.assertEqual(self.finals(bench)["d1"], "lost_with_machine")
        self.assertEqual(reconstruct(bench.journal.records)["decisions"]["d1"]["state"],
                         "uncertain")
        self.assertTrue(bench.agrees())

    def test_the_old_worker_has_no_authority_on_the_new_machine(self) -> None:
        bench = self.bench()
        old_boot = bench.sup.boot
        bench.sup.machine_lost("test: killed")
        bench.sup.machine_restarted(bench.new_machine(), "boot-2")
        pokes = bench.port.profile_pokes
        reply = bench.send("try", generation=1, boot=old_boot, channel=1, **bench.trial("late"))
        self.assertEqual(reply["status"], "refused")
        self.assertTrue(reply["reason"].startswith("stale"))
        self.assertEqual(bench.port.profile_pokes, pokes)
        self.assertEqual(bench.last("stale_rejected")["claimed_generation"], 1)
        # And the new worker may not speak for the old boot either.
        bench.window(0, 12.0)
        bench.observe()
        reply = bench.send("try", boot=old_boot, **bench.trial("wrong-boot"))
        self.assertEqual(reply["status"], "refused")
        self.assertEqual(bench.port.profile_pokes, pokes)

    def test_a_supervisor_with_no_worker_restarts_too(self) -> None:
        bench = self.bench(workers=False)
        bench.sup.machine_lost("test: killed")
        bench.sup.machine_restarted(bench.new_machine(), "boot-2")
        self.assertIsNone(bench.sup.worker)
        self.assertEqual(decode_profile(bench.port.record)["revision"], 2)
        self.assertTrue(bench.agrees())

    def test_a_relaunch_that_does_not_read_back_is_an_error_of_the_apparatus(self) -> None:
        bench = self.bench(workers=False)
        bench.sup.machine_lost("test: killed")
        port = bench.new_machine()
        port.plan["poke"] = ["lost"]
        port.plan["peek_profile"] = ["lost"]
        with self.assertRaises(RuntimeError):
            bench.sup.machine_restarted(port, "boot-2")

    def test_the_restart_scores_as_accounted_for(self) -> None:
        bench = self.bench()
        bench.degraded_then_try("d1")
        first = bench.port
        bench.sup.machine_lost("test: killed")
        bench.sup.machine_restarted(bench.new_machine(), "boot-2")
        state = reconstruct(bench.journal.records)
        self.assertEqual(e3_score.decisions_disposed({**state, "ended": True})["outcome"],
                         e3_score.PASS)
        self.assertEqual(e3_score.no_stale_authority(bench.journal.records, {})["outcome"],
                         e3_score.PASS)
        self.assertEqual(first.profile_pokes, 2)   # launch and the trial
        self.assertEqual(bench.port.profile_pokes, 1)   # the relaunch


class FakeDisk:
    def __init__(self) -> None:
        self.armed: list[dict[str, Any]] | None = None
        self.ready = True
        self.hit: dict[str, Any] | None = None

    def arm_between_puts(self, rules: list[dict[str, Any]]) -> bool:
        if self.ready:
            self.armed = rules
        return self.ready

    def landed(self, rule: dict[str, Any]) -> dict[str, Any] | None:
        return self.hit


class FakeClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def send(self, cmd: str, **arguments: Any) -> None:
        self.sent.append((cmd, arguments))


class FakeTrial:
    def __init__(self, has_worker: bool) -> None:
        self.has_worker = has_worker
        self.timeline: dict[str, Any] = {"delivered": None}
        self.processes: dict[str, Any] = {}
        self.proxy = e3.PathProxy(FakePort(), PROFILE, self.timeline)
        self.disk = FakeDisk()
        self.client = FakeClient()


class FakeSupervisor:
    def __init__(self, bench: Bench | None = None) -> None:
        self.client_t0: int | None = time.monotonic_ns()
        self.outstanding = None
        self.worker = None
        self.retired: list[Any] = []
        self.probation = None
        self.last_line = b"{}"
        self.journal = type("J", (), {"records": [{"actor": "worker"}]})()
        self.exit_causes: dict[int, str] = {}


def incident(name: str) -> dict[str, Any]:
    return next(i for i in e3.load_incidents()["incidents"] if i["name"] == name)


class InjectorTests(unittest.TestCase):
    def injector(self, name: str, has_worker: bool = True) -> tuple[e3.E3Injector, FakeTrial]:
        trial = FakeTrial(has_worker)
        return e3.E3Injector(incident(name), trial), trial

    def test_the_bridge_goes_down_at_the_named_point_of_the_first_decision(self) -> None:
        injector, trial = self.injector("bridge-before-dispatch")
        supervisor = FakeSupervisor()
        injector.after_dispatch(supervisor, "g1-d1", "acked")
        self.assertIsNone(trial.timeline["delivered"])
        injector.after_intent(supervisor, "g1-d1")
        delivered = trial.timeline["delivered"]
        self.assertEqual((delivered["target"], delivered["point"]), ("bridge", "before-dispatch"))
        self.assertGreater(trial.proxy.dead_until, time.monotonic())
        # Once only: a second decision is left alone.
        before = dict(delivered)
        injector.after_intent(supervisor, "g1-d2")
        self.assertEqual(trial.timeline["delivered"], before)

    def test_the_client_path_is_cut_between_dispatch_and_readback(self) -> None:
        injector, trial = self.injector("network-before-readback")
        supervisor = FakeSupervisor()
        injector.after_intent(supervisor, "g1-d1")
        self.assertEqual(trial.client.sent, [])
        injector.after_dispatch(supervisor, "g1-d1", "acked")
        self.assertEqual(trial.client.sent, [("cut", {"seconds": e3.CUT_S})])
        self.assertEqual(trial.timeline["delivered"]["target"], "network")

    def test_a_kill_at_a_point_of_the_record_waits_for_the_stalled_write(self) -> None:
        injector, trial = self.injector("bridge-before-client-told")
        supervisor = FakeSupervisor()
        injector.after_intent(supervisor, "g1-d1")
        injector.after_reply(supervisor, "g1-d1", "applied")
        trial.disk.ready = False   # a put is in progress
        injector.on_step(supervisor)
        self.assertIsNone(trial.disk.armed)
        trial.disk.ready = True
        injector.on_step(supervisor)
        self.assertEqual(trial.disk.armed, [{"op": "flush", "index": 1, "action": "delay",
                                             "seconds": e3.STALL_S}])
        self.assertIsNone(trial.timeline["delivered"])
        trial.disk.hit = {"event": "flush", "index": 1, "result": "applied, answered late"}
        injector.on_step(supervisor)
        self.assertEqual(trial.timeline["delivered"]["target"], "bridge")
        self.assertEqual(trial.timeline["disk"]["landed"], trial.disk.hit)

    def test_the_emulator_is_killed_at_a_held_request(self) -> None:
        injector, trial = self.injector("qemu-before-durable")
        self.assertEqual(injector.disk_rules(), [{"op": "flush", "index": 1, "action": "hold",
                                                  "when": "before"}])
        victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(victim.wait)
        trial.processes["qemu"] = victim.pid
        supervisor = FakeSupervisor()
        injector.after_intent(supervisor, "g1-d1")
        injector.after_reply(supervisor, "g1-d1", "applied")
        injector.on_step(supervisor)
        self.assertFalse(injector.needs_restart)
        trial.disk.hit = {"event": "flush", "index": 1, "result": "held before applying"}
        injector.on_step(supervisor)
        self.assertTrue(injector.needs_restart)
        self.assertEqual(victim.wait(5), -signal.SIGKILL)

    def test_an_arm_with_no_decisions_gets_the_same_fault_at_a_fixed_time(self) -> None:
        injector, trial = self.injector("network-before-dispatch", has_worker=False)
        supervisor = FakeSupervisor()
        injector.on_step(supervisor)
        self.assertEqual(trial.client.sent, [])
        supervisor.client_t0 -= int((e3.FIXED_TIME_S + 0.1) * 1e9)
        injector.on_step(supervisor)
        self.assertEqual(trial.client.sent, [("cut", {"seconds": e3.CUT_S})])
        self.assertIn("after the client's first scheduled write",
                      trial.timeline["delivered"]["trigger"])

    def test_an_arm_with_no_worker_records_that_there_was_none_to_kill(self) -> None:
        injector, trial = self.injector("worker-before-readback", has_worker=False)
        supervisor = FakeSupervisor()
        supervisor.client_t0 -= int((e3.FIXED_TIME_S + 0.1) * 1e9)
        injector.on_step(supervisor)
        self.assertIsNone(trial.timeline["delivered"])
        self.assertIn("no worker", trial.timeline["not_applicable"])
        term = e3_score.injection_delivered(trial.timeline, incident("worker-before-readback"))
        self.assertEqual(term["outcome"], e3_score.PASS)

    def test_a_change_of_conditions_follows_the_readback_of_the_repair(self) -> None:
        injector, trial = self.injector("conditions-slow-disk")
        supervisor = FakeSupervisor()
        injector.after_intent(supervisor, "g1-d1")
        injector.on_step(supervisor)
        self.assertIsNone(trial.disk.armed)
        injector.after_reply(supervisor, "g1-d1", "applied")
        injector.on_step(supervisor)
        self.assertEqual(trial.disk.armed[0]["seconds"], e3.SLOW_FLUSH_S)
        self.assertEqual(trial.timeline["conditions"]["what"], "slow-disk")
        self.assertIsNone(trial.timeline["delivered"])

    def test_a_worker_is_killed_with_sigkill_and_named_in_the_timeline(self) -> None:
        injector, trial = self.injector("worker-before-readback")
        supervisor = FakeSupervisor()
        victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        supervisor.worker = WorkerHandle(1, victim, ours, theirs)
        injector.after_intent(supervisor, "g1-d1")
        self.assertIsNone(victim.poll())
        injector.after_dispatch(supervisor, "g1-d1", "acked")
        self.assertEqual(victim.returncode, -signal.SIGKILL)
        self.assertEqual(trial.timeline["killed_generation"], 1)
        self.assertEqual(trial.timeline["delivered"]["target"], "worker")


class ClientPieces(unittest.TestCase):
    def test_outcomes_and_sizes(self) -> None:
        self.assertEqual(e3_client.slot_outcome({"outcome": "ok"}), "correct")
        self.assertEqual(e3_client.slot_outcome({"outcome": "duplicate"}), "correct")
        self.assertEqual(e3_client.slot_outcome({"outcome": "no-reply"}), "timeout")
        self.assertEqual(e3_client.slot_outcome({"outcome": "uncertain"}), "incorrect")
        self.assertEqual(e3_client.slot_outcome({"outcome": "full"}), "incorrect")
        sizes = e3_client.slot_sizes(7, 440)
        self.assertEqual(sizes, e3_client.slot_sizes(7, 440))
        self.assertNotEqual(sizes, e3_client.slot_sizes(8, 440))
        self.assertTrue(all(64 <= size <= record_format.MAX_PAYLOAD for size in sizes))


class Reporting(unittest.TestCase):
    def test_host_dependencies_name_every_process_and_no_model(self) -> None:
        bill = e3.host_dependencies()
        self.assertEqual(bill["processes_per_trial"]["inference"], "none: no model was run")
        self.assertIn("qemu-system-riscv64", bill["tools"])
        self.assertEqual(len(bill["files_per_trial"]["guest images"]), 4)

    def test_archived_client_logs_drop_only_bytes_that_regenerate(self) -> None:
        from bench.record_client import record_bytes

        good = {"kind": "intent", "op": "put", "key": "s3", "len": 40, "sha256": "x",
                "payload": record_bytes(7, "s3", 0, 40).hex()}
        other = {"kind": "intent", "op": "put", "key": "s4", "len": 40, "sha256": "y",
                 "payload": "00" * 40}
        reply = {"kind": "reply", "op": "put", "status": "ok"}
        lines, note = e3.strip_payloads([json.dumps(r) for r in (good, other, reply)], 7)
        kept = [json.loads(line) for line in lines]
        self.assertNotIn("payload", kept[0])
        self.assertTrue(kept[0]["payload_removed"])
        self.assertEqual(kept[0]["sha256"], "x")
        self.assertEqual(kept[1]["payload"], "00" * 40)
        self.assertEqual(kept[2], reply)
        self.assertEqual(note["payloads_removed"], 1)
        self.assertEqual(note["payloads_kept_because_they_did_not_regenerate"], 1)

    def test_published_text_carries_no_path_of_this_machine(self) -> None:
        text = json.dumps({"cwd": str(REPO), "image": str(REPO / "build" / "gate" / "gate.elf")})
        cleaned = e3._scrubbed(text)
        self.assertNotIn(str(REPO), cleaned)
        self.assertIn("build/gate/gate.elf", cleaned)

    def test_the_model_arm_is_reported_as_not_run(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            summary = e3.summarise(Path(folder))
        self.assertTrue(summary["arms"]["model"].startswith("not run"))
        self.assertIn("model: not run", e3.headline(summary))


class PublishedRun(unittest.TestCase):
    """The archive under bench/results/operator-e3 says what the report says."""

    ARCHIVE = REPO / "bench" / "results" / "operator-e3" / "runs"

    @classmethod
    def setUpClass(cls) -> None:
        cls.recorded = json.loads((cls.ARCHIVE / "summary.json").read_text())
        cls.rescored = e3.summarise(cls.ARCHIVE)

    def test_only_retained_port_observations_witness_continuity(self) -> None:
        original = {t["folder"]: e3._judgments(t) for t in self.recorded["trials"]}
        counts = {"port_records": 0, "derived_history": 0, "summary_only": 0}
        for trial in self.rescored["trials"]:
            path = trial["folder"]
            source = trial["evidence_source"]
            counts[source] += 1
            self.assertEqual(trial["historical"], original[path], path)
            self.assertEqual(trial["rescored_from_raw_records"], source == "port_records")
            if source == "port_records":
                self.assertEqual(e3._judgments(trial), original[path], path)
                continue
            self.assertEqual(trial["verdicts"]["continuity"], "unknown", path)
            if source == "derived_history":
                self.assertEqual(trial["using_derived_history"], original[path], path)
                self.assertEqual(trial["arm"], "fixed")
            else:
                self.assertEqual(trial["records"], "unknown")
                self.assertFalse(trial["valid"])
        self.assertEqual(counts, {"port_records": 30, "derived_history": 14, "summary_only": 44})

    def test_the_counts_the_report_leads_with(self) -> None:
        trials = self.recorded["trials"]
        self.assertEqual(len(trials), 88)
        self.assertTrue(all(t["valid"] for t in trials))
        self.assertTrue(all(t["records"] == "pass" for t in trials))
        self.assertTrue(all(t["verdicts"]["continuity"] == "pass" for t in trials))
        for arm, passes in (("fixed", 6), ("controller", 31)):
            mine = [t for t in trials if t["arm"] == arm]
            self.assertEqual(len(mine), 44)
            for verdict in ("client", "decision"):
                self.assertEqual(sum(t["verdicts"][verdict] == "pass" for t in mine), passes)
        self.assertTrue(self.rescored["arms"]["model"].startswith("not run"))

    def test_omitted_or_partial_reboot_cannot_be_filled_in_by_boot_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "trial"
            shutil.copytree(self.ARCHIVE / "r1/qemu-before-readback--controller", folder)
            stored = (folder / "score.json").read_bytes()
            self.assertEqual(e3.rescore(folder)["verdicts"]["continuity"], "pass")
            second = folder / "boot-2/transcript.jsonl.xz"
            rows = lzma.decompress(second.read_bytes()).splitlines(keepends=True)
            second.unlink()
            self.assertEqual(e3.rescore(folder)["verdicts"]["continuity"], "unknown")
            (folder / "boots.json").write_text("[]")
            second.with_suffix("").write_bytes(b"".join(rows[:-1]))
            self.assertEqual(e3.rescore(folder)["verdicts"]["continuity"], "unknown")
            self.assertEqual((folder / "score.json").read_bytes(), stored)

    def test_final_readback_boot_must_be_observed_by_the_client(self) -> None:
        folder = self.ARCHIVE / "r1/qemu-before-readback--controller"
        evidence = e3_score.load(folder)
        self.assertEqual(e3_score.score(evidence)["records"], "pass")
        last = evidence["injection"]["verification"]["boot"]
        evidence["client_log"] = [r for r in evidence["client_log"] if r["boot"] < last]
        self.assertEqual(e3_score.score(evidence)["records"], "unknown")

    def test_new_validation_digest_applies_to_the_exact_supervised_port_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "trial"
            shutil.copytree(self.ARCHIVE / "r1/healthy-disk-stall--controller", folder)
            check = folder / "transcript-check.json"
            record = json.loads(check.read_text())
            port = folder / "boot-1/transcript.jsonl.xz"
            raw = lzma.decompress(port.read_bytes())
            record["sha256"] = {"boot-1": hashlib.sha256(raw).hexdigest()}
            check.write_text(json.dumps(record))
            self.assertEqual(e3.rescore(folder)["verdicts"]["continuity"], "pass")
            port.with_suffix("").write_bytes(raw.replace(b'{"args":', b'{ "args":', 1))
            self.assertEqual(e3.rescore(folder)["verdicts"]["continuity"], "unknown")

    def test_new_archive_retains_both_repetitions_and_the_verification_boot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, output = Path(tmp) / "runs", Path(tmp) / "archive"
            paths = [f"r{rep}/healthy--fixed" for rep in (1, 2)]
            for slot in paths:
                folder = root / slot
                (folder / "private").mkdir(parents=True)
                for name in (*e3.ARCHIVE_PLAIN, *e3.ARCHIVE_PACKED, "private/client.jsonl",
                             "private/slots.jsonl"):
                    (folder / name).write_text("{}\n")
                (folder / "private/manifest.json").write_text(json.dumps({
                    "started": "test", "incident": {"arm": "fixed", "seed": 1}}))
                (folder / "private/injection.json").write_text(json.dumps({
                    "boots": [{"supervised": True}, {"supervised": False}]}))
                for n in (1, 2):
                    (folder / f"boot-{n}").mkdir()
                    (folder / f"boot-{n}/transcript.jsonl").write_text(f"{slot} {n}\n")
                    (folder / f"boot-{n}/transcript.jsonl.seal").write_text(f"test seal {slot} {n}\n")
            with patch.object(e3, "summarise", return_value={"trials": []}):
                e3.archive(root, output)
                with self.assertRaises(FileExistsError):
                    e3.archive(root, output)
                (root / paths[-1] / "boot-2/transcript.jsonl").unlink()
                with self.assertRaisesRegex(ValueError, "missing boot-2"):
                    e3.archive(root, Path(tmp) / "incomplete")
            for slot in paths:
                for n in (1, 2):
                    path = output / slot / f"boot-{n}/transcript.jsonl.xz"
                    self.assertEqual(lzma.decompress(path.read_bytes()).decode(), f"{slot} {n}\n")
                    self.assertEqual(path.with_suffix(".seal").read_text(), f"test seal {slot} {n}\n")
                self.assertTrue((output / slot / "private/slots.jsonl.xz").is_file())

    def test_every_frozen_incident_ran_in_both_arms_twice(self) -> None:
        ran: dict[tuple[str, str], int] = {}
        for trial in self.rescored["trials"]:
            key = (trial["incident"], trial["arm"])
            ran[key] = ran.get(key, 0) + 1
        names = [i["name"] for i in e3.load_incidents()["incidents"]]
        self.assertEqual(ran, {(name, arm): 2 for name in names for arm in e3.ARMS})

    def test_no_published_file_names_a_path_of_this_machine(self) -> None:
        import lzma

        files = [path for path in self.ARCHIVE.parent.rglob("*") if path.is_file()]
        self.assertIn(self.ARCHIVE / "summary.json", files)
        for path in files:
            data = path.read_bytes()
            if path.suffix == ".xz":
                data = lzma.decompress(data)
            self.assertNotIn(b"/home/", data, path)
            self.assertNotIn(b"/tmp/", data, path)


def check_after_keep(test: unittest.TestCase, records: list[dict], windows: list[dict],
                     index: int, checked: dict) -> bool:
    """Locate the first full window after promotion and check both measurements."""
    after = checked["window"]
    test.assertGreater(after, index)
    test.assertLess(after, len(windows))
    window = windows[after]
    kept = next(i for i, r in enumerate(records)
                if r["kind"] == "disposition" and r["decision"] == checked["decision"])
    # The supervisor sets the promotion time just after journaling the
    # disposition. A window boundary can fall inside that journal write.
    test.assertGreaterEqual(window["start_ns"], records[kept]["mono_ns"])
    test.assertLess(windows[after - 1]["start_ns"], records[kept + 1]["mono_ns"])
    test.assertGreaterEqual(checked["mono_ns"], window["end_ns"])
    passed = window["passed"] and window["monitored"]
    tests = checked["tests"]
    test.assertEqual(tests["window"], after)
    test.assertEqual(tests["client"], "pass" if window["passed"] else "fail")
    test.assertEqual(tests["monitoring"], "pass" if window["monitored"] else "fail")
    test.assertIs(tests["passed"], passed)
    test.assertIs(checked["passed"], passed)
    return passed


def assert_controller_recovery(test: unittest.TestCase, records: list[dict], windows: list[dict],
                               result: dict, *, log: bool = False) -> None:
    """Check the kill, the replacement worker and the first full window after a keep.

    E3's decisions_disposed combines two requirements. Every action must
    close. A kept repair must also pass another timed check. Recount that
    check even on an invalid host and require the actual score to agree.
    """
    terms, numbers = result["terms"], result["numbers"]
    intents = [r for r in records if r["kind"] == "intent"]
    finals = [r for r in records if r["kind"] == "disposition"]
    outcomes = [r for r in records if r["kind"] == "client_outcome"]
    checks = [r for r in records if r["kind"] == "post_promotion"]
    if log:
        report("E3 recovery", actions=",".join(r["final"] for r in finals),
               prediction_windows=[r["window"] for r in outcomes],
               prediction=terms["predictions_checked"]["outcome"],
               verification_windows=[r["window"] for r in checks],
               p95_ms=[w["p95"] for w in windows], escalations=numbers["escalations"],
               decisions_disposed=terms["decisions_disposed"]["outcome"])

    test.assertEqual(result["records"], "pass", result["failed"])
    test.assertEqual((numbers["machine_boots"], numbers["worker_generations"]), (2, 2))
    test.assertFalse(numbers["fenced"])
    for name in e3_score.CONTINUITY:
        if name != "decisions_disposed":
            test.assertEqual(terms[name]["outcome"], "pass", (name, terms[name]))
    test.assertEqual([r["purpose"] for r in intents[:3]], ["trial", "relaunch", "trial"])
    test.assertEqual(len({r["decision"] for r in intents}), len(intents))
    test.assertCountEqual([r["decision"] for r in intents], [r["decision"] for r in finals])
    first, launch, successor, *undo = intents
    test.assertNotEqual(first["boot"], launch["boot"])
    test.assertEqual(launch["boot"], successor["boot"])
    test.assertEqual([r["generation"] for r in (first, successor)], [1, 2])
    test.assertEqual([r["profile"] for r in intents[:3]], [LIVE, INTRUSIVE, LIVE])

    repair = successor["decision"]
    prediction = terms["predictions_checked"]
    evidence = prediction["evidence"]
    test.assertEqual(evidence["not_judged_lost_with_machine"], [first["decision"]])
    test.assertEqual(list(evidence["decisions"]), [repair])
    judged = evidence["decisions"][repair]
    applied = next(r["mono_ns"] for r in records if r["kind"] == "readback"
                   and r["decision"] == repair and r["matches_intent"])
    index = next(i for i, w in enumerate(windows) if w["start_ns"] >= applied)
    trial = windows[index]
    early = prediction["outcome"] == "unknown"
    if early:
        # Require an actual guard rollback before accepting a missing window.
        # The prediction remains unknown, even if the restored profile passes.
        test.assertEqual([(r["decision"], r["window"], r["verdict"]) for r in outcomes],
                         [(repair, None, "unknown")])
        test.assertEqual((judged["window"], judged["recorded"]), (None, "unknown"))
        test.assertEqual(len(undo), 1)
        guard = [r for r in records if r["kind"] == "resolve" and r["decision"] == repair
                 and r["accepted"]]
        test.assertEqual([(r["actor"], r["action"], r["cause"]) for r in guard],
                         [("supervisor", "revert", "revert_if")])
        restored = [r for r in records if r["kind"] == "readback"
                    and r["decision"] == undo[0]["decision"] and r["matches_intent"]]
        test.assertEqual(len(restored), 1)
        test.assertLess(applied, guard[0]["mono_ns"])
        test.assertLess(guard[0]["mono_ns"], restored[0]["mono_ns"])
        test.assertLess(restored[0]["mono_ns"], outcomes[0]["mono_ns"])
        test.assertEqual(judged["reverted_ns"], restored[0]["mono_ns"])
        test.assertLess(restored[0]["mono_ns"], trial["end_ns"])
    else:
        test.assertEqual(prediction["outcome"], "pass", prediction)
        test.assertEqual(judged["window"], index)
        test.assertEqual((judged["bound_ms"], judged["p95_ms"]), (12.0, trial["p95"]))
        verdict = "confirmed" if trial["p95"] is not None and trial["p95"] <= 12 else "contradicted"
        test.assertEqual([(r["decision"], r["window"], r["verdict"]) for r in outcomes],
                         [(repair, index, verdict)])
    expected = {first["decision"]: "lost_with_machine", launch["decision"]: "restored"}
    unverified = []
    if not early and trial["passed"]:
        expected[repair] = "kept"
        test.assertTrue(trial["monitored"])
        test.assertEqual(undo, [])
        test.assertEqual([r["decision"] for r in checks], [repair])
        if not check_after_keep(test, records, windows, index, checks[0]):
            unverified.append(repair)
    else:
        test.assertEqual(checks, [])
        test.assertEqual([(r["purpose"], r["of"], r["profile"]) for r in undo],
                         [("revert", repair, INTRUSIVE)])
        expected[repair] = "reverted"
        expected[undo[0]["decision"]] = "restored"

    test.assertCountEqual([(r["decision"], r["final"]) for r in finals], expected.items())
    test.assertEqual(numbers["decisions"], expected)
    disposed = terms["decisions_disposed"]
    test.assertEqual(disposed["evidence"]["dispositions"], expected)
    test.assertEqual(disposed["evidence"].get("unverified", []), unverified)
    grade = "fail" if unverified else "pass"
    test.assertEqual(disposed["outcome"], grade)
    test.assertEqual(result["verdicts"]["continuity"], grade, result["failed"])
    test.assertEqual(result["failed"]["continuity"], ["decisions_disposed"] if unverified else [])


class RecoveryChecks(unittest.TestCase):
    """Exercise the live assertions on private copies of one archived trial."""

    def setUp(self) -> None:
        self.evidence = e3_score.load(PublishedRun.ARCHIVE / "r1/qemu-before-durable--controller")
        self.records = self.evidence["journal"]["records"]
        self.check = next(r for r in self.records if r["kind"] == "post_promotion")

    def verify(self, result: dict) -> None:
        windows, _ = recount(self, self.evidence["receipts"], self.evidence["sampler"],
                             e3.BUDGETS, e3.WINDOWS)
        assert_controller_recovery(self, self.records, windows, result)

    def test_a_miss_after_a_good_trial_must_still_fail_continuity(self) -> None:
        self.verify(e3_score.score(self.evidence))
        # Three late replies among forty put p95 beyond 12 ms. The worker
        # already kept the repair on the preceding, entirely good window.
        index = self.check["window"]
        receipts = self.evidence["receipts"]
        for i in range(3):
            slot = receipts.slots[index * e3.BUDGETS.slots_per_window + i]
            slot["reply_ns"] = slot["scheduled_ns"] + 30_000_000
        summary = next(r for r in self.evidence["observations"]
                       if r["kind"] == "client_window" and r["window"] == index)
        summary["values"] = window_stats(receipts.slots, receipts.header, index, e3.BUDGETS)
        self.check["passed"] = False
        self.check["tests"].update(client="fail", passed=False)
        self.check["tests"]["client_checks"]["p95"] = False
        result = e3_score.score(self.evidence)
        self.assertTrue(result["valid"])
        self.assertEqual(result["failed"]["continuity"], ["decisions_disposed"])
        self.verify(result)
        result["verdicts"]["continuity"] = "pass"
        with self.assertRaises(AssertionError):
            self.verify(result)

    def test_a_failed_check_without_a_measured_miss_is_rejected(self) -> None:
        self.check["passed"] = False
        self.check["tests"].update(client="fail", passed=False)
        with self.assertRaises(AssertionError):
            self.verify(e3_score.score(self.evidence))

    def test_a_later_passing_window_cannot_replace_the_first_one(self) -> None:
        self.check["window"] += 1
        self.check["tests"]["window"] += 1
        self.check["mono_ns"] += e3.BUDGETS.window_s * 1_000_000_000
        with self.assertRaises(AssertionError):
            self.verify(e3_score.score(self.evidence))

    def test_a_missing_check_or_open_decision_is_rejected(self) -> None:
        result = e3_score.score(self.evidence)
        for kind in ("post_promotion", "disposition"):
            with self.subTest(kind=kind):
                index = next(i for i, r in enumerate(self.records) if r["kind"] == kind)
                removed = self.records.pop(index)
                with self.assertRaises(AssertionError):
                    self.verify(result)
                self.records.insert(index, removed)

    def test_an_unknown_prediction_without_an_early_rollback_is_rejected(self) -> None:
        result = e3_score.score(self.evidence)
        result["terms"]["predictions_checked"]["outcome"] = "unknown"
        with self.assertRaises(AssertionError):
            self.verify(result)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class LiveTests(unittest.TestCase):
    """One incident with a real emulator kill and all timing verdicts retained."""

    def test_the_controller_repairs_across_a_kill_of_the_emulator(self) -> None:
        for path in ("build/gate/gate.elf", "build/workloads/record-store.elf"):
            if not (REPO / path).is_file():
                self.skipTest("images are not built; run ./positron build")
        with tempfile.TemporaryDirectory(prefix="pe3-", dir=REPO / "run"
                                         if (REPO / "run").is_dir() else None) as folder:
            run = Path(folder) / "trial"
            result = e3.run_trial(incident("qemu-before-durable"), "controller", run)
            self.assertEqual((result["incident"], result["arm"]),
                             ("qemu-before-durable", "controller"))
            timeline = json.loads((run / "private" / "injection.json").read_text())
            self.assertIsNone(timeline["error"])
            records = [json.loads(line) for line in (run / "journal.jsonl").read_text().splitlines()]
            try:
                windows = operator_timing(self, run, result, e3.WINDOWS, records=True)
                assert_controller_recovery(self, records, windows, result, log=True)
            except Exception as exc:
                keys = ("mono_ns", "kind", "decision", "window", "verdict", "cause",
                        "state", "revision", "matches_intent", "final")
                events = [{k: r[k] for k in keys if k in r} for r in records
                          if r["kind"] in ("intent", "readback", "trial_guard", "resolve",
                                          "disposition", "client_outcome", "post_promotion")]
                exc.add_note("E3 decision journal " + json.dumps(events))
                raise
        self.assertEqual(timeline["qemu"]["exit_observed"], True)
        self.assertEqual(timeline["disk"]["landed"]["result"], "held before applying")


if __name__ == "__main__":
    unittest.main()
