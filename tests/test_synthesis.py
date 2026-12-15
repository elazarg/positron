"""Test the scope of live code generation and its portability claims."""
import io
import json
import operator
import os
import shutil
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from bench import placement, portable, synthesize
from harness.worlds.decisions import Failure, Interface
from harness.worlds.dos.machine import BLOCK, INSTALL, READ_INDEX, machine
from harness.worlds.dos.synthesis import (Optimizer, Plan, RecordRule, Records,
                                         WINDOW, index, misses, search)
from harness.worlds.unix.machine import RELAY
from tests.test_dos import QEMU, scratch

SCHEMA = Interface.parse("event:high low threshold:local alarm")
RULES = [["high", ">", "threshold", "alarm"]]
FIELDS = {"high": 510, "low": 2}


class Strategy(unittest.TestCase):
    def test_local_minimum_needs_multiple_terms(self):
        stream = list(synthesize.traffic(137))
        masks = set()
        for off in (0, synthesize.LENGTH):
            keys = [(1, 1, b) for b, _ in stream[off:off+32]]
            mask = search(keys[:16])
            masks.add(mask)
            self.assertEqual(misses(keys[16:], mask), 8)
            self.assertEqual(min(misses(keys[16:], 1 | (1 << i)) for i in range(1, 33)), 16)
        self.assertEqual(len(masks), 2)
        self.assertEqual(search([(1, 0, j) for j in range(32)]), 1)

    def test_holdout_and_rejection(self):
        disk = Mock()
        disk.request.return_value = b"hash", b"decision"
        learner = Optimizer(disk)
        for b in [0, 512]*8 + list(range(16)):
            learner.observe((1, 0, b), 100, 0, False)
        disk.request.assert_not_called()
        for cost in (100, 110, 100):
            for b in [0, 512]*(WINDOW//2):
                learner.observe((1, 0, b), cost, 0, False)
        self.assertEqual(learner.active, Plan())
        self.assertEqual(disk.request.call_count, 2)

    def test_binding_validation_and_signed_input_bias(self):
        for fields in ({"high": -2, "low": 0}, {"low": 0}, {"high": 2, "low": 3},
                       {"high": 2, "low": 512}, {"high": False, "low": 2}):
            with self.assertRaises(ValueError):
                RecordRule(SCHEMA, RULES, fields, "threshold")
        with self.assertRaises(ValueError):
            RecordRule(SCHEMA, [["threshold", "<", "low", "alarm"]], FIELDS, "threshold")
        contract = RecordRule(SCHEMA, RULES, FIELDS, "threshold")
        self.assertEqual(contract.values(bytes(510)+b"\xff\xff", 32768), (32767, -32768, 0))

    def test_same_search_with_a_different_cost(self):
        for bits in [3, 9, 12, 20]:
            keys = [(i+1) << bits for i in range(64)]
            self.assertEqual(placement.distribution(keys, 4, 1), [64, 0, 0, 0])
            self.assertEqual(placement.distribution(keys, 4, placement.balance(keys, 4)), [16]*4)

    def test_feedback_all_six_inputs_four_branches(self):
        values = portable.teleport(range(4))
        self.assertEqual(len(values), 24)
        self.assertAlmostEqual(min(values), 1)
        self.assertAlmostEqual(sum(portable.teleport([0]*4)), 12)


@unittest.skipUnless(QEMU and RELAY.exists(), "needs gate, dos-drive, user relay and QEMU")
class Native(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(scratch())
        self.disk = self.enterContext(machine(self.tmp, evolve=True))
        self.fd = self.enterContext(tempfile.TemporaryFile()).fileno()

    def test_native_comparisons_all_operands_and_maximum_size(self):
        d = self.disk
        for relation, test in zip(("==", "!=", "<", ">=", ">", "<="),
                                  (operator.eq, operator.ne, operator.lt, operator.ge, operator.gt, operator.le)):
            for rhs in ("threshold", "low", -32768, -1, 0, 32767):
                rule = RecordRule(SCHEMA, [["high", relation, rhs, "alarm"]]*32, FIELDS, "threshold")
                slot, code = d.request(INSTALL, payload=struct.pack("<I", 0xffffff)+rule.wire)
                self.assertLessEqual(len(slot+code), 1024)
                for value in (0, 32768, 65535):
                    data = struct.pack("<256H", 0, 3, *([0]*253), value)
                    d.write(1, self.fd, 2, data)
                    expected = test(value, 32768 if rhs == "threshold" else 3 if rhs == "low" else rhs+32768)
                    self.assertEqual(d.record(1, self.fd, 2, 32768), (data, int(expected)))

    def test_invalid_description_never_replaces_a_valid_kernel(self):
        d = self.disk
        with self.assertRaises(OSError):
            d.request(READ_INDEX, 1)
        head = struct.pack("<I", 1)
        d.request(INSTALL, payload=head+RecordRule(SCHEMA, RULES, FIELDS, "threshold").wire)
        binding = d.kernel
        for spec in [b"", b"\0"*4, struct.pack("<I", 0x1000001), head+b"X", head+bytes(264),
                     *(head+struct.pack("<HBBHH", *row) for row in [
                         (511, 1, 0, 0, 1), (0, 6, 0, 0, 1), (0, 0, 3, 0, 1),
                         (0, 0, 1, 1, 1), (0, 0, 0, 512, 1), (0, 0, 0, 0, 16)])]:
            with self.assertRaises(OSError):
                d.request(INSTALL, payload=spec)
            self.assertIs(d.kernel, binding)
        os.pwrite(self.fd, bytes(510)+b"\xff\xff", 0)
        self.assertEqual(d.record(1, self.fd, 0, 0)[1], 1)

    def test_wrong_answer_supersession_and_mask(self):
        d = self.disk
        os.pwrite(self.fd, bytes(510)+b"\xff\xff", 0)
        def service():
            r = Records(d, SCHEMA, RULES, FIELDS, "threshold")
            r.optimizer.install(Plan(3, True))
            return r
        r = service()
        with patch.object(d, "record", return_value=(os.pread(self.fd, 512, 0), 0)):
            self.assertEqual(r.read(1, self.fd, 0, 1, 3)[1], 1)
        self.assertTrue(r.disabled)
        r = service()
        d.request(INSTALL, payload=struct.pack("<I", 1))
        self.assertEqual(r.read(1, self.fd, 0, 1, 3)[1], 1)
        self.assertTrue(r.disabled)
        with self.assertRaises(Failure):
            service().read(1, self.fd, 0, 1, 1)

    def test_ordinary_reads_learn_and_invalidate(self):
        d = self.disk
        d.synthesize()
        for b in (0, 512):
            os.pwrite(self.fd, struct.pack("<I", b), b*BLOCK)
        for b in [0, 512]*(WINDOW//2):
            self.assertEqual(d.read(1, self.fd, b*BLOCK, 4), struct.pack("<I", b))
        self.assertNotEqual(d.synthesis.active.mask, 1)
        d.write(1, self.fd, 512*BLOCK, b"next")
        self.assertEqual(d.read(1, self.fd, 512*BLOCK, 4), b"next")
        self.assertEqual(d.read(1, self.fd, 0, 4), bytes(4))


class Evidence(unittest.TestCase):
    @unittest.skipUnless(QEMU and shutil.which("qemu-system-riscv32"), "needs both emulators and drive")
    def test_native_leaves_run_unchanged(self):
        with scratch() as tmp, redirect_stdout(io.StringIO()):
            result = portable.run(tmp/"portable")
        self.assertEqual(result["feedback"]["minimum_fidelity"], 1)
        self.assertEqual(len(result["records"]["answers"]), 32)

    @unittest.skipUnless(QEMU and RELAY.exists(), "needs QEMU and built workloads")
    def test_replay_refuses_bad_client_or_strategy(self):
        with scratch() as tmp, redirect_stdout(io.StringIO()):
            path = tmp/"live"
            synthesize.run(path, 800, False)
            for name in ("client", "transcript"):
                source = path/(name+".jsonl")
                raw = source.read_text()
                lines = raw.splitlines()
                if name == "client":
                    lines.pop()
                else:
                    i = next(i for i, line in enumerate(lines) if "Kernel sample" in line)
                    row = json.loads(lines[i])
                    row["args"]["state"]["hits"] = 99
                    lines[i] = json.dumps(row)
                source.write_text("\n".join(lines)+"\n")
                with self.assertRaises(ValueError):
                    synthesize.verify(path)
                source.write_text(raw)
