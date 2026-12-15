"""Live program interventions, from examples to the separate user hart."""
import json
import operator
import struct
import unittest
from unittest.mock import Mock, patch

from bench.operator import dos_worker
from harness.worlds.decisions import Failure, Interface, Sample, build, evaluate, infer
from harness.worlds.dos.assist import Trial, packet
from harness.worlds.dos.evolution import Port, decode, read_port, submit
from harness.worlds.dos.machine import machine
from harness.worlds.unix.machine import RELAY
from harness.worlds.unix.workshop import Reply
from tests.test_dos import QEMU, scratch

SCHEMA = "motor:error speed:local halt turn"
MOTOR = Interface.parse(SCHEMA)
STOP = [["error", "==", 1, "halt"]]
TURN = [["speed", ">", "error", "turn"]]


def call(seq=1, generation=0, choice=0, mask=7, schema=SCHEMA):
    return (struct.pack("<4sIIHH16h", b"PX1J", seq, generation, choice, mask, 1, -2, *([0]*14))
            + schema.encode()).ljust(512, b"\0")


class Rules(unittest.TestCase):
    def test_wire_validation(self):
        self.assertEqual(decode(call()), (SCHEMA, MOTOR, Sample(1, (1, -2), 7), (0, 0)))
        for msg in [call()[:256], call(mask=0), call(mask=6), call(mask=9),
                    call(schema="motor:x x:local go"), call(schema="motor:x:go local"),
                    call(schema="bad/%:x:local go"), call(schema="motor:x:local go go")]:
            with self.assertRaises(ValueError):
                decode(msg)

    def test_compiler_rejects_invalid_rules_and_programs(self):
        for spec in [[], STOP*33, ["error"], [["error", "=", 5, "turn"]],
                     [["input", "==", 5, "turn"]], [["error", ">", True, "turn"]],
                     [["error", "<", -32769, "turn"]], [["error", "<", 0, "drive"]],
                     {"rv64": "00"}, {"rv64": "00"*4098}]:
            with self.subTest(spec=str(spec)[:50]), self.assertRaises(ValueError):
                build(MOTOR, spec)

    def test_induce_comparisons_from_real_fields_and_reject_ambiguous_labels(self):
        rows = [Sample(i, (x, -40), 7).describe(MOTOR) for i, x in enumerate([-3, -2, 0, 1, 2])]
        self.assertEqual(infer(rows, [[0, "turn"], [1, "turn"], [2, "local"], [3, "halt"]]),
                         STOP + [["error", "<=", -2, "turn"]])
        for labels in [[], [[2, "local"], [2, "turn"]], [[1, "halt"], [9, "local"]],
                       [[1, "turn"], [2, "halt"]], [[1, "local"], [3, "run"]],
                       [[0, "turn"], [1, "local"], [2, "turn"]]]:
            with self.assertRaises(ValueError):
                infer(rows, labels)


