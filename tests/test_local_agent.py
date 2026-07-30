"""The local operator experiment is an authority instrument, not a demo script."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bench.operator.local_agent import (
    ACTION_GRAMMAR,
    ExperimentError,
    Journal,
    JournalError,
    LocalModel,
    _last_action,
    _parse_hexdump,
    _policy_error,
    _prompt,
)
from bench.operator.opctl import SENTINEL, send_command


class TestDecisionJournal(unittest.TestCase):
    def test_intent_and_result_survive_a_new_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "journal.jsonl"
            journal = Journal(path)
            decision = journal.append(
                "decision",
                decision_id="d0",
                action={"kind": "command", "command": "regs 1", "reason": "look"},
            )
            self.assertEqual(journal.pending_decision(), decision)
            journal.append("result", decision_id="d0", response="parked")
            recovered = Journal(path)
            self.assertIsNone(recovered.pending_decision())
            self.assertEqual(len(recovered.records), 2)

    def test_tampering_breaks_the_chain(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "journal.jsonl"
            Journal(path).append("trigger", response="trap")
            text = path.read_text(encoding="utf-8").replace("trap", "tick")
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(JournalError):
                Journal(path)

    def test_truncated_tail_is_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "journal.jsonl"
            Journal(path).append("trigger", response="trap")
            with path.open("ab") as handle:
                handle.write(b'{"seq":')
            with self.assertRaises(JournalError):
                Journal(path)

    def test_an_older_uncertain_decision_cannot_hide_behind_a_completed_one(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "journal.jsonl"
            journal = Journal(path)
            earlier = journal.append(
                "decision",
                decision_id="d0",
                action={"kind": "command", "command": "run 1 0x80000000"},
            )
            journal.append(
                "decision",
                decision_id="d1",
                action={"kind": "command", "command": "regs 1"},
            )
            journal.append("result", decision_id="d1", response="snapshot")
            self.assertEqual(journal.pending_decision(), earlier)


class TestLocalInferenceAdapter(unittest.TestCase):
    def test_noisy_cli_output_yields_the_last_valid_action(self):
        text = 'banner {"old":true}\\n```json\\n{"kind":"finish","status":"failure","reason":"x"}\\n```'
        self.assertEqual(
            _last_action(text),
            {"kind": "finish", "status": "failure", "reason": "x"},
        )

    def test_missing_action_is_an_instrument_error(self):
        with self.assertRaises(ExperimentError):
            _last_action("model emitted prose only")

    def test_an_echoed_mission_object_is_not_mistaken_for_an_action(self):
        text = '{"hart":1,"target_sum":"0x12"}\nError: sampler failed'
        with self.assertRaisesRegex(ExperimentError, "sampler failed"):
            _last_action(text)

    def test_runtime_is_invoked_without_a_host_shell_and_as_one_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory) / "llama-cli"
            model = Path(directory) / "model.gguf"
            cli.touch()
            model.touch()
            completed = mock.Mock(
                returncode=0,
                stdout='{"kind":"finish","status":"failure","reason":"bounded"}',
                stderr="",
            )
            with mock.patch("subprocess.run", return_value=completed) as run:
                action, _cost = LocalModel(cli, model).decide("mission")
            argv = run.call_args.args[0]
            self.assertIn("--single-turn", argv)
            self.assertIn("--offline", argv)
            self.assertIn("--grammar", argv)
            self.assertEqual(argv[argv.index("--grammar") + 1], ACTION_GRAMMAR)
            self.assertNotIn("shell", run.call_args.kwargs)
            self.assertEqual(action["kind"], "finish")


class TestOperatorSocketBoundary(unittest.TestCase):
    def test_a_lost_reply_is_not_retried_after_command_delivery(self):
        class LostReply:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return None

            def settimeout(self, _timeout):
                pass

            def connect(self, _path):
                pass

            def sendall(self, _data):
                pass

            def recv(self, _length):
                raise ConnectionResetError("peer vanished")

        factory = mock.Mock(return_value=LostReply())
        with mock.patch("bench.operator.opctl.socket.socket", factory):
            with self.assertRaisesRegex(OSError, "uncertain; not retried"):
                send_command("/tmp/operator.sock", "run 1 0x80000000", timeout=1.0)
        self.assertEqual(factory.call_count, 1)

    def test_a_complete_sentinel_delimited_reply_is_returned(self):
        class Reply:
            def __init__(self):
                self.chunks = [b"machine ok" + SENTINEL]

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return None

            def settimeout(self, _timeout):
                pass

            def connect(self, _path):
                pass

            def sendall(self, _data):
                pass

            def recv(self, _length):
                return self.chunks.pop(0)

        with mock.patch(
            "bench.operator.opctl.socket.socket", return_value=Reply()
        ):
            self.assertEqual(
                send_command("/tmp/operator.sock", "hello"), "machine ok"
            )


class TestAgentAuthorityBoundary(unittest.TestCase):
    def test_only_positron_commands_cross_the_socket(self):
        self.assertIsNone(_policy_error("run 1 0x80300020 priv=S t0=0x80301000"))
        self.assertIsNone(_policy_error("peek 0x82000000 16"))
        self.assertIn("outside", _policy_error("build probe-repair") or "")
        self.assertIn("outside", _policy_error("reset") or "")
        self.assertIn("host file", _policy_error("peek @/etc/passwd 16") or "")

    def test_machine_hexdump_is_decoded_little_endian_without_trusting_text(self):
        text = """<<<UNTRUSTED-MACHINE-DATA nonce123>>>
source=peek addr=0x82000000 len=16
0000000082000000  01 00 00 00 00 00 00 00 88 77 66 55 44 33 22 11  |.........wfUD3".|
<<<END-UNTRUSTED-MACHINE-DATA nonce123>>>"""
        data = _parse_hexdump(text)
        self.assertEqual(int.from_bytes(data[:8], "little"), 1)
        self.assertEqual(int.from_bytes(data[8:16], "little"),
                         0x1122334455667788)

    def test_prompt_hides_the_supervisors_answer_key(self):
        mission = {
            "goal": {"hart": 1, "result_addr": "0x82000000",
                     "target_sum": "0x1234"},
            "scenario_hidden_from_model": "c1",
            "image": {
                "candidate_pointers": ["0xdeadbeef", "0xcafebabe"],
                "candidate_sums": ["0x1111", "0x1234"],
            },
        }
        prompt = _prompt(mission, [])
        self.assertIn("0x1234", prompt)
        self.assertNotIn("c1", prompt)
        self.assertNotIn("deadbeef", prompt)
        self.assertNotIn("cafebabe", prompt)


if __name__ == "__main__":
    unittest.main()
