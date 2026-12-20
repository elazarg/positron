"""Delayed control, missing evidence, and contract-dependent judgements."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import patch

from bench.robustness import delayed_service, record_cases
from harness.contract import Mission, checked, reconstruct
from harness.transcript.replay import replay, validate
from harness.transcript.writer import Transcript, read_transcript
from harness.verbs.api import Event
from harness.worlds.dos.watch import ScreenEvidence, attribute, observed_launch
from harness.worlds.mind import MindPending, MindRefused
from tests.test_mind import Servicer, make_port
from tests.test_transcript import FakeRig

ROOT = Path(__file__).resolve().parents[1]


class OperatorTests(unittest.TestCase):
    def test_late_service_is_a_noop(self):
        self.assertEqual(delayed_service(), dict(caller="MindRefused", serviced_later=0,
                                                 before="00", after="00"))

    def test_in_flight_outcome_can_be_reconciled_after_close(self):
        port, _, repl = make_port()
        release = threading.Event()
        dispatched = threading.Event()
        commands = []

        def dispatch(args):
            commands.append(args)
            dispatched.set()
            release.wait(10)
            return "finished"

        class ExpireDuringDispatch(Future):
            def result(self, timeout=None):
                if timeout is not None:
                    if not dispatched.wait(timeout):
                        raise AssertionError("The service never took the command")
                    raise TimeoutError
                return super().result()

        repl.dispatch = dispatch
        service = Servicer(port)
        try:
            with (
                patch("harness.worlds.mind.Future", ExpireDuringDispatch),
                self.assertRaises(MindPending) as pending,
            ):
                port.submit("change", timeout=5)
            ticket = pending.exception.ticket
            port.drain()
            with self.assertRaises(MindPending):
                port.reconcile(ticket)
        finally:
            release.set()
            service.close()
        self.assertEqual(port.reconcile(ticket), "finished")
        with self.assertRaises(KeyError):
            port.reconcile(ticket)
        self.assertEqual(commands, [["change"]])
        self.assertEqual(port.log[0]["ticket"], ticket)

    def test_deadline_and_cancelled_queue_budget(self):
        port, _, repl = make_port()
        for timeout in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                port.submit("change", timeout)
        for i in range(5):
            with self.assertRaises(MindRefused):
                port.submit("change", 0)
        self.assertEqual(port.service(3), 0)
        self.assertEqual(port.requests.qsize(), 2)
        port.drain()
        self.assertEqual(repl.seen, [])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.file = Path(root.name)/"data"
        self.path = str(self.file)

    def test_original_counterexamples(self):
        cases = dict(record_cases(self.file.parent))
        self.assertTrue(cases["intact"]["replay_ok"])
        for label in ("missing", "unreadable"):
            self.assertGreater(cases[label]["validation_issues"], 0)
            self.assertFalse(cases[label]["replay_ok"])
            self.assertEqual(cases[label]["commands"], 0)
        self.assertFalse(cases["different_trap"]["replay_ok"])
        self.assertEqual(cases["reopen"]["sequences"], [0, 1, 2])

    def test_invalid_later_record_stops_all_changes_in_both_modes(self):
        with Transcript(self.path) as log:
            log.cmd("poke", dict(addr=8, data=b"real"))
        raw = self.file.read_bytes()
        for tail in (b"\xff\n", b"{}\n", b'{"seq":2,"dir":"other","name":"poke"}\n',
                     b'{"seq":2,"dir":"cmd","name":"peek","args":{}}\n'):
            self.file.write_bytes(raw+tail)
            for strict in (True, False):
                machine = FakeRig()
                self.assertFalse(replay(self.path, machine, strict=strict).ok)
                self.assertEqual(machine.calls, [])

    def test_long_torn_tail_and_valid_prefix(self):
        with Transcript(self.path) as log:
            log.note("x"*170000)
        with self.file.open("ab") as out:
            out.write(b'{"note":"' + b"x"*150000)
        self.assertIn("prefix", replay(self.path, FakeRig()).detail)
        with Transcript(self.path):
            pass
        # The reopening writer marks the torn tail with a `gap` record in the
        # lost record's slot, then writes its own header.
        self.assertEqual([(r.seq, r.name) for r in read_transcript(self.path)],
                         [(0, "session"), (1, "note"), (2, "gap"), (3, "session")])
        self.assertTrue(validate(self.path))

    def test_trap_fields_and_clock_variation(self):
        fields = dict(hart=1, cause=5, tval=4, epc=8)
        with Transcript(self.path) as log:
            log.event("trap", dict(fields, snapshot={"time": 8}))
        for name in (None, *fields):
            machine = FakeRig()
            actual = dict(fields, snapshot={"time": 12})
            if name:
                actual[name] += 1
            machine.events = [Event("trap", actual)]
            self.assertEqual(replay(self.path, machine, strict=False).ok, name is None)


def spec(coverage="every", **extra):
    check = dict(scope="live", sources=["client", "summary"], coverage=coverage,
                 metric="ok", op="==", target=True, **extra)
    return dict(goal="Keep the promised output", checks={"output": check})


class ContractTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)/"mission.sqlite"
        self.clock = 100

    def launch(self, contract):
        m = Mission(self.path, contract, clock=lambda: self.clock)
        self.addCleanup(m.close)
        ticket = m.prepare(m.takeover(), 0, "one", "Expect intact records")
        m.reconcile(ticket, "one", "Read back from client")
        return m

    def observe(self, m, start=1, value=True, **over):
        data = dict(scope="live", source="client", first=start, last=start+7,
                    seen=8, metrics={"ok": value})
        m.observe(1, **dict(data, **over))
        return m.view()["status"]

    def test_no_implicit_evidence(self):
        m = self.launch(spec())
        self.assertEqual(self.observe(m, scope="rehearsal"), "unknown")
        self.assertEqual(self.observe(m, source="operator"), "unknown")
        self.assertEqual(self.observe(m, value=1), "unknown")
        self.assertEqual(self.observe(m, 9), "unknown")
        self.assertEqual(self.observe(m, 17, False), "failed")
        self.assertEqual(self.observe(m, 25), "failed")

    def test_missing_intervals_survive_later_success(self):
        m = self.launch(spec())
        self.assertEqual(self.observe(m), "met")
        self.assertEqual(self.observe(m, 10, source="summary"), "unknown")
        self.assertEqual(self.observe(m, 18), "unknown")
        with self.assertRaises(ValueError):
            self.observe(m, 18)

    def test_recovery_from_actual_worker_death(self):
        m = self.launch(spec())
        self.observe(m, value=False)
        command = ("import os, sys; from harness.contract import Mission; m=Mission(sys.argv[1]); "
                   "m.prepare(1,1,'two','Fix output'); os._exit(7)")
        self.assertEqual(subprocess.run([sys.executable, "-c", command, str(self.path)], cwd=ROOT).returncode, 7)
        with Mission(self.path) as fresh:
            worker = fresh.takeover()
            ticket = fresh.view()["pending"]["ticket"]
            with self.assertRaises(ValueError):
                fresh.prepare(worker, 1, "another", "blind retry")
            fresh.reconcile(ticket, "two", "Observed two")
            with self.assertRaises(ValueError):
                m.prepare(1, 2, "old", "worker retired")
            with self.assertRaises(ValueError):
                self.observe(m)
            self.assertEqual(fresh.view()["status"], "unknown")
            self.assertEqual(fresh.view()["retired"]["failed"], 1)
            fresh.observe(2, scope="live", source="summary", first=1, last=8, seen=8, metrics={"ok": True})
            self.assertEqual(fresh.view()["status"], "met")
            self.assertEqual(m.view()["failures"]["output"]["revision"], "one")

    def test_unexpected_readback_and_unchanged_operation(self):
        m = self.launch(spec())
        self.observe(m)
        ticket = m.prepare(1, 1, "two", "try")
        self.assertEqual(m.view()["status"], "unknown")
        with self.assertRaises(ValueError):
            m.reconcile(ticket, "three", "Observed three")
        self.assertEqual(m.reconcile(ticket, "one", "Unchanged"), 1)
        self.assertEqual(m.view()["status"], "met")
        ticket = m.prepare(1, 1, "two", "try")
        self.assertEqual(m.reconcile(ticket, "three", "Observed three", unexpected=True), 2)
        self.assertEqual(list(m.history())[-1]["event"], "diverged")
        self.assertEqual(m.view()["status"], "unknown")

    def test_unchanged_readback_keeps_the_failure_and_cursor(self):
        m = self.launch(spec())
        self.assertEqual(self.observe(m, value=False), "failed")
        ticket = m.prepare(1, 1, "one", "Apply the same bytes again")
        self.assertEqual(m.reconcile(ticket, "one", "Read back the running service"), 1)
        self.assertEqual(list(m.history())[-1]["event"], "unchanged")
        view = m.view()
        self.assertEqual((view["status"], view["retired"]["failed"], view["pending"]), ("failed", 0, None))
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            self.observe(m)
        self.assertEqual(self.observe(m, 9), "failed")
        # A changed revision is still a new generation with its own interval.
        ticket = m.prepare(1, 1, "two", "Fix output")
        self.assertEqual(m.reconcile(ticket, "two", "Read back two"), 2)
        m.observe(2, scope="live", source="client", first=1, last=8, seen=8, metrics={"ok": True})
        self.assertEqual(m.view()["status"], "met")
        self.assertEqual(m.view()["retired"]["failed"], 1)

    def test_only_a_verified_new_instance_restarts_identical_bytes(self):
        m = Mission(self.path, spec(), clock=lambda: self.clock)
        self.addCleanup(m.close)
        ticket = m.prepare(m.takeover(), 0, "one", "Expect intact records")
        self.assertEqual(m.reconcile(ticket, "one", "First launch", instance="launch 1"), 1)
        self.assertEqual(self.observe(m, value=False), "failed")
        # The same instance read back again is the same generation.
        ticket = m.prepare(1, 1, "one", "Apply the same bytes again")
        self.assertEqual(m.reconcile(ticket, "one", "Still the first launch", instance="launch 1"), 1)
        self.assertEqual(m.view()["status"], "failed")
        # No instance evidence cannot stand in for a relaunch.
        ticket = m.prepare(1, 1, "one", "Apply the same bytes again")
        self.assertEqual(m.reconcile(ticket, "one", "Instance not observed"), 1)
        self.assertEqual(m.view()["status"], "failed")
        ticket = m.prepare(1, 1, "one", "Start the same bytes again")
        for invalid in ("", 2):
            with self.assertRaises(ValueError):
                m.reconcile(ticket, "one", "Malformed instance", instance=invalid)
        self.assertEqual(m.reconcile(ticket, "one", "Second launch", instance="launch 2"), 2)
        row = list(m.history())[-1]
        self.assertEqual((row["event"], row["revision"], row["instance"]), ("applied", "one", "launch 2"))
        view = m.view()
        self.assertEqual((view["status"], view["instance"], view["retired"]["failed"]), ("unknown", "launch 2", 1))
        self.assertEqual(view["failures"]["output"]["instance"], "launch 1")
        m.observe(2, scope="live", source="client", first=1, last=8, seen=8, metrics={"ok": True})
        self.assertEqual(m.view()["status"], "met")
        # A retired identity cannot buy another fresh interval.
        ticket = m.prepare(1, 2, "one", "Start the same bytes again")
        with self.assertRaisesRegex(ValueError, "Retired instance"):
            m.reconcile(ticket, "one", "Replayed first launch", instance="launch 1")
        self.assertEqual(m.view()["pending"]["ticket"], ticket)
        # Old bytes in a new instance are not what the worker asked for.
        self.assertEqual(m.reconcile(ticket, "one", "Still the second launch", instance="launch 2"), 2)
        ticket = m.prepare(1, 2, "two", "Fix output")
        with self.assertRaisesRegex(ValueError, "Unexpected readback"):
            m.reconcile(ticket, "one", "Third launch", instance="launch 3")
        self.assertEqual(m.reconcile(ticket, "one", "Third launch", instance="launch 3", unexpected=True), 3)
        self.assertEqual(list(m.history())[-1]["event"], "diverged")
        self.assertEqual(reconstruct(spec(), list(m.history()), [view])["instance"], "launch 3")

    def test_reconstruction_checks_the_opening_snapshot(self):
        contract = spec()
        with Mission(":memory:", contract, clock=lambda: 5) as m:
            opening = m.view()
            ticket = m.prepare(m.takeover(), 0, "one", "Expect intact records")
            m.reconcile(ticket, "one", "Read back from client")
            later = m.view()
            events = list(m.history())
        self.assertEqual(opening["seq"], 1)
        for snapshots in ([opening], [opening, later], [later]):
            self.assertEqual(reconstruct(contract, events, snapshots)["generation"], 1)
        self.assertEqual(reconstruct(contract, events[:1], [opening])["status"], "unknown")
        for changed in (dict(opening, generation=1), dict(opening, status="met"),
                        dict(opening, checks={"output": {"status": "met"}}), dict(opening, worker=1)):
            with self.assertRaisesRegex(ValueError, "Incorrect assessment at mission event 1"):
                reconstruct(contract, events, [changed])
        # A snapshot of an event that never happened is still refused.
        with self.assertRaisesRegex(ValueError, "diverged"):
            reconstruct(contract, events, [dict(opening, seq=len(events)+1)])

    def test_sampling_and_expiry(self):
        m = self.launch(spec("sample", max_age_s=5))
        self.assertEqual(self.observe(m, seen=1), "met")
        for self.clock in (90, 106):
            self.assertEqual(m.view()["status"], "unknown")
        self.assertEqual(self.observe(m, 9, False), "failed")
        self.assertEqual(self.observe(m, 17, seen=0), "failed")
        self.assertEqual(self.observe(m, 25), "met")

    def test_contract_is_owner_supplied(self):
        self.launch(spec())
        with self.assertRaises(ValueError):
            Mission(self.path, spec("sample"))
        for invalid in (spec("unknown"), spec(max_age_s=-1), spec(anything=5), {}, None):
            with self.assertRaises(ValueError):
                checked(invalid)

    def test_rehearsal_does_not_prove_live_behavior(self):
        contract = spec()
        contract["checks"]["output"]["sources"] = ["screen"]
        with Mission(self.path, contract) as m:
            a = ScreenEvidence(m, "rev", exec_receipt(1), "rehearsal")
            snap = dict(samples=1, failures=0, result=dict(status="observing", ok=True))
            a.update(snap, 1)
            self.assertEqual(snap["grade"]["assessment"], "unknown")
            b = ScreenEvidence(m, "rev", exec_receipt(2), "live")
            b.update(snap, 2)
            self.assertEqual(snap["grade"]["assessment"], "unknown")

    def test_occlusion_preserves_failure_and_witness(self):
        contract = json.loads((ROOT/"contracts/descent.json").read_text())
        with Mission(self.path, contract) as m:
            a = ScreenEvidence(m, "rev", exec_receipt(1), "rehearsal")
            for i,(status,count,faults,expected) in enumerate([
                    ("observing",0,0,"unknown"), ("observing",1,0,"met"),
                    ("failed",1,1,"failed"), ("unrecognized",0,1,"failed")], 1):
                snap = dict(samples=i, failures=faults, result=dict(status=status, descents=count))
                a.update(snap, i)
                self.assertEqual(snap["grade"]["assessment"], expected)
            self.assertEqual(m.view()["checks"]["descent"]["status"], "met")


def exec_receipt(launch, revision="rev"):
    return dict(launch=launch, revision=revision, instance=f"EXEC {launch} at {launch}.5")


class LaunchIdentityTests(unittest.TestCase):
    """The observer grades what the PC read at EXEC, never what it was told."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.session = Path(root.name)
        contract = spec("sample")
        contract["checks"]["output"]["sources"] = ["screen"]
        self.mission = Mission(":memory:", contract)
        self.addCleanup(self.mission.close)
        self.good = dict(samples=1, failures=0, result=dict(status="observing", ok=True))

    def receipts(self, *entries, tail=""):
        lines = "".join(json.dumps(dict(time=100.25+i, **e))+"\n" for i, e in enumerate(entries))
        (self.session/"interventions.jsonl").write_text(lines+tail)

    def test_matching_launch_and_relaunch_of_the_same_bytes(self):
        self.receipts(dict(request=4, event="EXEC requested", launch=1, revision="a"*64),
                      dict(request=5, event="EXEC requested", launch=2, revision="a"*64))
        first = observed_launch(self.session, 4, 1)
        self.assertEqual(first, dict(launch=1, revision="a"*64, instance="EXEC 1 at 100.25"))
        self.assertEqual(attribute("a"*64, first), "observed")
        a = ScreenEvidence(self.mission, "a"*64, first, "live")
        a.update(dict(self.good, failures=1, result=dict(status="failed", ok=False)), 1)
        self.assertEqual(self.mission.view()["status"], "failed")
        # The registered bytes start again. That launch earns its own interval.
        b = ScreenEvidence(self.mission, "a"*64, observed_launch(self.session, 5, 2), "live")
        self.assertEqual((a.generation, b.generation), (1, 2))
        snap = dict(self.good)
        b.update(snap, 2)
        self.assertEqual(snap["grade"]["assessment"], "met")
        view = self.mission.view()
        self.assertEqual((view["revision"], view["instance"], view["retired"]["failed"]),
                         ("a"*64, "EXEC 2 at 101.25", 1))
        applied = [e for e in self.mission.history() if e["event"] == "applied"]
        self.assertEqual([e["receipt"] for e in applied], ["EXEC 1 read the intended bytes",
                                                           "EXEC 2 read the intended bytes"])
        # The first launch cannot be presented again for another fresh interval.
        with self.assertRaisesRegex(ValueError, "Retired instance"):
            ScreenEvidence(self.mission, "a"*64, first, "live")

    def test_mismatched_launch_fails_and_records_what_ran(self):
        self.receipts(dict(request=4, event="EXEC requested", launch=1, revision="b"*64))
        observed = observed_launch(self.session, 4, 1)
        with self.assertRaisesRegex(ValueError, "different bytes"):
            attribute("a"*64, observed)
        with self.assertRaisesRegex(ValueError, "different bytes"):
            ScreenEvidence(self.mission, "a"*64, observed, "live")
        last = list(self.mission.history())[-1]
        self.assertEqual((last["event"], last["revision"]), ("diverged", "b"*64))
        self.assertIn("not the intended " + "a"*64, last["receipt"])
        view = self.mission.view()
        self.assertEqual((view["status"], view["revision"], view["pending"]), ("unknown", "b"*64, None))
        self.assertFalse(any(e["event"] == "observed" for e in self.mission.history()))

    def test_changed_file_has_no_digest_and_stays_unknown(self):
        self.receipts(dict(request=4, event="EXEC requested", launch=1, revision="a"*64),
                      dict(request=4, event="revision mismatch", revision="a"*64))
        # The latest attempt under this request read other bytes.
        observed = observed_launch(self.session, 4)
        self.assertEqual(observed, dict(launch=None, revision=None, instance=None))
        with self.assertRaisesRegex(ValueError, "different bytes"):
            attribute("a"*64, observed)
        with self.assertRaisesRegex(ValueError, "different bytes"):
            ScreenEvidence(self.mission, "a"*64, observed, "live")
        view = self.mission.view()
        self.assertEqual((view["status"], view["generation"], view["pending"]["revision"]), ("unknown", 0, "a"*64))
        # The tracker's own numbered launch is still attributable.
        self.assertEqual(observed_launch(self.session, 4, 1)["revision"], "a"*64)

    def test_missing_launch_record_is_unknown_until_one_is_observed(self):
        self.assertIsNone(observed_launch(self.session, 4, 1))
        self.assertEqual(attribute("a"*64, None), "stated")
        self.receipts(dict(request=9, event="EXEC requested", launch=1, revision="a"*64),
                      dict(request=4, event="EXEC requested", launch=2, revision="a"*64),
                      dict(request=4, event="file accepted", revision="a"*64),
                      tail='{"request":4,"event":"EXEC requested","launch":1,"revi')
        self.assertIsNone(observed_launch(self.session, 4, 1))
        with self.assertRaisesRegex(ValueError, "No recorded launch"):
            ScreenEvidence(self.mission, "a"*64, None, "live")
        view = self.mission.view()
        self.assertEqual((view["status"], view["generation"]), ("unknown", 0))
        self.assertEqual(view["pending"]["revision"], "a"*64)
        # A later observer with a receipt settles the same ticket. Nothing is replayed.
        later = ScreenEvidence(self.mission, "a"*64, observed_launch(self.session, 4, 2), "live")
        self.assertEqual(later.generation, 1)
        events = [e["event"] for e in self.mission.history()]
        self.assertEqual((events.count("prepared"), events[-1]), (1, "applied"))
        snap = dict(self.good)
        later.update(snap, 1)
        self.assertEqual(snap["grade"]["assessment"], "met")