class Intervention(unittest.TestCase):
    def setUp(self):
        tmp = scratch()
        self.root = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        self.folder = self.root / ".live"
        self.folder.mkdir()
        self.workshop = Mock()
        self.workshop.run.return_value = Reply(1)
        self.trial = Trial(self.folder, Mock(), self.root, workshop=self.workshop)
        self.track = self.trial.track
        self.track.active = dict(request=5, launch=3, revision="a"*64)
        self.trial.publish("observing")
        self.port = Port(self.track, self.workshop, SCHEMA, MOTOR)
        self.seq = 0
        self.step()

    def step(self, mask=7):
        self.seq += 1
        receipt = self.port.last[1:] if self.port.last else (0, 0)
        reply = self.port.step(Sample(self.seq, (self.seq % 2, -2), mask), receipt)
        return struct.unpack_from("<IIH", reply, 6)

    def queue(self, action="try", spec=None):
        submit(self.folder, read_port(self.folder), action, spec, "Motor test")

    def events(self):
        return [json.loads(line)["event"] for line in self.track.receipts.read_text().splitlines()]

    def test_only_live_hashed_launch_can_call(self):
        trial = Trial(self.folder, Mock(), self.root, workshop=self.workshop)
        self.assertEqual(trial.decision(call()), packet(b"P"))
        self.assertEqual(self.trial.decision(call())[:3], b"PXJ")
        self.assertEqual(self.trial.decision(call(schema="other:x:local go")), packet(b"P"))
        self.trial.end_launch()
        self.assertIsNone(read_port(self.folder))

    def test_worker_teaches_once_and_waits_for_later_screen_observations(self):
        self.step()
        seen = set()
        event = dos_worker.observe(self.root, "operator", seen)
        decision = dict(action="teach", args=['[[1,"halt"],[2,"local"]]'], prediction="Stop")
        dos_worker.apply(self.root, event, decision)
        with self.assertRaises(FileExistsError):
            dos_worker.apply(self.root, event, decision)
        self.step()
        self.assertEqual(self.port.spec, STOP)
        with self.assertRaises(ValueError):
            dos_worker.apply(self.root, event, decision)
        self.step()
        for stamp in (1, 2):
            (self.root/"watch.json").write_text(json.dumps(dict(launch=3, observed=stamp)))
            report = dos_worker.observe(self.root, "operator", seen)["event"]["watch"]
            self.assertEqual(report["observed"], stamp)
            self.assertIsNone(dos_worker.observe(self.root, "operator", seen))

    def test_model_cannot_submit_arbitrary_machine_code(self):
        event = dos_worker.observe(self.root, "operator", set())
        with self.assertRaises(ValueError):
            dos_worker.apply(self.root, event, dict(action="try", args=['{"rv64":"0000"}'], prediction="Bad"))

    def test_keep_requires_nonlocal_receipt_and_restores_by_schema_and_binary(self):
        self.workshop.run.return_value = Reply(0)
        self.queue(spec=STOP)
        self.step()
        self.queue("keep")
        self.workshop.run.return_value = Reply(1)
        self.step()
        self.assertFalse(self.port.saved.exists())
        self.queue("keep")
        self.step()
        self.assertTrue(self.port.saved.exists())
        self.assertLess(self.events().index("decision acknowledged"), self.events().index("rule kept"))
        self.port.close()
        self.track.active["launch"] += 1
        other = "motor:other speed:local halt turn"
        self.assertIsNone(Port(self.track, self.workshop, other, Interface.parse(other)).spec)
        self.assertEqual(Port(self.track, self.workshop, SCHEMA, MOTOR).spec, STOP)
        self.track.active["revision"] = "b"*64
        self.assertIsNone(Port(self.track, self.workshop, SCHEMA, MOTOR).spec)

    def test_open_trial_outlives_slow_operator_and_keeps_fresh_evidence(self):
        self.queue(spec=STOP)
        self.step()
        self.step()
        self.assertIsNone(read_port(self.folder)["deadline"])
        report = dict(self.track.active, observed=self.port.first_change + .1, result={"status": "failed"})
        (self.root/"watch.json").write_text(json.dumps(report))
        self.queue("keep")
        with patch("harness.worlds.dos.evolution.time.monotonic", return_value=1e12):
            self.step()
        kept = json.loads(self.track.receipts.read_text().splitlines()[-1])
        self.assertEqual(kept["witness"], report)
        self.assertEqual(self.port.spec, STOP)
        report["launch"] += 1
        (self.root/"watch.json").write_text(json.dumps(report))
        self.assertIsNone(self.port.witness())

    def test_probe_failure_has_no_live_effect(self):
        self.workshop.run.side_effect = Failure("timeout")
        self.queue(spec=TURN)
        self.assertEqual(self.step(), (2, 0, 0))
        self.assertIn("rule rejected", self.events())
        self.assertIsNone(self.port.trial)

    def test_revert_timeout_and_new_mask_preserve_sequence(self):
        self.queue(spec=STOP)
        self.step()
        self.queue("keep")
        self.step()
        self.queue(spec=TURN)
        self.step()
        self.queue("revert")
        self.assertEqual(self.step(), (5, 3, 1))
        self.assertEqual(self.port.spec, STOP)
        submit(self.folder, read_port(self.folder), "try", TURN, "Timed trial", seconds=1)
        with patch("harness.worlds.dos.evolution.time.monotonic", side_effect=[10, 12]):
            self.step()
            self.assertEqual(self.step(), (7, 5, 1))
        self.assertEqual(self.step(mask=1), (8, 6, 0))
        self.assertFalse(self.port.saved.exists())

    def test_bad_echo_closes_trial_and_invalidates_ticket(self):
        self.queue(spec=STOP)
        self.step()
        before = read_port(self.folder)
        self.assertEqual(self.port.step(Sample(3, (0, 0), 7), (0, 1)), packet(b"P"))
        with self.assertRaises(ValueError):
            submit(self.folder, before, "keep", None, "Late promotion")
        self.assertIn("receipt mismatch", self.events())
        # A new operator can still see and act on the resumed generation.
        event = dos_worker.observe(self.root, "operator", set())["event"]
        self.assertEqual(event["port"]["rule"], "local")
        self.assertNotEqual(event["port"]["token"], before["token"])
        self.assertFalse(self.port.saved.exists())


@unittest.skipUnless(QEMU and RELAY.exists(), "needs the gate, dos-drive and user-relay")
class Native(unittest.TestCase):
    def test_rv64_comparisons_timeout_trap_and_continuation(self):
        with scratch() as tmp, machine(tmp, evolve=True) as disk:
            target = disk.workshop
            for op, check in (("<", operator.lt), ("<=", operator.le), (">", operator.gt),
                              (">=", operator.ge), ("==", operator.eq), ("!=", operator.ne)):
                for right in [-32768, -2049, -1, 0, 1, 32767, "speed"]:
                    program = build(MOTOR, [["error", op, right, "turn"]])
                    for left in [-32768, -2048, 0, 20, 32767]:
                        result = evaluate(target, program, Sample(1, (left, 0), 7))
                        self.assertEqual(result, 2*check(left, 0 if right == "speed" else right))
            sample = Sample(2, (1, 2), 7)
            for code, reason in [("00000000", "trap"), ("6f000000", "timeout")]:
                with self.assertRaisesRegex(Failure, reason):
                    evaluate(target, build(MOTOR, {"rv64": code}), sample)
                self.assertEqual(evaluate(target, build(MOTOR, STOP+TURN), sample), 1)
                self.assertIn("read", disk.sample())
