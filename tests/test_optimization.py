"""Live learning must preserve the payload through both useful and harmful trials."""
import io
import json
import os
import socket
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from bench import optimize
from bench.operator import tune
from harness.rig.gateport import GatePortRig
from harness.worlds.decisions import Failure, Interface, Sample, build, evaluate
from harness.worlds.dos.machine import BLOCK, PROTECT, READ_FOLDED, machine
from harness.worlds.optimization import Bandit, Decisions, WINDOW, validate
from harness.worlds.unix.machine import RELAY
from harness.worlds.unix.workshop import OUTPUT, Reply
from tests.test_dos import QEMU, scratch


PORT = Interface.parse("sort:value other clock:local before after")
SPEC = [["value", ">", "other", "after"], ["value", "<", 1, "before"]]


class Learning(unittest.TestCase):
    def test_measured_choices_reverse_and_recur_without_labels(self):
        learner = Bandit("drive", None)
        for distinct, winner in [(2, "direct"), (8, "folded"), (2, "direct")]:
            for _ in range(12):
                latency = 300 if learner.active == winner else 700
                result = learner.choose(distinct, latency, 100, 0)
            self.assertEqual(result["next"], winner)
        self.assertEqual(len(learner.models), 2)
        # Change the cost with no change in the working set.
        for _ in range(80):
            learner.choose(2, 300 if learner.active == "folded" else 2000, 100, 0)
        self.assertEqual(learner.choose(2, 500, 100, 0)["best"], "folded")

    def test_wait_cost_and_challenges(self):
        learner = Bandit("drive", None)
        reasons = set()
        for _ in range(144):
            cold = learner.active == "folded"
            trial = learner.choose(3, 1000 if cold else 900, 50, 0 if cold else 1000000)
            reasons.add(trial["event"])
        self.assertEqual(trial["best"], "folded")
        self.assertEqual(reasons, {"explore", "exploit", "challenge"})

    def test_zero_timeout_does_not_wait_on_an_empty_qemu_socket(self):
        rig = GatePortRig()
        channel, peer = socket.socketpair()
        with channel, peer, patch("socket.socket.recv", side_effect=AssertionError("blocked")):
            rig._sock = channel
            self.assertEqual(rig._pump(0), [])

    def test_projection_bound_mask_and_input_order(self):
        workshop = Mock()
        native = workshop.bind_rules.return_value
        native.return_value = Reply(1)
        worker = Decisions(workshop, PORT, SPEC, Mock())
        worker.learner.active = "memo"
        self.assertEqual(worker(Sample(1, (0, 2, 1), 7)), 1)
        self.assertEqual(worker(Sample(2, (0, 2, 2), 7)), 1)
        self.assertEqual(worker.native, 1)
        native.return_value = Reply(2)
        self.assertEqual(worker(Sample(3, (0, -1, 2), 7)), 2)
        self.assertEqual(worker.native, 2)
        workshop.run.return_value = Reply(2)
        with self.assertRaises(Failure):
            worker(Sample(4, (0, -1, 2), 1))
        self.assertEqual(worker.learner.rejected, {"memo"})
        self.assertFalse(worker.caches["memo"])

    def test_bad_legal_answer_recomputed_before_delivery(self):
        workshop, reports = Mock(), []
        workshop.bind_rules.return_value.return_value = Reply(0)
        workshop.run.return_value = Reply(1)
        worker = Decisions(workshop, PORT, SPEC, reports.append)
        worker.learner.active = "spin"
        self.assertEqual(worker(Sample(1, (0, 2, 0), 7)), 1)
        self.assertEqual((worker.native, worker.learner.calls), (2, 1))
        self.assertEqual(reports[-1]["event"], "rejected")
        for _ in range(48):
            self.assertNotEqual(worker.learner.choose(1, 1, 1, 0)["next"], "spin")

    def test_invalid_advice_never_becomes_a_profile(self):
        for proposal in ([], {"spin_us": -1, "cache": 0}, {"spin_us": True, "cache": 5},
                         {"spin_us": 101, "cache": 1}, {"spin_us": 1, "cache": 33},
                         {"spin_us": 1, "cache": 1, "extra": 1}):
            with self.assertRaises(ValueError):
                validate("drive", proposal)
        with scratch() as root:
            for invalid in ("pipe", "link", "oversize"):
                learner = Bandit("drive", Mock(), root)
                if invalid == "pipe":
                    os.mkfifo(learner.inbox)
                elif invalid == "link":
                    learner.inbox.symlink_to(root)
                else:
                    learner.inbox.write_bytes(b" " * 256 + b"{}")
                self.assertEqual(learner.listen()["admission"], "invalid")
                self.assertNotIn("advisor", learner.profiles)

    def test_delayed_worker_gets_one_trial_for_observed_binding_only(self):
        with scratch() as root:
            def report(state):
                with (root/"transcript.jsonl").open("a") as out:
                    print(json.dumps(dict(args=dict(text="Live optimization", state=state))), file=out)

            learner = Bandit("decisions", report, root)
            for i in range(WINDOW):
                learner.record(i, 0, 0, False)
            token, obs = tune.observe(root, "decisions")
            self.assertNotIn(token, str(obs))
            proposal = {"spin_us": 4, "cache": 1}
            with self.assertRaises(ValueError):
                tune.submit(root, "decisions", "old", proposal)
            tune.submit(root, "decisions", token, proposal)
            with self.assertRaises(FileExistsError):
                tune.submit(root, "decisions", token, proposal)
            for i in range(WINDOW):
                learner.record(i, 0, 0, False)
            self.assertEqual(learner.profiles["advisor"], (4, 1))
            with self.assertRaises(ValueError):
                tune.observe(root, "decisions")
            self.assertNotIn("advisor", Bandit("decisions", report, root).profiles)