class RecordedTrials(unittest.TestCase):
    root = ROOT/"bench/results/continuity"

    def test_same_monitor_has_different_outcomes(self):
        from bench.oversight import verify
        for name, expected in (("every", "unknown"), ("sample", "met")):
            trial = verify(self.root/name)
            self.assertEqual(trial["status"], "met")
            self.assertEqual(trial["retired"]["failed"], 1)
            self.assertEqual({b["status"] for b in trial["batches"] if b["method"] == "sample"}, {expected})
            self.assertEqual(trial["batches"][-1]["worker"], 2)

    def test_forged_result_and_client_clock(self):
        import shutil

        from bench.oversight import verify
        with tempfile.TemporaryDirectory() as tmp:
            trial = Path(tmp)/"every"
            shutil.copytree(self.root/"every", trial)
            for file in ("transcript.jsonl", "client.jsonl"):
                path = trial/file
                raw = path.read_text()
                rows = [json.loads(row) for row in raw.splitlines()]
                if file == "transcript.jsonl":
                    first = next(r for r in rows if r["args"].get("text") == "Mission evidence")
                    first["args"]["state"]["status"] = "met"
                else:
                    rows[0]["durations"] = [1]*64
                path.write_text("".join(json.dumps(row)+"\n" for row in rows))
                with self.assertRaises(ValueError):
                    verify(trial)
                path.write_text(raw)

    def test_two_rehearsals(self):
        from bench.operator.rehearse import verify
        self.assertEqual(verify(self.root/"game"), dict(regression="failed", corrected="met"))

    def test_discrete_interrupt_identity_and_extra_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp)/"events")
            with Transcript(path) as log:
                log.event("irq", {"n": 2, "hart": 0})
            match = Event("irq", dict(n=2, hart=0))
            other = Event("irq", dict(n=3, hart=0))
            for events, ok in (([match], True), ([other], False), ([match, other], False)):
                machine = FakeRig()
                machine.events = events
                self.assertEqual(replay(path, machine).ok, ok)
