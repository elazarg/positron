"""Bound the entire exchange, using local scripts and a simulated worker."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from harness import x86_worker as worker
from harness.adviser import AdviserError, exchange
from harness.x86_relay import Journal


def child(source):
    return [sys.executable, "-c", "import sys, json, time, os\n" + source]


class Exchange(unittest.TestCase):
    def test_one_object_in_and_one_out(self):
        argv = child('print(json.dumps({"seen": json.load(sys.stdin)}))')
        request = {"task": "save", "revision": 9, "label": "λ"}
        self.assertEqual(exchange(argv, request), {"seen": request})

    def test_limit_includes_the_newline_in_both_directions(self):
        argv = child("print(json.dumps(json.load(sys.stdin)))")
        self.assertEqual(exchange(argv, {}, limit=3), {})
        with self.assertRaisesRegex(AdviserError, "question too large"):
            exchange(argv, {}, limit=2)
        with self.assertRaisesRegex(AdviserError, "reply too large"):
            exchange(child('input(); print("x" * 1000000)'), {}, limit=16)

    def test_torn_ambiguous_and_invalid_objects_have_no_answer(self):
        for raw in (b"", b"{}", b"{}\n{}\n", b"[]\n", b"null\n", b"\xff\n",
                    b'{"n":1,"n":2}\n', b'{"n":NaN}\n', b'{"n":1e900}\n'):
            with self.subTest(raw=raw), self.assertRaises(AdviserError):
                exchange(child(f"input(); sys.stdout.buffer.write({raw!r})"), {})

    def test_unavailable_or_failed_adviser_does_not_echo_private_data(self):
        for argv in (["/nonexistent/private-argument"],
                     child('input(); print("{}"); sys.exit("private-diagnostic")')):
            with self.assertRaises(AdviserError) as caught:
                exchange(argv, {})
            self.assertNotIn("private", str(caught.exception))

    def test_the_deadline_includes_stalled_write_partial_read_and_exit(self):
        # A long sleep makes accidentally blocking on readline or wait visible.
        cases = (
            ("time.sleep(10)", {"body": "x" * 1_000_000}),
            ("input(); os.write(1, b'{'); time.sleep(10)", {}),
            ("input(); os.write(1, b'{}\\n'); os.close(1); time.sleep(10)", {}),
        )
        for source, request in cases:
            start = time.monotonic()
            with self.subTest(source=source), self.assertRaisesRegex(AdviserError, "deadline"):
                exchange(child(source), request, timeout=.5, limit=2_000_000)
            self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(exchange(child('input(); print("{}")'), {}), {})


class Worker(unittest.TestCase):
    def setUp(self):
        self.obs = {"session": "5eed1234", "next": 1, "value": 43, "last": "boot",
                    "state": "ready", "resident": "none", "input": "2"}

    def test_unusable_answer_is_never_learned(self):
        for rule in ({"void": 1}, {"command": "add", "operand": "x 70 mul"}):
            response = json.dumps({"rule": rule})
            with self.subTest(rule=rule), self.assertRaises(AdviserError):
                worker.Adviser(child(f"input(); print({response!r})")).ask(self.obs)

    def test_missing_advice_keeps_the_key_pending_and_journals_the_right_failure(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "worker.jsonl"
            adviser = worker.Adviser(child("input(); os.write(1, b'{'); time.sleep(10)"),
                                     timeout=.5)
            instance = worker.Worker("w", 1, path, knows="1", adviser=adviser)
            with mock.patch.object(worker.lan, "connect") as connect:
                channel = connect.return_value.__enter__.return_value
                channel.recv.return_value = {"observation": self.obs}
                self.assertEqual(instance.run(None, None, None), "adviser failed")
            channel.send.assert_called_once_with({"worker": "w", "generation": 1})
            entries, damaged = Journal.load(path)
            self.assertFalse(damaged)
            self.assertEqual([r["type"] for r in entries], ["start", "observation", "adviser failed"])
            self.assertIn("deadline", entries[-1]["why"])
            self.assertNotIn("2", instance.table)