@unittest.skipUnless(QEMU and RELAY.exists(), "needs QEMU, gate, dos-drive and user-relay")
class Hardware(unittest.TestCase):
    def test_raw_code_breaks_residency_and_cannot_request_it(self):
        with scratch() as root, machine(root, evolve=True) as disk:
            target = disk.workshop
            # Write 42 to the reply buffer, then return an empty reply.
            raw = {"rv64": struct.pack("<6I", 0x02a00293, 0x0055b023, 0x513, 0x593, 0x613, 0x73).hex()}
            with self.assertRaises(ValueError):
                target.bind_rules(PORT, raw)
            bound = target.bind_rules(PORT, SPEC)
            with patch.object(target.memory, "load", wraps=target.memory.load) as load:
                self.assertEqual(bound([3, 0, 2, 0], 0), Reply(1))
                self.assertEqual(bound([3, 1, 0, 0], 20000), Reply(2))
                self.assertEqual(load.call_count, 1)
                evaluate(target, build(PORT, raw), Sample(1, (0, 1, 0), 7))
                self.assertEqual(target.memory.read(OUTPUT, 1), b"*")
                self.assertEqual(bound([3, 1, 2, 0], 0), Reply(0))
                self.assertEqual(target.memory.read(OUTPUT, 1), b"\0")
                self.assertEqual(load.call_count, 3)

    def test_no_stale_alias_after_reindex_write_and_protect(self):
        with scratch() as root, machine(root, optimize=True) as disk, tempfile.TemporaryFile() as file:
            fd = file.fileno()
            offset = BLOCK * 512
            os.pwrite(fd, b"first", offset)
            os.pwrite(fd, b"other", 0)
            for i, choice in enumerate(("direct", "ready-folded", "folded", "ready-direct", "folded")):
                disk.learner.active = choice
                self.assertEqual(disk.read(1, fd, 0, 5), b"other")
                self.assertEqual(disk.read(1, fd, offset, 5), b"first" if not i else bytes([i])*5)
                disk.write(1, fd, offset, bytes([i+1])*5)
            disk.request(PROTECT, start=1)
            with self.assertRaises(OSError):
                disk.write(1, fd, offset, b"oops!")
            self.assertEqual(disk.read(1, fd, offset, 5), bytes([5])*5)
            with self.assertRaises(OSError):
                disk.request(READ_FOLDED, 1, shift=33)

    def test_one_boot_client_and_detection_of_tampering(self):
        with scratch() as root, redirect_stdout(io.StringIO()):
            session = root/"lab"
            result = optimize.run(session, False)
            self.assertEqual(result["verified"], 6*optimize.LENGTH)
            path = session/"transcript.jsonl"
            original = path.read_text()
            for change in ("stop", "evidence"):
                rows = [json.loads(line) for line in original.splitlines()]
                step = next(r for r in rows if r["args"].get("text") == "Live optimization")
                if change == "stop":
                    step.update(dir="cmd", name="park")
                else:
                    step["args"]["state"]["next"] = "unknown"
                path.write_text("".join(json.dumps(row)+"\n" for row in rows))
                with self.assertRaises(ValueError):
                    optimize.verify(session)
            path.write_text(original)
            responses = session/"responses.jsonl"
            responses.write_text(responses.read_text().split("\n", 1)[1])
            with self.assertRaises(ValueError):
                optimize.verify(session)
