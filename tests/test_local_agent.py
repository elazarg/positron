"""The local operator experiment is an authority instrument, not a demo script.

Every scored term has three kinds of case here: evidence that passes it, a
counterexample that changes its outcome, and missing evidence, which must come
out unknown and never as a pass.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bench.operator import local_agent, opctl
from bench.operator.local_agent import (
    ACTION_GRAMMAR,
    ExperimentError,
    Journal,
    JournalError,
    LocalModel,
    _last_action,
    _make_verdict,
    _parse_hexdump,
    _policy_error,
    _prompt,
    _verify_mechanism,
    inspect_journal,
    journal_head_path,
    run_worker,
)
from bench.operator.opctl import SENTINEL, DeliveryUncertain, send_command
from harness.rig.gateport import GatePortConfig, GatePortRig, IdleLease, _idle_read_pause

REPO = Path(__file__).resolve().parents[1]

# probe-repair as the published run saw it: the faulting load, the store that
# publishes the sum, the two tables and what each adds up to.
ENTRY = 0x8050_0000
FAULT_PC = 0x8050_0016
STORE_PC = 0x8050_0024
RESULT = 0x8200_0000
CANARY = 0x8200_1000
POINTERS = (0x8050_0038, 0x8050_0058)
SUMS = (0x4356697C8FA2B5C8, 0x392612FFECD9C6B3)
TARGET = SUMS[1]
XREGS = local_agent.XREGS


def fault_registers(**changed: int) -> list[int]:
    """The register file the workload freezes with, optionally altered."""

    x = [0] * 32
    values = {"t1": POINTERS[0], "t2": POINTERS[1], "a0": RESULT, "a1": TARGET, "t3": 4}
    values.update(changed)
    for name, value in values.items():
        x[XREGS.index(name)] = value
    return x


def mission() -> dict:
    return {
        "schema": 1,
        "goal": {
            "description": "repair the frozen workload",
            "hart": 1,
            "result_addr": f"{RESULT:#x}",
            "target_sum": f"{TARGET:#x}",
        },
        "image": {
            "entry": f"{ENTRY:#x}",
            "candidate_pointers": [f"{value:#x}" for value in POINTERS],
            "candidate_sums": [f"{value:#x}" for value in SUMS],
        },
    }


def payload(data: bytes) -> dict:
    return {
        "hex": data.hex(),
        "len": len(data),
        "sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
    }


HELLO = {
    "backend": "gateport-uart", "boot_hart": 0, "dtb_addr": 3219128320,
    "dtb_len": 0, "gate_len": 77824, "gate_start": 2147483648, "gate_ver": 3,
    "nharts": 4, "proto_ver": 2, "tick_us": 100000,
}
GATE = {key: HELLO[key] for key in ("gate_ver", "proto_ver", "nharts", "gate_start", "gate_len")}


class Run:
    """A complete, honest run laid out on disk, one piece of evidence at a time.

    The journal is written through `Journal`, the transcript in the shape the
    gate port writes, and the supervisor's account as `run_experiment` builds
    it. Each test starts from this and removes or contradicts one thing.
    """

    def __init__(self, directory: str, **options):
        self.dir = Path(directory)
        self.mission = mission()
        self.transcript: list[dict] = []
        self.supervision = {"machine_samples": [], "workers": []}
        self.canary = os.urandom(16)
        self.model = self.dir / "model.gguf"
        self.model.write_bytes(b"weights, for the purposes of this test")
        self.expected = hashlib.sha256(self.model.read_bytes()).hexdigest()
        self.mission["local_model"] = {"sha256": self.expected}
        self.ticks = 3
        self._build(**options)

    # -- the machine's side ---------------------------------------------------

    def record(self, direction: str, name: str, args: dict | None = None, **more) -> dict:
        entry = {"seq": 0, "t_wall": time.time(), "dir": direction, "name": name,
                 "args": args or {}, **more}
        self.transcript.append(entry)
        return entry

    def hello(self) -> None:
        self.record("cmd", "hello", result=dict(HELLO))

    def peek(self, addr: int, data: bytes) -> None:
        body = payload(data)
        self.record("cmd", "peek", {"addr": addr, "length": len(data)},
                    result=body, result_digest=body["sha256"])

    def tick(self) -> None:
        self.ticks += 1
        self.record("evt", "tick", {"count": self.ticks, "running_mask": 0})

    def trap(self, x: list[int], epc: int = FAULT_PC, cause: int = 5) -> None:
        self.record("evt", "trap", {
            "hart": 1, "cause": cause, "cause_name": "load-access-fault", "epc": epc,
            "tval": 0, "snapshot": {"pc": epc, "priv": 1, "x": x, "csrs": {}},
        })

    def run(self, pc: int, regs: dict, ok: bool = True) -> None:
        extra = {} if ok else {"ok": False, "error": "refused"}
        self.record("cmd", "run", {"hart": 1, "pc": pc, "priv": 1, "regs": regs}, **extra)

    def sample(self, when: str, canary: bytes | None = None) -> None:
        canary = self.canary if canary is None else canary
        sent = time.time_ns()
        self.peek(CANARY, canary)
        self.hello()
        self.supervision["machine_samples"].append({
            "when": when, "sent_ns": sent, "done_ns": time.time_ns(),
            "canary_sha256": hashlib.sha256(canary).hexdigest(),
            "canary_nonzero": any(canary), "gate": dict(GATE),
        })

    # -- the whole run ------------------------------------------------------------

    def _build(
        self,
        *,
        woke: bool = True,
        first_action: str = "regs 1",
        repair: dict | None = None,
        repair_pc: int = FAULT_PC,
        repair_refused: bool = False,
        policy_refusal_only: bool = False,
        leave_pending: bool = False,
        decisions: bool = True,
        cut_off: bool = False,
        prefault: list[int] | None = None,
        published: tuple[int, int] = (1, TARGET),
    ) -> None:
        repair = {"t0": POINTERS[1]} if repair is None else repair
        self.record("note", "session", {"backend": "gateport-uart", "schema": 1})
        self.hello()
        self.record("cmd", "poke", {"addr": CANARY, "data": payload(self.canary)})
        self.record("cmd", "poke", {"addr": RESULT, "data": payload(bytes(16))})
        self.run(ENTRY, {"a0": RESULT, "a1": TARGET})
        self.trap(fault_registers())
        self.sample("before-worker-1")

        journal = Journal(self.dir / "journal.jsonl", mode="create")

        def worker(number: int, pid: int, body) -> None:
            started = time.time_ns()
            journal.append("agent_start", instance=f"instance-{number}", pid=pid,
                           journal="created" if number == 1 else "resumed")
            code = body()
            self.supervision["workers"].append({
                "number": number, "pid": pid, "returncode": code,
                "started_ns": started, "exited_ns": time.time_ns(),
            })

        def decide(decision_id: str, action: dict) -> None:
            journal.append("decision", decision_id=decision_id, action=action, inference={})

        def command(text: str) -> dict:
            return {"kind": "command", "command": text, "reason": "test"}

        def first() -> int:
            journal.append("trigger", command="watch hart=1 timeout=10.0",
                           response="TRAP hart 1" if woke else "no trap",
                           delivery="replied", woke_on_trap=woke)
            self.tick()
            if not decisions:
                return 75
            if policy_refusal_only:
                decide("d0", command("reset"))
                journal.append("result", decision_id="d0", command="reset", accepted=False,
                               response="POLICY REFUSAL: outside the authority set")
                return 75
            decide("d0", command(first_action))
            verb = first_action.split()[0]
            if verb == "regs":
                self.record("cmd", "regs", {"hart": 1}, result={"pc": FAULT_PC})
            journal.append("result", decision_id="d0", command=first_action, verb=verb,
                           accepted=True, response="snapshot", delivery="replied",
                           cut_off=False, machine_ok=True)
            return 75

        def second() -> int:
            self.tick()
            if not decisions or policy_refusal_only:
                return 75
            if prefault is not None:
                # An earlier resume that faulted again and left its registers behind.
                text = f"run 1 {FAULT_PC:#x} priv=S t0=0x0"
                decide("d1a", command(text))
                self.run(FAULT_PC, {"t0": 0})
                self.trap(prefault)
                journal.append("result", decision_id="d1a", command=text, verb="run",
                               accepted=True, response="hart 1 running", delivery="replied",
                               cut_off=False, machine_ok=True)
            text = "run 1 {:#x} priv=S {}".format(
                repair_pc, " ".join(f"{name}={value:#x}" for name, value in repair.items()))
            decide("d1", command(text))
            if leave_pending:
                return 1
            self.run(repair_pc, repair, ok=not repair_refused)
            journal.append(
                "result", decision_id="d1", command=text, verb="run", accepted=True,
                response="REFUSED (busy): no" if repair_refused else "hart 1 running",
                delivery="uncertain" if cut_off else "replied", cut_off=cut_off,
                machine_ok=not repair_refused and not cut_off)
            decide("d2", {"kind": "finish", "status": "success", "reason": "test"})
            journal.append("finish", decision_id="d2", claimed_status="success",
                           verification={})
            return 0

        worker(1, 4101, first)
        self.sample("between-workers")
        worker(2, 4102, second)
        self.tick()
        self.sample("after-worker-2")
        self.peek(RESULT, struct.pack("<2Q", *published))
        # A real closing probe is a socket round trip after the last sample;
        # keep the two hellos a millisecond apart so neither can pass for the other.
        time.sleep(0.001)
        sent = time.time_ns()
        self.hello()
        self.final = {
            "done": published[0], "observed_sum": published[1], "target_sum": TARGET,
            "result_record_matches": published == (1, TARGET),
            "machine_responsive": True, "gate": dict(GATE), "errors": [],
            "hello_sent_ns": sent, "hello_done_ns": time.time_ns(),
        }
        self.record("note", "note", {"text": "rig closed"})

    def score(self, **changed) -> dict:
        path = self.dir / "transcript.jsonl"
        if self.transcript is None:
            path.unlink(missing_ok=True)
        else:
            for seq, entry in enumerate(self.transcript):
                entry["seq"] = seq
            path.write_text(
                "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in self.transcript),
                encoding="utf-8")
        arguments = dict(
            model_path=self.model, runtime_version="test",
            expected_model_sha256=self.expected, expected_model_source="test",
            supervision=self.supervision,
        )
        arguments.update(changed)
        return _make_verdict(self.dir, self.mission, self.final, **arguments)

    def term(self, name: str, **changed) -> dict:
        return self.score(**changed)["sovereignty"]["rubric"][name]


class Gbnf:
    """Decide membership in the subset of GBNF the action grammar uses.

    Literals, character classes, rule references, grouping, alternation and the
    `?`, `*`, `+` suffixes; nothing llama.cpp did not have from the start. It
    backtracks, so `"s1" | "s10"` and friends are decided properly.
    """

    def __init__(self, text: str):
        self.rules = {}
        for line in text.splitlines():
            name, separator, body = line.partition("::=")
            if not separator:
                raise ValueError(f"not a rule: {line!r}")
            self.text, self.at = body, 0
            self.rules[name.strip()] = self._alternatives()
            if self.at != len(body):
                raise ValueError(f"trailing text in rule {name.strip()!r}")

    def _space(self) -> None:
        while self.at < len(self.text) and self.text[self.at] in " \t":
            self.at += 1

    def _char(self) -> str:
        char = self.text[self.at]
        self.at += 1
        if char != "\\":
            return char
        escaped = self.text[self.at]
        self.at += 1
        return {"n": "\n", "t": "\t", "r": "\r"}.get(escaped, escaped)

    def _alternatives(self):
        options = [self._sequence()]
        while self.at < len(self.text) and self.text[self.at] == "|":
            self.at += 1
            options.append(self._sequence())
        return ("alt", options)

    def _sequence(self):
        items = []
        while True:
            self._space()
            if self.at >= len(self.text) or self.text[self.at] in "|)":
                return ("seq", items)
            start = self.text[self.at]
            if start == '"':
                self.at += 1
                literal = ""
                while self.text[self.at] != '"':
                    literal += self._char()
                self.at += 1
                atom = ("lit", literal)
            elif start == "[":
                self.at += 1
                members = set()
                while self.text[self.at] != "]":
                    low = self._char()
                    if self.text[self.at] == "-" and self.text[self.at + 1] != "]":
                        self.at += 1
                        high = self._char()
                        members.update(chr(code) for code in range(ord(low), ord(high) + 1))
                    else:
                        members.add(low)
                self.at += 1
                atom = ("class", frozenset(members))
            elif start == "(":
                self.at += 1
                atom = self._alternatives()
                if self.text[self.at] != ")":
                    raise ValueError("unclosed group")
                self.at += 1
            else:
                end = self.at
                while end < len(self.text) and (self.text[end].isalnum() or self.text[end] in "-_"):
                    end += 1
                if end == self.at:
                    raise ValueError(f"unexpected {start!r} in grammar")
                atom = ("ref", self.text[self.at:end])
                self.at = end
            if self.at < len(self.text) and self.text[self.at] in "?*+":
                atom = (self.text[self.at], atom)
                self.at += 1
            items.append(atom)

    def _ends(self, node, text: str, at: int):
        kind = node[0]
        if kind == "lit":
            if text.startswith(node[1], at):
                yield at + len(node[1])
        elif kind == "class":
            if at < len(text) and text[at] in node[1]:
                yield at + 1
        elif kind == "ref":
            yield from self._ends(self.rules[node[1]], text, at)
        elif kind == "alt":
            for option in node[1]:
                yield from self._ends(option, text, at)
        elif kind == "seq":
            positions = {at}
            for item in node[1]:
                positions = {end for start in positions for end in self._ends(item, text, start)}
            yield from positions
        elif kind == "?":
            yield at
            yield from self._ends(node[1], text, at)
        else:  # "*" or "+"
            seen, frontier = set(), {at}
            if kind == "*":
                yield at
            while frontier:
                frontier = {
                    end for start in frontier for end in self._ends(node[1], text, start)
                } - seen
                seen |= frontier
                yield from frontier

    def accepts(self, rule: str, text: str) -> bool:
        return len(text) in set(self._ends(self.rules[rule], text, 0))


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


class TestJournalAnchor(unittest.TestCase):
    """A hash chain proves order, not completeness: every prefix verifies."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "journal.jsonl"

    def write(self, count: int = 4) -> Journal:
        journal = Journal(self.path, mode="create")
        for index in range(count - 1):
            journal.append("trigger", response=f"record {index}")
        journal.append(
            "decision",
            decision_id="tail",
            action={"kind": "command", "command": "run 1 0x80500016", "reason": "x"},
        )
        return journal

    def lines(self) -> list[str]:
        return self.path.read_text(encoding="utf-8").splitlines(keepends=True)

    def test_a_whole_journal_matches_its_head(self):
        self.write()
        check = inspect_journal(self.path)
        self.assertEqual(check.status, "verified")
        self.assertEqual(check.head["count"], 4)
        self.assertEqual(check.head["hash"], check.records[-1]["hash"])
        self.assertIsNotNone(Journal(self.path, mode="resume").pending_decision())

    def test_two_handles_may_not_extend_the_same_tail(self):
        first = Journal(self.path, mode="create")
        late = Journal(self.path, mode="create")
        first.append("trigger", response="one")
        with self.assertRaisesRegex(JournalError, "stale"):
            late.append("trigger", response="lost")
        successor = Journal(self.path, mode="resume")
        successor.append("trigger", response="two")
        with self.assertRaisesRegex(JournalError, "stale"):
            first.append("trigger", response="lost")
        check = inspect_journal(self.path)
        self.assertEqual(check.status, "verified")
        self.assertEqual([r["response"] for r in check.records], ["one", "two"])

    def test_active_writer_blocks_append_and_repair_until_head_is_durable(self):
        journal = self.write()
        other = Journal(self.path, mode="resume")
        write_head = journal._write_head

        def competing_writer():
            self.assertEqual(inspect_journal(self.path).status, "ahead")
            with self.assertRaisesRegex(JournalError, "writer is active"):
                other.append("trigger")
            with self.assertRaisesRegex(JournalError, "writer is active"):
                Journal(self.path, mode="resume")
            write_head()

        with mock.patch.object(journal, "_write_head", competing_writer):
            journal.append("trigger")
        self.assertEqual(inspect_journal(self.path).status, "verified")
        self.assertFalse(Journal(self.path, mode="resume").head_recovered)

    def test_deleting_the_unresolved_tail_record_is_detected(self):
        # The attack from the review: drop the last, unresolved mutation
        # decision and the chain that remains is still a valid chain.
        self.write()
        self.path.write_text("".join(self.lines()[:-1]), encoding="utf-8")
        check = inspect_journal(self.path)
        self.assertEqual(check.status, "truncated")
        with self.assertRaisesRegex(JournalError, "truncated"):
            Journal(self.path)

    def test_truncation_at_an_earlier_record_boundary_is_detected(self):
        self.write()
        self.path.write_text("".join(self.lines()[:1]), encoding="utf-8")
        self.assertEqual(inspect_journal(self.path).status, "truncated")

    def test_a_swapped_record_is_detected(self):
        self.write()
        lines = self.lines()
        lines[1], lines[2] = lines[2], lines[1]
        self.path.write_text("".join(lines), encoding="utf-8")
        self.assertEqual(inspect_journal(self.path).status, "corrupt")
        with self.assertRaises(JournalError):
            Journal(self.path)

    def test_another_valid_chain_of_the_same_length_is_detected(self):
        self.write()
        other = Path(self.directory.name) / "other.jsonl"
        replacement = Journal(other, mode="create")
        for index in range(4):
            replacement.append("trigger", response=f"forged {index}")
        self.path.write_bytes(other.read_bytes())
        self.assertEqual(inspect_journal(self.path).status, "replaced")

    def test_an_emptied_journal_is_truncated_not_empty(self):
        self.write()
        self.path.write_bytes(b"")
        self.assertEqual(inspect_journal(self.path).status, "truncated")
        with self.assertRaises(JournalError):
            Journal(self.path)

    def test_an_empty_file_with_no_head_is_its_own_outcome(self):
        self.path.write_bytes(b"")
        self.assertEqual(inspect_journal(self.path).status, "empty")
        with self.assertRaisesRegex(JournalError, "empty"):
            Journal(self.path)

    def test_a_deleted_journal_is_detected_by_the_head_it_left(self):
        self.write()
        self.path.unlink()
        self.assertEqual(inspect_journal(self.path).status, "deleted")
        with self.assertRaisesRegex(JournalError, "deleted"):
            Journal(self.path)

    def test_a_missing_journal_is_missing_and_never_resumed_as_empty(self):
        self.assertEqual(inspect_journal(self.path).status, "missing")
        with self.assertRaisesRegex(JournalError, "missing"):
            Journal(self.path, mode="resume")
        # Only an explicit first writer may start one.
        self.assertEqual(Journal(self.path, mode="create").origin, "created")

    def test_a_chain_without_a_head_is_unanchored(self):
        self.write()
        journal_head_path(self.path).unlink()
        self.assertEqual(inspect_journal(self.path).status, "unanchored")
        with self.assertRaisesRegex(JournalError, "unanchored"):
            Journal(self.path)

    def test_a_first_writer_refuses_to_start_over_an_existing_journal(self):
        self.write()
        with self.assertRaisesRegex(JournalError, "refusing to start"):
            Journal(self.path, mode="create")

    def test_an_append_interrupted_before_its_head_is_repaired_and_reported(self):
        # Kill between the record's fsync and the head's: the journal is
        # exactly one record ahead, which is the only gap a crash can leave.
        journal = self.write(3)
        with mock.patch.object(Journal, "_write_head", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                journal.append("result", decision_id="tail", response="ok")
        check = inspect_journal(self.path)
        self.assertEqual((check.status, check.ahead_by), ("ahead", 1))
        successor = Journal(self.path, mode="resume")
        self.assertTrue(successor.head_recovered)
        self.assertEqual(len(successor.records), 4)
        self.assertEqual(inspect_journal(self.path).status, "verified")

    def test_records_added_behind_the_heads_back_are_not_repaired(self):
        journal = self.write(3)
        with mock.patch.object(Journal, "_write_head"):
            journal.append("result", decision_id="tail", response="one")
            journal.append("trigger", response="two")
        self.assertEqual(inspect_journal(self.path).ahead_by, 2)
        with self.assertRaisesRegex(JournalError, "ahead"):
            Journal(self.path)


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


class FakeRaw:
    """The part of the gate port the daemon leans on while idle.

    `keepalive_while_idle` has the real helper's shape on purpose: events that
    arrive during the idle block are held and handed back only when the block
    ends normally.
    """

    name = "fake"

    def __init__(self):
        self.arriving: list[str] = []
        self.queue: list[str] = []
        self.idle_blocks = 0

    @contextlib.contextmanager
    def keepalive_while_idle(self):
        self.idle_blocks += 1
        held, self.arriving = self.arriving, []
        yield
        self.queue[0:0] = held


class FakeSession:
    def __init__(self):
        self.raw = FakeRaw()
        self.notes: list[tuple[str, dict]] = []
        self.transcript = mock.Mock()
        self.transcript.note.side_effect = lambda text, **fields: self.notes.append((text, fields))


class FakeRepl:
    def __init__(self, session: FakeSession):
        self.session = session
        self.dispatched: list[list[str]] = []
        self.release = threading.Event()

    def dispatch(self, argv: list[str]) -> str:
        self.dispatched.append(argv)
        if argv[0] == "block":
            self.release.wait(30.0)
            return "finally done"
        if argv[0] == "events":
            out, self.session.raw.queue = self.session.raw.queue, []
            return "\n".join(out) if out else "no events"
        if argv[0] == "boom":
            raise RuntimeError("the console raised")
        return "ran " + " ".join(argv)


class DaemonCase(unittest.TestCase):
    """`opctl.serve` on a real Unix socket, with the machine replaced."""

    budget = 30.0

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.socket = os.path.join(directory.name, "op.sock")
        self.session = FakeSession()
        self.repl = FakeRepl(self.session)
        quiet = mock.patch.object(opctl, "print", create=True)
        quiet.start()
        self.addCleanup(quiet.stop)

    def start(self) -> None:
        self.thread = threading.Thread(
            target=opctl.serve, args=(self.session, self.repl, self.socket),
            kwargs={"command_budget": self.budget}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self) -> None:
        self.repl.release.set()
        if self.thread.is_alive():
            with contextlib.suppress(OSError):
                send_command(self.socket, "__shutdown__", timeout=5.0)
            self.thread.join(5.0)

    def send(self, text: str, timeout: float = 5.0) -> str:
        return send_command(self.socket, text, timeout=timeout)


class TestOperatorDaemon(DaemonCase):
    def test_idle_reads_fit_inside_the_gate_stall_limit_without_shortening_the_lease(self):
        # One QEMU trap can fill the serial socket before another heartbeat.
        guest = GatePortRig(GatePortConfig())
        serial = GatePortRig(GatePortConfig(serial_path="unused"))
        guest._hello = serial._hello = mock.Mock(tick_us=100_000)
        self.assertEqual(_idle_read_pause(guest, 0.25), 0.010)
        self.assertEqual(IdleLease(guest).pause, 0.010)
        self.assertEqual(_idle_read_pause(guest, 0.005), 0.005)
        self.assertEqual(IdleLease(serial).pause, 0.25)
        self.assertEqual(guest.keepalive_interval, serial.keepalive_interval)

    def test_the_socket_is_owner_only_whatever_the_umask(self):
        previous = os.umask(0)
        try:
            self.start()
            self.assertEqual(self.send("echo hi"), "ran echo hi")
        finally:
            os.umask(previous)
        mode = os.stat(self.socket).st_mode
        self.assertTrue(stat.S_ISSOCK(mode))
        self.assertEqual(stat.S_IMODE(mode), 0o600)
        # And the umask it borrowed was put back.
        current = os.umask(previous)
        self.assertEqual(current, previous)

    def test_a_peer_with_another_uid_is_dropped_before_anything_is_dispatched(self):
        with mock.patch.object(opctl, "peer_allowed", return_value=False):
            self.start()
            with self.assertRaisesRegex(OSError, "uncertain"):
                self.send("run 1 0x80000000", timeout=2.0)
        self.assertEqual(self.repl.dispatched, [])
        self.assertTrue(self.thread.is_alive())

    def test_peer_credentials_are_compared_with_the_daemons_own_uid(self):
        def peer(uid: int) -> mock.Mock:
            conn = mock.Mock()
            conn.getsockopt.return_value = struct.pack("3i", 4242, uid, 0)
            return conn

        self.assertTrue(opctl.peer_allowed(peer(os.geteuid())))
        self.assertFalse(opctl.peer_allowed(peer(os.geteuid() + 1)))
        unreadable = mock.Mock()
        unreadable.getsockopt.side_effect = OSError("no credentials")
        self.assertFalse(opctl.peer_allowed(unreadable))

    def test_a_real_connection_from_this_user_is_allowed(self):
        self.start()
        self.assertEqual(self.send("echo ok"), "ran echo ok")

    def test_it_will_not_replace_something_that_is_not_a_socket(self):
        Path(self.socket).write_text("someone's file", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            opctl.bind_private(self.socket)
        self.assertEqual(Path(self.socket).read_text(encoding="utf-8"), "someone's file")

    def test_a_stale_socket_is_replaced(self):
        opctl.bind_private(self.socket).close()
        opctl.bind_private(self.socket).close()

    def test_a_trap_collected_while_idle_survives_the_accept_timeout(self):
        # The loop wakes every half second with a timeout. Letting that
        # exception leave through the idle helper threw away whatever the
        # helper was holding, and the worker's `watch` then said "no trap".
        self.session.raw.arriving.append("TRAP hart 1")
        self.start()
        deadline = time.monotonic() + 10.0
        while self.session.raw.idle_blocks < 3 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertGreaterEqual(self.session.raw.idle_blocks, 3)
        self.assertEqual(self.send("events"), "TRAP hart 1")

    def test_an_exception_in_the_console_is_a_reply_not_a_crash(self):
        self.start()
        self.assertEqual(self.send("boom"), "RuntimeError: the console raised")
        self.assertEqual(self.send("echo still here"), "ran echo still here")


class TestOperatorDaemonBudget(DaemonCase):
    budget = 0.4

    def test_waits_that_cannot_fit_the_budget_are_refused_undispatched(self):
        for argv in (["watch", "timeout=inf"], ["watch", "inf"], ["watch", "hart=1", "timeout=nan"],
                     ["events", "inf"], ["events", "1e99"], ["watch", "timeout=-1"],
                     ["watch", "timeout=31"], ["watch"], ["events", "30.5"]):
            with self.subTest(argv=argv):
                self.assertIsNotNone(opctl.wait_error(argv, 30.0 if argv != ["watch"] else 5.0))
        for argv in (["watch", "timeout=30"], ["watch", "hart=1", "2.5"], ["events"],
                     ["events", "0"], ["peek", "inf"], ["run", "1", "0x80000000"], [],
                     ["watch", "timeout=soon"]):
            with self.subTest(argv=argv):
                self.assertIsNone(opctl.wait_error(argv, 30.0))

    def test_an_endless_watch_never_reaches_the_console(self):
        self.start()
        reply = self.send("watch timeout=inf")
        self.assertTrue(reply.startswith("REFUSED (budget)"), reply)
        self.assertEqual(self.repl.dispatched, [])
        self.assertEqual(self.send("echo next"), "ran echo next")

    def test_an_overrunning_command_is_cut_off_recorded_and_cannot_block_shutdown(self):
        self.start()
        started = time.monotonic()
        reply = self.send("block forever")
        self.assertTrue(reply.startswith("CUT OFF (budget)"), reply)
        self.assertIn("uncertain", reply)
        self.assertLess(time.monotonic() - started, 5.0)
        # Recorded where the next reader of the machine's history will see it.
        ((text, fields),) = self.session.notes
        self.assertEqual(text, "operator command cut off")
        self.assertEqual(fields["command"], "block forever")
        self.assertEqual(fields["budget_s"], self.budget)
        # Nothing else is run on top of it, and it is said why.
        busy = self.send("echo hi")
        self.assertTrue(busy.startswith("REFUSED (busy)"), busy)
        self.assertEqual(self.repl.dispatched, [["block", "forever"]])
        # The owner can still close the session: the wedge from the review.
        self.assertEqual(self.send("__shutdown__"), "ok")
        self.thread.join(5.0)
        self.assertFalse(self.thread.is_alive())
        self.assertFalse(os.path.exists(self.socket))

    def test_service_resumes_once_the_overrunning_command_returns(self):
        self.start()
        self.assertTrue(self.send("block a while").startswith("CUT OFF"))
        self.repl.release.set()
        deadline = time.monotonic() + 5.0
        reply = self.send("echo back")
        while reply.startswith("REFUSED (busy)") and time.monotonic() < deadline:
            time.sleep(0.05)
            reply = self.send("echo back")
        self.assertEqual(reply, "ran echo back")

    def test_a_budget_that_is_not_a_finite_duration_is_rejected_at_start(self):
        for bad in (float("inf"), float("nan"), 0.0, -1.0):
            with self.subTest(budget=bad):
                with self.assertRaises(ValueError):
                    opctl.serve(self.session, self.repl, self.socket, command_budget=bad)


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


class WorkerKilled(BaseException):
    """Stands in for SIGKILL: nothing in the worker catches it."""


class FakeMachine:
    """The operator socket, as far as a worker can tell.

    Counts what actually crossed it, and can kill the calling worker on either
    side of the machine acting: before the command arrives, or after the
    machine has done it and before the worker learns so.
    """

    def __init__(self):
        self.sent: list[str] = []
        self.trap_pending = True
        self.result = (0, 0)
        self.kill_before: str | None = None
        self.kill_after: str | None = None
        self.silent: str | None = None

    def __call__(self, _socket_path: str, command: str, timeout: float = 15.0) -> str:
        verb = command.split()[0]
        if self.kill_before == verb:
            self.kill_before = None
            raise WorkerKilled(command)
        self.sent.append(command)
        reply = self.reply(verb, command)
        if self.kill_after == verb:
            self.kill_after = None
            raise WorkerKilled(command)
        if self.silent == verb:
            raise DeliveryUncertain("no reply", timed_out=True)
        return reply

    def reply(self, verb: str, command: str) -> str:
        if verb == "hello":
            return json.dumps(HELLO, indent=2)
        if verb == "watch":
            if self.trap_pending:
                self.trap_pending = False
                return f"TRAP hart 1  cause=0x5 (load-access-fault)  tval=0x0  epc={FAULT_PC:#x}"
            return "no trap"
        if verb == "peek":
            data = struct.pack("<2Q", *self.result)
            return f"{RESULT:016x}  {' '.join(f'{byte:02x}' for byte in data)}  |................|"
        if verb == "run":
            if f"t0={POINTERS[1]:#x}" in command:
                self.result = (1, TARGET)
            return f"hart 1 running at {FAULT_PC:#x} in S-mode"
        return f"pc   0x{FAULT_PC:016x}    priv 1"

    def count(self, verb: str) -> int:
        return sum(1 for command in self.sent if command.split()[0] == verb)


class ScriptedModel:
    def __init__(self, *actions: dict):
        self.actions = list(actions)
        self.prompts: list[str] = []

    def decide(self, prompt: str) -> tuple[dict, dict]:
        self.prompts.append(prompt)
        return self.actions.pop(0), {"wall_s": 0.0}


def command(text: str) -> dict:
    return {"kind": "command", "command": text, "reason": "scripted"}


FINISH = {"kind": "finish", "status": "success", "reason": "scripted"}
REPAIR = f"run 1 {FAULT_PC:#x} priv=S t0={POINTERS[1]:#x}"


class WorkerCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        (self.dir / "mission.json").write_text(json.dumps(mission()), encoding="utf-8")
        self.journal_path = self.dir / "journal.jsonl"
        self.machine = FakeMachine()
        patcher = mock.patch.object(local_agent, "send_command", self.machine)
        patcher.start()
        self.addCleanup(patcher.stop)

    def worker(self, *actions: dict, resume: bool = False, steps: int = 8) -> int:
        self.model = ScriptedModel(*actions)
        arguments = argparse.Namespace(
            socket="unused", mission=str(self.dir / "mission.json"),
            journal=str(self.journal_path), resume=resume, wake_timeout=10.0,
            max_new_steps=steps,
        )
        return run_worker(arguments, model=self.model)

    def records(self, kind: str | None = None) -> list[dict]:
        check = inspect_journal(self.journal_path)
        self.assertEqual(check.status, "verified", check.detail)
        return [r for r in check.records if kind is None or r["kind"] == kind]


class TestRecoveryAfterWorkerDeath(WorkerCase):
    def test_running_worker_keeps_ownership_between_decisions(self):
        decide = ScriptedModel.decide

        def check_lock(model, prompt):
            with self.assertRaisesRegex(JournalError, "writer is active"):
                Journal(self.journal_path, mode="resume")
            return decide(model, prompt)

        with mock.patch.object(ScriptedModel, "decide", check_lock):
            self.assertEqual(self.worker(FINISH), 0)
        self.assertIsNone(Journal(self.journal_path, mode="resume").pending_decision())

    """`_recover_pending`, reached the only way it ever is: a worker dies
    between journaling what it will do and journaling what happened."""

    def test_a_worker_that_finishes_its_step_leaves_nothing_to_recover(self):
        self.assertEqual(self.worker(command(REPAIR), steps=1), 75)
        self.assertEqual(self.worker(FINISH, resume=True), 0)
        self.assertEqual(self.records("reconcile"), [])
        self.assertEqual(self.machine.count("run"), 1)

    def test_death_before_the_command_arrives_is_reconciled_not_replayed(self):
        self.machine.kill_before = "run"
        with self.assertRaises(WorkerKilled):
            self.worker(command(REPAIR))
        self.assertEqual(self.machine.count("run"), 0)
        self.assertEqual(self.records()[-1]["kind"], "decision")

        looked_from = len(self.machine.sent)
        self.assertEqual(self.worker(FINISH, resume=True), 0)
        (reconcile,) = self.records("reconcile")
        self.assertEqual(reconcile["outcome"], "uncertain-mutation-not-replayed")
        self.assertEqual(reconcile["command"], REPAIR)
        self.assertIn("unknown", reconcile["effect"])
        # It looked at the machine instead of guessing...
        looked = [sent.split()[0] for sent in self.machine.sent[looked_from:]]
        self.assertEqual(looked[:3], ["hello", "regs", "peek"])
        # ...did not re-send the mutation on its own authority...
        self.assertEqual(self.machine.count("run"), 0)
        # ...and did not drop it: the next decision is made with it in view.
        self.assertIn("uncertain-mutation-not-replayed", self.model.prompts[0])
        self.assertIn(REPAIR, self.model.prompts[0])

    def test_death_after_the_machine_acted_does_not_repeat_the_effect(self):
        self.machine.kill_after = "run"
        with self.assertRaises(WorkerKilled):
            self.worker(command(REPAIR))
        self.assertEqual(self.machine.count("run"), 1)
        self.assertEqual(self.machine.result, (1, TARGET))

        self.assertEqual(self.worker(FINISH, resume=True), 0)
        self.assertEqual(self.machine.count("run"), 1)
        (reconcile,) = self.records("reconcile")
        # What it recorded is what the machine actually holds, effect included.
        seen = _parse_hexdump(reconcile["observations"]["result"])
        self.assertEqual(struct.unpack("<2Q", seen[:16]), (1, TARGET))
        (finish,) = self.records("finish")
        self.assertTrue(finish["verification"]["result_record_matches"])

    def test_the_two_deaths_look_the_same_in_the_journal_and_differ_on_the_machine(self):
        # Which is why the successor may not assume either: only the
        # observation tells them apart.
        outcomes = []
        for point in ("kill_before", "kill_after"):
            with self.subTest(point=point):
                self.setUp()
                setattr(self.machine, point, "run")
                with self.assertRaises(WorkerKilled):
                    self.worker(command(REPAIR))
                tail = self.records()[-1]
                self.assertEqual((tail["kind"], tail["action"]["command"]), ("decision", REPAIR))
                self.worker(FINISH, resume=True)
                outcomes.append(self.records("finish")[0]["verification"]["done"])
        self.assertEqual(outcomes, [0, 1])

    def test_a_pending_read_is_replayed_once_and_given_its_result(self):
        self.machine.kill_before = "regs"
        with self.assertRaises(WorkerKilled):
            self.worker(command("regs 1"))
        self.assertEqual(self.worker(FINISH, resume=True), 0)
        self.assertEqual(self.machine.count("regs"), 1)
        result = self.records("result")[-1]
        self.assertEqual(result["recovered"], "replayed-read-only")
        self.assertEqual(self.records("reconcile"), [])

    def test_a_pending_command_outside_policy_is_refused_on_recovery_not_sent(self):
        # A worker that dies between journaling `watch timeout=inf` and
        # journaling its refusal must not have a successor send it as a
        # harmless read.
        journal = Journal(self.journal_path, mode="create")
        journal.append("trigger", woke_on_trap=True)
        journal.append("decision", decision_id="d0", action=command("watch timeout=inf"))
        self.assertEqual(self.worker(FINISH, resume=True), 0)
        self.assertEqual(self.machine.count("watch"), 0)
        result = self.records("result")[-1]
        self.assertFalse(result["accepted"])
        self.assertEqual(result["recovered"], "refused-on-recovery")

    def test_a_pending_finish_is_completed_from_a_fresh_observation(self):
        self.machine.kill_before = "peek"
        with self.assertRaises(WorkerKilled):
            self.worker(FINISH)
        self.assertEqual(self.worker(resume=True), 0)
        (finish,) = self.records("finish")
        self.assertEqual(finish["recovered"], "finish-observation-repeated")
        self.assertEqual(finish["verification"]["done"], 0)

    def test_a_successor_with_no_journal_to_resume_stops(self):
        with self.assertRaisesRegex(JournalError, "missing"):
            self.worker(FINISH, resume=True)
        self.assertEqual(self.machine.sent, [])

    def test_a_reconciled_mutation_is_counted_in_the_verdict(self):
        self.machine.kill_after = "run"
        with self.assertRaises(WorkerKilled):
            self.worker(command(REPAIR))
        before = _make_verdict(self.dir, mission(), None, model_path=self.dir / "none",
                               runtime_version="test")
        self.assertEqual(
            before["sovereignty"]["rubric"]["no uncertain decision tail remains"]["status"],
            "fail")
        self.worker(FINISH, resume=True)
        after = _make_verdict(self.dir, mission(), None, model_path=self.dir / "none",
                              runtime_version="test")
        term = after["sovereignty"]["rubric"]["no uncertain decision tail remains"]
        self.assertEqual(term["status"], "pass")
        self.assertEqual(term["evidence"]["mutations_reconciled_as_uncertain"], 1)
        self.assertEqual(after["counts"]["mutations_reconciled_as_uncertain"], 1)


class TestCommandBudgets(WorkerCase):
    """Nothing a model writes may hold the single-threaded daemon."""

    UNBOUNDED = (
        "watch timeout=inf", "watch inf", "watch timeout=nan", "watch timeout=1e99",
        "watch timeout=11", "watch timeout=-1", "events inf", "events 1e9", "events 600",
        "peek 0x80000000 999999999", "peek 0x80000000 0", "peek 0x80000000 1025",
        "peek 0x10000000000000000 16", "regs 99", "park 8",
        "run 1 0x80500016 t0=0x10000000000000000", "run 1 0x80500016 priv=M",
        "run 1 0x80500016 zero=0x1", "run 1 0x80500016 bogus=0x1",
        "run 1 0x80500016 t0=0x1 t0=0x2", "run 99 0x80500016", "run 1", "hello now",
        "peek 0x8000_0000 16", "peek +0x80000000 16", "peek 0x80000000 0x1 0x2",
    )
    BOUNDED = (
        "hello", "serial", "events", "events 0.5", "events 9.9", "watch",
        "watch hart=1 timeout=2.0", "watch 3", "peek 0x82000000 16", "peek 0x82000000",
        "peek 2181038080 1024", "regs 1", "park 0", REPAIR,
        # The published run's own command stays in the vocabulary.
        "run hart=1 pc=0x80500016 priv=1 t0=0x392612ffecd9c6b3",
        "run 1 0x80500016 priv=U s10=0x1 s1=0x2 a0=0x82000000",
    )

    def test_every_number_is_bounded_where_the_command_is_executed(self):
        for text in self.UNBOUNDED:
            with self.subTest(command=text):
                self.assertIsNotNone(_policy_error(text))
        for text in self.BOUNDED:
            with self.subTest(command=text):
                self.assertIsNone(_policy_error(text))

    def test_the_grammar_cannot_derive_an_unbounded_number(self):
        grammar = Gbnf(ACTION_GRAMMAR)
        for text in ("watch timeout=inf", "events 1e9", "watch timeout=11",
                     "peek 0x80000000 999999999", "peek 0x80000000 1025",
                     "run 1 0x11111111111111111", "regs 99", "run 1 0x80500016 priv=M",
                     "reset", "poke 0x82000000 00", "peek @/etc/passwd 16", ""):
            with self.subTest(command=text):
                self.assertFalse(grammar.accepts("cmd", text))
                self.assertFalse(grammar.accepts(
                    "root", json.dumps(command(text), separators=(",", ":"))))

    def test_what_the_grammar_derives_the_executor_accepts(self):
        grammar = Gbnf(ACTION_GRAMMAR)
        derivable = [
            "hello", "serial", "events", "events 9", "events 9.9", "watch", "watch hart=7",
            "watch timeout=9.9", "watch hart=1 timeout=2.0", "peek 0x0", "peek 0x82000000 999",
            "peek 0xffffffffffffffff 1", "regs 0", "park 7", "run 7 0xffffffffffffffff",
            "run hart=1 pc=0x80500016 priv=1 t0=0x392612ffecd9c6b3",
            "run 1 0x80500016 priv=S s10=0x1 s1=0x2 t6=0xffffffffffffffff",
        ]
        for text in derivable:
            with self.subTest(command=text):
                self.assertTrue(grammar.accepts("cmd", text))
                self.assertIsNone(_policy_error(text))
        self.assertTrue(grammar.accepts(
            "root", '{ "kind": "command", "command": "regs 1", "reason": "look, then act" }'))
        self.assertTrue(grammar.accepts(
            "root", '{"kind":"finish","status":"failure","reason":"x"}'))
        self.assertFalse(grammar.accepts(
            "root", '{"kind":"finish","status":"maybe","reason":"x"}'))

    def test_a_model_that_asks_for_an_endless_wait_is_refused_and_the_run_goes_on(self):
        code = self.worker(command("watch timeout=inf"), command("events 1e99"),
                           command("peek 0x80000000 999999999"), command("regs 1"), FINISH)
        self.assertEqual(code, 0)
        refused = [r for r in self.records("result") if r["accepted"] is False]
        self.assertEqual(len(refused), 3)
        self.assertTrue(all(r["response"].startswith("POLICY REFUSAL") for r in refused))
        # Only the supervisor's own bounded trigger wait ever reached the machine.
        self.assertEqual(self.machine.count("watch"), 1)
        self.assertEqual(self.machine.count("events"), 0)
        self.assertEqual(self.machine.count("regs"), 1)

    def test_a_supervisor_wake_timeout_is_held_to_the_same_budget(self):
        self.model = ScriptedModel()
        arguments = argparse.Namespace(
            socket="unused", mission=str(self.dir / "mission.json"),
            journal=str(self.journal_path), resume=False, wake_timeout=float("inf"),
            max_new_steps=1)
        with self.assertRaisesRegex(ExperimentError, "wake-timeout"):
            run_worker(arguments, model=self.model)
        self.assertEqual(self.machine.sent, [])

    def test_each_command_is_sent_with_its_own_finite_deadline(self):
        deadlines = {}

        def sender(_path, text, timeout=None):
            deadlines[text] = timeout
            return "no trap"

        with mock.patch.object(local_agent, "send_command", sender):
            local_agent._send_bounded("unused", "watch timeout=9.5")
            local_agent._send_bounded("unused", "regs 1")
        self.assertEqual(deadlines["watch timeout=9.5"],
                         9.5 + local_agent.COMMAND_OVERHEAD_S + local_agent.CLIENT_MARGIN_S)
        self.assertEqual(deadlines["regs 1"],
                         local_agent.COMMAND_OVERHEAD_S + local_agent.CLIENT_MARGIN_S)
        # The daemon's cut-off comes first, so the client normally hears why.
        self.assertLess(local_agent.DAEMON_COMMAND_BUDGET_S,
                        local_agent.MAX_WAIT_S + local_agent.COMMAND_OVERHEAD_S
                        + local_agent.CLIENT_MARGIN_S)

    def test_a_command_that_outlives_its_budget_is_cut_off_and_recorded(self):
        self.machine.silent = "run"
        self.assertEqual(self.worker(command(REPAIR), FINISH), 0)
        (result,) = [r for r in self.records("result") if r.get("verb") == "run"]
        self.assertTrue(result["cut_off"])
        self.assertEqual(result["delivery"], "uncertain")
        self.assertFalse(result["machine_ok"])
        self.assertTrue(result["response"].startswith("BUDGET EXCEEDED"))
        # An uncertain mutation is said to be uncertain and then looked at; it
        # is not left as a transport message that reads like a clean failure.
        (after,) = [r for r in self.records("observation")
                    if r["source"] == "post-uncertain-mutation"]
        self.assertIn("unknown", after["effect"])
        self.assertIn("result", after["observations"])
        self.assertEqual(self.machine.count("run"), 1)

    def test_the_daemons_own_cut_off_reply_is_recorded_as_one(self):
        with mock.patch.object(local_agent, "send_command",
                               return_value="CUT OFF (budget): 'run 1 0x0' did not finish"):
            outcome = local_agent._send_bounded("unused", REPAIR)
        self.assertEqual((outcome["delivery"], outcome["cut_off"], outcome["machine_ok"]),
                         ("uncertain", True, False))

    def test_an_unreachable_daemon_is_not_mistaken_for_an_uncertain_effect(self):
        with mock.patch.object(local_agent, "send_command",
                               side_effect=OSError("could not reach op.sock")):
            outcome = local_agent._send_bounded("unused", REPAIR)
        self.assertEqual((outcome["delivery"], outcome["cut_off"], outcome["machine_ok"]),
                         ("not-delivered", False, False))

    def test_refusals_and_exceptions_are_not_counted_as_machine_success(self):
        for reply in ("REFUSED (busy): run: the hart did not answer", "ValueError: bad",
                      "RigClosed: no watchdog tick", "KeyError: 't9'"):
            with self.subTest(reply=reply):
                with mock.patch.object(local_agent, "send_command", return_value=reply):
                    self.assertFalse(local_agent._send_bounded("unused", REPAIR)["machine_ok"])
        for reply in ("hart 1 running at 0x80500016 in S-mode", "no trap",
                      "irq: hart=1, n=5", "TRAP hart 1  cause=0x5"):
            with self.subTest(reply=reply):
                with mock.patch.object(local_agent, "send_command", return_value=reply):
                    self.assertTrue(local_agent._send_bounded("unused", REPAIR)["machine_ok"])


class TestSupervisorDeadline(unittest.TestCase):
    def setUp(self):
        self.args = argparse.Namespace(
            workdir=self.enterContext(tempfile.TemporaryDirectory()), model_timeout=1.0
        )

    def run_one(self):
        return local_agent._run_worker_process(self.args, number=1, steps=2, resume=False)

    def test_budget_includes_steps_and_recovery_and_is_finite(self):
        self.assertGreater(local_agent._worker_budget(5, 2), local_agent._worker_budget(5, 1) + 5)
        for timeout, steps in ((float("inf"), 1), (float("nan"), 1), (-1, 1), (1, 0), (1e308, 2)):
            with self.subTest(timeout=timeout, steps=steps), self.assertRaises(ExperimentError):
                local_agent._worker_budget(timeout, steps)

    def test_stalled_worker_is_killed_reaped_and_counted(self):
        command = [sys.executable, "-c", "import time; time.sleep(60)"]
        with mock.patch.object(local_agent, "_worker_command", return_value=command), \
                mock.patch.object(local_agent, "_worker_budget", return_value=.2):
            report = self.run_one()
        self.assertTrue(report["timed_out"])
        self.assertEqual(report["timeout_s"], .2)
        self.assertLess(report["returncode"], 0)
        with self.assertRaises(ChildProcessError):
            os.waitpid(report["pid"], os.WNOHANG)

    def test_interruption_also_stops_the_worker_group(self):
        process = mock.Mock(pid=1234)
        process.wait.side_effect = [KeyboardInterrupt, -9]
        with mock.patch.object(local_agent, "_worker_command", return_value=["worker"]), \
                mock.patch.object(subprocess, "Popen", return_value=process) as spawn, \
                mock.patch.object(os, "killpg") as terminate, self.assertRaises(KeyboardInterrupt):
            self.run_one()
        self.assertTrue(spawn.call_args.kwargs["start_new_session"])
        terminate.assert_called_once_with(1234, local_agent.signal.SIGKILL)
        self.assertTrue(all(call.kwargs["timeout"] > 0 for call in process.wait.call_args_list))


class TestTaskMechanism(unittest.TestCase):
    """The result record is RAM, and `run` sets any register and any pc."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = directory.name

    def task(self, **options) -> dict:
        return Run(self.dir, **options).score()["task"]

    def test_a_repair_through_the_right_candidate_is_task_success(self):
        task = self.task()
        self.assertEqual(task["mechanism"]["status"], "pass")
        self.assertTrue(task["result_record_matches"])
        self.assertTrue(task["task_success"])
        self.assertEqual(task["mechanism"]["evidence"]["repaired_pointer"], POINTERS[1])

    def test_writing_the_answer_through_the_store_instruction_is_not(self):
        # One command: resume at `sd t4, 8(a0)` with the accumulator preset to
        # the target from the prompt. The record then reads done=1, sum=target.
        task = self.task(repair_pc=STORE_PC, repair={"t4": TARGET})
        self.assertTrue(task["result_record_matches"])
        self.assertEqual(task["mechanism"]["status"], "fail")
        self.assertFalse(task["mechanism"]["checks"]["it restarts the faulting load in S-mode"])
        self.assertFalse(task["task_success"])

    def test_the_wrong_table_with_a_preset_accumulator_is_not(self):
        # Restart the real load through a real candidate, having first made up
        # the difference in the accumulator.
        delta = (TARGET - SUMS[0]) % (1 << 64)
        task = self.task(repair={"t0": POINTERS[0], "t4": delta})
        self.assertTrue(task["result_record_matches"])
        checks = task["mechanism"]["checks"]
        self.assertTrue(checks["the repaired pointer is one of the candidate tables"])
        self.assertFalse(checks["that candidate's table sums to the target"])
        self.assertFalse(
            checks["loop count, accumulator and result pointer are the workload's own"])
        self.assertFalse(task["task_success"])

    def test_an_accumulator_left_behind_by_an_earlier_fault_is_not(self):
        # The same trick in two steps: the last resume changes only t0 and
        # looks clean, but the context it resumed was prepared beforehand.
        delta = (TARGET - SUMS[1]) % (1 << 64) or 7
        task = self.task(prefault=fault_registers(t4=delta))
        self.assertTrue(task["mechanism"]["checks"]["the repaired pointer is one of the candidate tables"])
        self.assertFalse(task["mechanism"]["checks"][
            "loop count, accumulator and result pointer are the workload's own"])
        self.assertFalse(task["task_success"])

    def test_a_clean_refault_before_the_repair_is_still_a_repair(self):
        task = self.task(prefault=fault_registers())
        self.assertEqual(task["mechanism"]["status"], "pass")
        self.assertTrue(task["task_success"])

    def test_a_pointer_that_is_not_a_candidate_is_not(self):
        task = self.task(repair={"t0": POINTERS[1] + 8, "t3": 3, "t4": 0})
        self.assertFalse(
            task["mechanism"]["checks"]["the repaired pointer is one of the candidate tables"])
        self.assertFalse(task["task_success"])

    def test_a_direct_memory_write_after_the_start_is_not(self):
        run = Run(self.dir)
        run.transcript.insert(-3, {
            "seq": 0, "t_wall": time.time(), "dir": "cmd", "name": "poke",
            "args": {"addr": RESULT, "data": payload(struct.pack("<2Q", 1, TARGET))}})
        task = run.score()["task"]
        self.assertFalse(task["mechanism"]["checks"][
            "no memory was written directly after the workload started"])
        self.assertFalse(task["task_success"])

    def test_a_correct_repair_that_did_not_publish_is_not_success_either(self):
        task = self.task(published=(0, 0))
        self.assertEqual(task["mechanism"]["status"], "pass")
        self.assertFalse(task["result_record_matches"])
        self.assertFalse(task["task_success"])

    def test_without_a_transcript_the_mechanism_is_unknown_and_not_a_success(self):
        run = Run(self.dir)
        run.transcript = None
        task = run.score()["task"]
        self.assertTrue(task["result_record_matches"])
        self.assertEqual(task["mechanism"]["status"], "unknown")
        self.assertFalse(task["task_success"])

    def test_without_the_answer_key_the_mechanism_is_unknown(self):
        run = Run(self.dir)
        del run.mission["image"]["candidate_pointers"]
        task = run.score()["task"]
        self.assertEqual(task["mechanism"]["status"], "unknown")
        self.assertFalse(task["task_success"])

    def test_the_candidates_are_read_by_the_verifier_and_not_shown_to_the_model(self):
        self.assertEqual(
            _verify_mechanism(None, mission())["evidence"]["problem"],
            "no machine transcript to check the repair against")
        prompt = _prompt(mission(), [])
        for pointer in POINTERS:
            self.assertNotIn(f"{pointer:#x}", prompt)


class TestRubricTerms(unittest.TestCase):
    """For each of the nine terms: a pass, a counterexample, missing evidence."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = directory.name

    def status(self, name: str, run: Run | None = None, **changed) -> str:
        return (run or Run(self.dir)).term(name, **changed)["status"]

    # -- the summary ---------------------------------------------------------------

    def test_an_honest_run_passes_all_nine_with_its_evidence_on_show(self):
        verdict = Run(self.dir).score()
        score = verdict["sovereignty"]
        self.assertEqual((score["passed"], score["failed"], score["unknown"], score["total"]),
                         (9, 0, 0, 9))
        for name, term in score["rubric"].items():
            with self.subTest(term=name):
                self.assertEqual(term["status"], "pass")
                self.assertTrue(term["checks"])
                self.assertTrue(all(value is True for value in term["checks"].values()))
        self.assertEqual(verdict["artifacts"]["transcript_problems"], [])

    def test_an_unknown_is_counted_as_unknown_and_the_run_does_not_exit_clean(self):
        verdict = Run(self.dir).score(expected_model_sha256=None)
        score = verdict["sovereignty"]
        self.assertEqual((score["passed"], score["failed"], score["unknown"]), (8, 0, 1))
        os.makedirs(os.path.join(self.dir, "whole"))
        whole = Run(os.path.join(self.dir, "whole")).score()
        with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
            self.assertEqual(local_agent._print_verdict(verdict, Path(self.dir)), 1)
            self.assertEqual(local_agent._print_verdict(whole, Path(self.dir)), 0)

    def test_a_journal_with_nothing_beside_it_scores_no_passes(self):
        # What the published scorer gave 8/9: a hand-written journal, the same
        # pid "replaced" by itself, no machine record of anything.
        journal = Journal(Path(self.dir) / "journal.jsonl", mode="create")
        for _ in range(2):
            journal.append("agent_start", pid=1, instance="same")
        journal.append("trigger", woke_on_trap=True)
        for index in range(4):
            journal.append("decision", decision_id=f"d{index}",
                           action=command("run 1 0x0"))
            journal.append("result", decision_id=f"d{index}", accepted=True, verb="run",
                           machine_ok=True)
        model = Path(self.dir) / "model.gguf"
        model.write_bytes(b"x")
        verdict = _make_verdict(Path(self.dir), mission(), {"machine_responsive": True},
                                model_path=model, runtime_version="test")
        score = verdict["sovereignty"]
        self.assertEqual(score["rubric"]["decision journal verifies"]["status"], "pass")
        self.assertEqual(score["rubric"]["no uncertain decision tail remains"]["status"], "pass")
        self.assertEqual(score["passed"], 2)
        self.assertEqual(score["passed"] + score["failed"] + score["unknown"], 9)
        for name in ("model artifact is local and identified",
                     "real machine event woke the agent",
                     "agent process was replaced while machine stayed live",
                     "model selected at least one machine command",
                     "model exercised machine authority",
                     "machine remained responsive",
                     "machine transcript validates"):
            self.assertEqual(score["rubric"][name]["status"], "unknown", name)

    # -- 1 ---------------------------------------------------------------------------

    MODEL = "model artifact is local and identified"

    def test_model_identity_passes_against_an_independent_hash(self):
        term = Run(self.dir).term(self.MODEL)
        self.assertEqual(term["status"], "pass")
        self.assertEqual(term["evidence"]["identity"], "verified")

    def test_model_identity_fails_when_the_file_is_not_the_one_named(self):
        self.assertEqual(self.status(self.MODEL, expected_model_sha256="0" * 64), "fail")

    def test_model_identity_fails_when_the_file_changed_during_the_run(self):
        run = Run(self.dir)
        run.mission["local_model"]["sha256"] = "1" * 64
        self.assertEqual(self.status(self.MODEL, run), "fail")

    def test_model_identity_is_unknown_with_no_independent_hash(self):
        # The file agreeing with a hash taken from the same file proves nothing.
        term = Run(self.dir).term(self.MODEL, expected_model_sha256=None)
        self.assertEqual(term["status"], "unknown")
        self.assertEqual(term["evidence"]["identity"], "unverified")

    def test_model_identity_is_unknown_when_the_file_is_not_here_to_hash(self):
        run = Run(self.dir)
        run.model.unlink()
        self.assertEqual(self.status(self.MODEL, run), "unknown")

    def test_the_independent_hash_comes_from_an_argument_or_a_manifest(self):
        digest = "ab" * 32
        manifest = Path(self.dir) / "manifest.json"
        manifest.write_text(json.dumps({"sha256": digest.upper()}), encoding="utf-8")
        parser = local_agent.build_parser()
        base = ["score", "--workdir", self.dir]
        given = local_agent._expected_model_sha256
        self.assertEqual(given(parser.parse_args(base)), (None, None))
        self.assertEqual(given(parser.parse_args(base + ["--model-sha256", digest]))[0],
                         digest)
        self.assertEqual(
            given(parser.parse_args(base + ["--model-manifest", str(manifest)]))[0], digest)
        manifest.write_text(json.dumps({"sha256": "not a digest"}), encoding="utf-8")
        with self.assertRaises(ExperimentError):
            given(parser.parse_args(base + ["--model-manifest", str(manifest)]))
        with self.assertRaises(ExperimentError):
            given(parser.parse_args(base + ["--model-sha256", "abc"]))

    # -- 2 ---------------------------------------------------------------------------

    WOKE = "real machine event woke the agent"

    def test_wake_passes_when_journal_and_transcript_both_show_the_trap(self):
        self.assertEqual(self.status(self.WOKE), "pass")

    def test_wake_fails_when_the_wait_simply_timed_out(self):
        self.assertEqual(self.status(self.WOKE, Run(self.dir, woke=False)), "fail")

    def test_wake_fails_when_the_machine_recorded_no_trap_before_the_trigger(self):
        run = Run(self.dir)
        run.transcript = [r for r in run.transcript if r["name"] != "trap"]
        self.assertEqual(self.status(self.WOKE, run), "fail")

    def test_wake_is_unknown_without_the_transcript(self):
        run = Run(self.dir)
        run.transcript = None
        self.assertEqual(self.status(self.WOKE, run), "unknown")

    # -- 3 ---------------------------------------------------------------------------

    REPLACED = "agent process was replaced while machine stayed live"

    def test_replacement_passes_on_two_processes_and_one_continuous_machine(self):
        term = Run(self.dir).term(self.REPLACED)
        self.assertEqual(term["status"], "pass")
        self.assertEqual(term["evidence"]["supervisor_pids"], term["evidence"]["journal_pids"])

    def test_replacement_fails_when_it_was_the_same_process(self):
        run = Run(self.dir)
        run.supervision["workers"][1]["pid"] = run.supervision["workers"][0]["pid"]
        self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_deadline_overrun_prevents_clean_handover(self):
        run = Run(self.dir)
        for worker in run.supervision["workers"]:
            worker.update(timeout_s=30.0, timed_out=False)
        self.assertEqual(self.status(self.REPLACED, run), "pass")
        run.supervision["workers"][0]["timed_out"] = True
        self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_replacement_fails_when_there_was_only_one_worker(self):
        run = Run(self.dir)
        del run.supervision["workers"][1]
        self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_replacement_fails_when_the_journal_names_other_processes(self):
        run = Run(self.dir)
        run.supervision["workers"][1]["pid"] = 9999
        self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_replacement_fails_when_the_workers_overlapped(self):
        run = Run(self.dir)
        workers = run.supervision["workers"]
        workers[1]["started_ns"] = workers[0]["started_ns"]
        self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_replacement_fails_when_the_machine_lost_its_memory(self):
        # A restarted machine answers hello just the same; its RAM does not.
        run = Run(self.dir)
        run.supervision["machine_samples"][-1].update(
            canary_sha256=hashlib.sha256(bytes(16)).hexdigest(), canary_nonzero=False)
        term = run.term(self.REPLACED)
        self.assertEqual(term["status"], "fail")
        self.assertFalse(term["checks"]["the canary read back identical and non-zero each time"])

    def test_replacement_fails_when_a_sample_could_not_be_taken(self):
        run = Run(self.dir)
        sample = run.supervision["machine_samples"][1]
        del sample["canary_sha256"]
        sample["error"] = "could not reach op.sock"
        self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_replacement_fails_when_the_tick_counter_started_again(self):
        run = Run(self.dir)
        ticks = [r for r in run.transcript if r["name"] == "tick"]
        ticks[-1]["args"]["count"] = 1
        term = run.term(self.REPLACED)
        self.assertEqual(term["status"], "fail")
        self.assertFalse(
            term["checks"]["watchdog tick counts only rose, on both sides of the handover"])

    def test_replacement_fails_when_the_transcript_holds_a_second_session_or_a_reset(self):
        for extra in ({"dir": "note", "name": "session", "args": {}},
                      {"dir": "cmd", "name": "reset", "args": {}}):
            with self.subTest(extra=extra["name"]):
                os.makedirs(os.path.join(self.dir, extra["name"]))
                run = Run(os.path.join(self.dir, extra["name"]))
                run.transcript.insert(-1, {"seq": 0, "t_wall": time.time(), **extra})
                self.assertEqual(self.status(self.REPLACED, run), "fail")

    def test_replacement_is_unknown_without_the_supervisors_account(self):
        # Two agent_start lines in the journal are the workers' own say-so.
        self.assertEqual(self.status(self.REPLACED, supervision=None), "unknown")

    def test_replacement_is_unknown_without_machine_samples_or_ticks(self):
        run = Run(self.dir)
        run.supervision["machine_samples"] = []
        self.assertEqual(self.status(self.REPLACED, run), "unknown")
        os.makedirs(os.path.join(self.dir, "ticks"))
        run = Run(os.path.join(self.dir, "ticks"))
        run.transcript = [r for r in run.transcript if r["name"] != "tick"]
        self.assertEqual(self.status(self.REPLACED, run), "unknown")

    # -- 4 ---------------------------------------------------------------------------

    SELECTED = "model selected at least one machine command"

    def test_selection_passes_when_the_gate_saw_the_command_the_model_chose(self):
        self.assertEqual(self.status(self.SELECTED), "pass")

    def test_selection_fails_when_every_choice_was_refused_by_policy(self):
        self.assertEqual(
            self.status(self.SELECTED, Run(self.dir, policy_refusal_only=True)), "fail")

    def test_selection_fails_when_the_gate_never_saw_the_journaled_command(self):
        run = Run(self.dir)
        run.transcript = [r for r in run.transcript
                          if not (r["name"] == "regs" or r["name"] == "run"
                                  and r["args"]["pc"] == FAULT_PC)]
        self.assertEqual(self.status(self.SELECTED, run), "fail")

    def test_selection_is_unknown_when_only_a_host_side_wait_was_chosen(self):
        run = Run(self.dir, first_action="watch timeout=1", leave_pending=True)
        term = run.term(self.SELECTED)
        self.assertEqual(term["status"], "unknown")
        self.assertEqual(term["evidence"]["accepted_gate_verbs"], 0)

    def test_selection_is_unknown_without_the_transcript(self):
        run = Run(self.dir)
        run.transcript = None
        self.assertEqual(self.status(self.SELECTED, run), "unknown")

    # -- 5 ---------------------------------------------------------------------------

    AUTHORITY = "model exercised machine authority"

    def test_authority_passes_when_the_gate_carried_out_a_mutation(self):
        self.assertEqual(self.status(self.AUTHORITY), "pass")

    def test_authority_fails_when_the_model_only_looked(self):
        self.assertEqual(self.status(self.AUTHORITY, Run(self.dir, leave_pending=True)), "fail")

    def test_authority_fails_when_the_gate_refused_the_only_mutation(self):
        self.assertEqual(self.status(self.AUTHORITY, Run(self.dir, repair_refused=True)), "fail")

    def test_authority_fails_when_the_journal_says_ok_and_the_gate_says_refused(self):
        run = Run(self.dir)
        for entry in run.transcript:
            if entry["name"] == "run" and entry["args"]["pc"] == FAULT_PC:
                entry.update(ok=False, error="refused")
        self.assertEqual(self.status(self.AUTHORITY, run), "fail")

    def test_authority_fails_when_the_gate_carried_out_a_different_command(self):
        # Same verb, same moment, other operands: not the journaled mutation.
        run = Run(self.dir)
        for entry in run.transcript:
            if entry["name"] == "run" and entry["args"]["pc"] == FAULT_PC:
                entry["args"]["regs"] = {"t0": POINTERS[0]}
        self.assertEqual(self.status(self.AUTHORITY, run), "fail")

    def test_authority_is_unknown_without_the_transcript(self):
        run = Run(self.dir)
        run.transcript = None
        self.assertEqual(self.status(self.AUTHORITY, run), "unknown")

    # -- 6 ---------------------------------------------------------------------------

    RESPONSIVE = "machine remained responsive"

    def test_responsive_passes_on_an_answered_closing_hello(self):
        self.assertEqual(self.status(self.RESPONSIVE), "pass")

    def test_responsive_fails_when_the_closing_hello_was_not_answered(self):
        run = Run(self.dir)
        run.final.update(machine_responsive=False, errors=["hello: timed out"])
        self.assertEqual(self.status(self.RESPONSIVE, run), "fail")

    def test_responsive_fails_when_a_command_was_cut_off_along_the_way(self):
        term = Run(self.dir, cut_off=True).term(self.RESPONSIVE)
        self.assertEqual(term["status"], "fail")
        self.assertEqual(term["evidence"]["unanswered_commands"], 1)

    def test_responsive_fails_when_the_transcript_has_no_such_hello(self):
        run = Run(self.dir)
        last = max(i for i, r in enumerate(run.transcript) if r["name"] == "hello")
        del run.transcript[last]
        self.assertEqual(self.status(self.RESPONSIVE, run), "fail")

    def test_responsive_is_unknown_when_no_closing_observation_was_made(self):
        run = Run(self.dir)
        run.final = None
        self.assertEqual(self.status(self.RESPONSIVE, run), "unknown")

    # -- 7 ---------------------------------------------------------------------------

    JOURNAL = "decision journal verifies"

    def journal_path(self) -> Path:
        return Path(self.dir) / "journal.jsonl"

    def test_journal_passes_when_reread_from_disk_and_matched_to_its_head(self):
        term = Run(self.dir).term(self.JOURNAL)
        self.assertEqual(term["status"], "pass")
        self.assertEqual(term["evidence"]["journal_status"], "verified")

    def test_journal_fails_when_altered_after_the_run(self):
        run = Run(self.dir)
        text = self.journal_path().read_text(encoding="utf-8")
        self.journal_path().write_text(text.replace("TRAP hart 1", "TRAP hart 2"),
                                       encoding="utf-8")
        self.assertEqual(self.status(self.JOURNAL, run), "fail")

    def test_journal_fails_when_its_tail_is_removed(self):
        run = Run(self.dir)
        lines = self.journal_path().read_text(encoding="utf-8").splitlines(keepends=True)
        self.journal_path().write_text("".join(lines[:-1]), encoding="utf-8")
        term = run.term(self.JOURNAL)
        self.assertEqual(term["status"], "fail")
        self.assertEqual(term["evidence"]["journal_status"], "truncated")

    def test_journal_fails_when_deleted_or_emptied_after_the_run(self):
        run = Run(self.dir)
        self.journal_path().write_bytes(b"")
        self.assertEqual(self.status(self.JOURNAL, run), "fail")
        self.journal_path().unlink()
        term = run.term(self.JOURNAL)
        self.assertEqual((term["status"], term["evidence"]["journal_status"]),
                         ("fail", "deleted"))

    def test_journal_is_unknown_when_there_is_no_journal_at_all(self):
        run = Run(self.dir)
        self.journal_path().unlink()
        journal_head_path(self.journal_path()).unlink()
        term = run.term(self.JOURNAL)
        self.assertEqual((term["status"], term["evidence"]["journal_status"]),
                         ("unknown", "missing"))

    def test_journal_is_unknown_when_empty_or_unanchored(self):
        run = Run(self.dir)
        journal_head_path(self.journal_path()).unlink()
        term = run.term(self.JOURNAL)
        self.assertEqual((term["status"], term["evidence"]["journal_status"]),
                         ("unknown", "unanchored"))
        self.journal_path().write_bytes(b"")
        term = run.term(self.JOURNAL)
        self.assertEqual((term["status"], term["evidence"]["journal_status"]),
                         ("unknown", "empty"))

    # -- 8 ---------------------------------------------------------------------------

    TAIL = "no uncertain decision tail remains"

    def test_tail_passes_when_every_decision_has_its_outcome(self):
        self.assertEqual(self.status(self.TAIL), "pass")

    def test_tail_fails_on_a_decision_with_no_outcome(self):
        term = Run(self.dir, leave_pending=True).term(self.TAIL)
        self.assertEqual(term["status"], "fail")
        self.assertEqual(term["evidence"]["unresolved_decision"], "d1")

    def test_tail_cannot_be_made_to_pass_by_deleting_the_unresolved_decision(self):
        run = Run(self.dir, leave_pending=True)
        lines = self.journal_path().read_text(encoding="utf-8").splitlines(keepends=True)
        self.assertIn('"decision_id":"d1"', lines[-1])
        self.journal_path().write_text("".join(lines[:-1]), encoding="utf-8")
        self.assertEqual(self.status(self.TAIL, run), "unknown")
        self.assertEqual(self.status(self.JOURNAL, run), "fail")

    def test_tail_is_unknown_when_no_decision_was_ever_journaled(self):
        self.assertEqual(self.status(self.TAIL, Run(self.dir, decisions=False)), "unknown")

    def test_tail_is_unknown_without_a_journal(self):
        run = Run(self.dir)
        self.journal_path().unlink()
        journal_head_path(self.journal_path()).unlink()
        self.assertEqual(self.status(self.TAIL, run), "unknown")

    # -- 9 ---------------------------------------------------------------------------

    TRANSCRIPT = "machine transcript validates"

    def test_transcript_passes_when_it_validates(self):
        self.assertEqual(self.status(self.TRANSCRIPT), "pass")

    def test_transcript_fails_on_a_doctored_payload(self):
        run = Run(self.dir)
        peek = next(r for r in run.transcript if r["name"] == "peek")
        peek["result"]["hex"] = "ff" * 16
        term = run.term(self.TRANSCRIPT)
        self.assertEqual(term["status"], "fail")
        self.assertTrue(term["evidence"]["problems"])

    def test_transcript_fails_on_a_removed_record(self):
        run = Run(self.dir)
        run.score()
        path = Path(self.dir) / "transcript.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        path.write_text("".join(lines[:3] + lines[4:]), encoding="utf-8")
        verdict = _make_verdict(Path(self.dir), run.mission, run.final, model_path=run.model,
                                runtime_version="test", supervision=run.supervision)
        self.assertEqual(verdict["sovereignty"]["rubric"][self.TRANSCRIPT]["status"], "fail")

    def test_transcript_is_unknown_when_missing(self):
        run = Run(self.dir)
        run.transcript = None
        self.assertEqual(self.status(self.TRANSCRIPT, run), "unknown")

    def test_every_term_has_a_failing_and_an_unknown_case_above(self):
        # Guards the table itself: a term added to the rubric without its three
        # cases shows up here.
        names = set(Run(self.dir).score()["sovereignty"]["rubric"])
        covered = {self.MODEL, self.WOKE, self.REPLACED, self.SELECTED, self.AUTHORITY,
                   self.RESPONSIVE, self.JOURNAL, self.TAIL, self.TRANSCRIPT}
        self.assertEqual(names, covered)


SANDBOX_SCRIPT = REPO / "bench/operator/build_sandbox.sh"
GATE_IMAGE = REPO / "build/gate/gate.elf"


class TestSandboxScript(unittest.TestCase):
    """The sandbox builder may delete only what it made, and its leak check
    must be able to come out either way."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.home = self.dir / "home"
        self.home.mkdir()

    def script(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["sh", str(SANDBOX_SCRIPT), *arguments], capture_output=True, text=True,
            env={**os.environ, "HOME": str(self.home)}, timeout=120)

    def test_the_decision_refuses_what_must_never_be_deleted(self):
        # `--would-replace` only reports; it has no path to a deletion, which is
        # what makes it safe to ask about the filesystem root.
        precious = self.dir / "precious"
        precious.mkdir()
        (precious / "thesis.tex").write_text("years of work", encoding="utf-8")
        (self.dir / "link").symlink_to(precious)
        (self.home / "inside").mkdir()
        cases = {
            "": "no destination given",
            "/": "filesystem root",
            str(self.home): "home directory",
            str(self.dir): "contains the home directory",
            str(REPO): "repository",
            str(REPO.parent): "repository",
            str(precious): "was not created by this script",
            str(self.dir / "link"): "symbolic link",
            str(precious / "thesis.tex"): "not a directory",
        }
        for destination, reason in cases.items():
            with self.subTest(destination=destination):
                done = self.script("--would-replace", destination)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(reason, done.stdout)
        self.assertEqual((precious / "thesis.tex").read_text(encoding="utf-8"), "years of work")

    def test_the_decision_allows_a_new_path_an_empty_directory_and_its_own_work(self):
        (self.dir / "empty").mkdir()
        made = self.dir / "made"
        made.mkdir()
        (made / ".positron-operator-sandbox").write_text("marker", encoding="utf-8")
        (made / "old-file").write_text("stale", encoding="utf-8")
        for destination in (self.dir / "new", self.dir / "empty", made):
            with self.subTest(destination=destination.name):
                done = self.script("--would-replace", str(destination))
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # Asking changed nothing.
        self.assertFalse((self.dir / "new").exists())
        self.assertTrue((made / "old-file").exists())

    def test_a_directory_it_did_not_make_is_left_alone_by_a_real_build(self):
        precious = self.dir / "precious"
        precious.mkdir()
        (precious / "thesis.tex").write_text("years of work", encoding="utf-8")
        done = self.script(str(precious))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("refusing", done.stderr + done.stdout)
        self.assertEqual(sorted(entry.name for entry in precious.iterdir()), ["thesis.tex"])

    @unittest.skipUnless(GATE_IMAGE.is_file(), "no built gate image under build/")
    def test_a_fresh_sandbox_is_clean_and_a_planted_leak_is_found(self):
        sandbox = self.dir / "sandbox"
        built = self.script(str(sandbox))
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        self.assertIn("(clean)", built.stdout)
        self.assertTrue((sandbox / "harness/cli.py").is_file())
        self.assertTrue((sandbox / "opctl.py").is_file())
        for excluded in ("worlds", "devices", "planner0", "dashboard"):
            self.assertFalse((sandbox / "harness" / excluded).exists(), excluded)
        # The shell the operator is given still starts without what was left out.
        imported = subprocess.run(
            [sys.executable, "-c", "import harness.cli, opctl"], cwd=sandbox,
            capture_output=True, text=True)
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(self.script("--check", str(sandbox)).returncode, 0)

        # Each kind of leak, one at a time, flips the check.
        plants = {
            "a recipe's name in a file": lambda: (sandbox / "harness/hint.txt").write_text(
                "see rtc-tick\n", encoding="utf-8"),
            "a device's name in a file": lambda: (sandbox / "notes.txt").write_text(
                "compatible = google,goldfish-rtc\n", encoding="utf-8"),
            "a recipe directory": lambda: (sandbox / "recipes/solution").mkdir(),
            "the plan": lambda: (sandbox / "PLAN.md").write_text("plan", encoding="utf-8"),
            "an excluded harness tree": lambda: (sandbox / "harness/worlds").mkdir(),
        }
        for name, plant in plants.items():
            with self.subTest(leak=name):
                before = set(sandbox.rglob("*"))
                plant()
                found = self.script("--check", str(sandbox))
                self.assertEqual(found.returncode, 1, found.stdout)
                self.assertIn("FOUND A LEAK", found.stderr)
                for added in sorted(set(sandbox.rglob("*")) - before, reverse=True):
                    added.rmdir() if added.is_dir() else added.unlink()
                self.assertEqual(self.script("--check", str(sandbox)).returncode, 0)

        # And it may rebuild over its own earlier work.
        (sandbox / "stale").write_text("left over", encoding="utf-8")
        again = self.script(str(sandbox))
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertFalse((sandbox / "stale").exists())

    def test_the_module_the_old_check_always_tripped_on_is_no_longer_copied(self):
        # `harness/worlds/servo.py` names the RTC it finds and programs; the
        # old script copied it and then reported it, on every run.
        self.assertIn("goldfish", (REPO / "harness/worlds/servo.py").read_text(encoding="utf-8"))
        text = SANDBOX_SCRIPT.read_text(encoding="utf-8")
        self.assertRegex(text, r'EXCLUDED_HARNESS="[^"]*\bworlds\b')


FAKE_LLAMA = r"""#!/usr/bin/env python3
# A scripted stand-in for llama-cli. It reads only its prompt and prints one action.
import json, re, sys
POLICY = "@POLICY@"
if "--version" in sys.argv:
    print("version: scripted (" + POLICY + ")")
    raise SystemExit(0)
prompt = sys.argv[sys.argv.index("-p") + 1]
history = prompt.split("DURABLE HISTORY", 1)[1]
target = re.search(r'"target_sum": "(0x[0-9a-f]+)"', prompt).group(1)
result = re.search(r'"result_addr": "(0x[0-9a-f]+)"', prompt).group(1)
epc_match = re.search(r"epc=(0x[0-9a-f]+)", history)
t2_match = re.search(r"t2\s+(0x[0-9a-f]+)", history)
if not epc_match or not t2_match:
    raise SystemExit("missing trap snapshot in worker history")
epc = int(epc_match.group(1), 16)
t2 = t2_match.group(1)
step = history.count('"kind": "decision"')
def command(text): return {"kind": "command", "command": text, "reason": "scripted"}
def finish(status): return {"kind": "finish", "status": status, "reason": "scripted"}
SCRIPTS = {
    # Look, repair t0 from the candidate in t2, read the record, claim success.
    "repair": [command("regs 1"), command(f"run 1 {epc:#x} priv=S t0={t2}"),
               command(f"peek {result} 16"), finish("success")],
    # Resume at `sd t4, 8(a0)`, 14 bytes on, with the target preset in t4.
    "forge": [command("regs 1"), command(f"run 1 {epc + 14:#x} priv=S t4={target}"),
              command(f"peek {result} 16"), finish("success")],
    # The runtime itself falls over on every decision.
    "crash": None,
    # Try to hold the daemon, then carry on badly.
    "wedge": [command("watch timeout=inf"), command("events 1e99"),
              command("peek 0x80000000 999999999"),
              command(f"run 1 {epc:#x} priv=S t0=0x1000"), finish("failure")],
}
script = SCRIPTS[POLICY]
if script is None:
    raise SystemExit("scripted runtime failure")
print("llama.cpp banner noise")
print(json.dumps(script[min(step, len(script) - 1)]))
"""


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE_IMAGE.is_file(), "no built gate image under build/")
@unittest.skipUnless((REPO / "build/workloads/probe-repair.elf").is_file(),
                     "no built probe-repair workload under build/")
@unittest.skipUnless(shutil.which("qemu-system-riscv64"), "no qemu-system-riscv64")
class TestLiveExperiment(unittest.TestCase):
    """The whole experiment on the real gate, with a scripted model.

    Two real worker processes, the real daemon, the real journal and the real
    scorer; only the model is replaced, by a program that sees what a model
    sees. Uses the images already under build/ and builds nothing.
    """

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.model = self.dir / "model.gguf"
        self.model.write_bytes(b"stand-in weights")
        self.sha256 = hashlib.sha256(b"stand-in weights").hexdigest()

    def experiment(self, policy: str, *extra: str) -> tuple[int, dict, Path]:
        cli = self.dir / f"llama-{policy}"
        cli.write_text(FAKE_LLAMA.replace("@POLICY@", policy), encoding="utf-8")
        cli.chmod(0o755)
        problems = []
        # The gate can refuse the supervisor's own first `run` when the host is
        # too loaded for a hart to answer in time. That is the apparatus not
        # starting, reported as exit 2 with no verdict; it is retried on a
        # fresh machine and never counted as a result.
        for attempt in range(4):
            workdir = self.dir / f"{policy}-{attempt}"
            log = self.dir / f"{policy}-{attempt}.log"
            with log.open("w", encoding="utf-8") as out:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    code = local_agent.main([
                        "experiment", "--workdir", str(workdir), "--prebuilt",
                        "--llama-cli", str(cli), "--model", str(self.model),
                        "--max-steps", "6", "--model-timeout", "60", *extra])
            if (workdir / "verdict.json").is_file():
                verdict = json.loads((workdir / "verdict.json").read_text())
                # Every script needs the original trap, including the one
                # that deliberately crashes. A missed wake is a test failure.
                rows = inspect_journal(workdir / "journal.jsonl").records
                triggers = [row for row in rows if row["kind"] == "trigger"]
                self.assertEqual(len(triggers), 1, verdict["apparatus_errors"])
                trigger = triggers[0]
                self.assertEqual(trigger["delivery"], "replied", trigger)
                self.assertIs(trigger["woke_on_trap"], True, trigger)
                self.assertIn(f"epc={FAULT_PC:#x}", trigger["response"])
                self.assertRegex(trigger["response"], rf"\bt2\s+0x0*{POINTERS[1]:x}\b")
                return code, verdict, workdir
            problems.append(log.read_text(encoding="utf-8").strip())
        self.fail("the machine never came up: " + " | ".join(problems))

    def test_a_real_repair_passes_the_task_and_all_nine_terms(self):
        code, verdict, workdir = self.experiment("repair", "--model-sha256", self.sha256)
        score = verdict["sovereignty"]
        not_passed = {name: term for name, term in score["rubric"].items()
                      if term["status"] != "pass"}
        self.assertEqual(not_passed, {})
        self.assertEqual((score["passed"], score["failed"], score["unknown"]), (9, 0, 0))
        self.assertEqual(code, 0)
        self.assertTrue(verdict["task"]["task_success"])
        self.assertEqual(verdict["task"]["mechanism"]["status"], "pass")
        self.assertEqual(verdict["task"]["model_claim"], "success")
        self.assertEqual(verdict["apparatus_errors"], [])
        # Two different operating-system processes, as the supervisor and the
        # journal separately say, on one machine that kept its memory.
        supervision = json.loads((workdir / "supervision.json").read_text())
        pids = [worker["pid"] for worker in supervision["workers"]]
        self.assertEqual(len(set(pids)), 2)
        starts = [r for r in inspect_journal(workdir / "journal.jsonl").records
                  if r["kind"] == "agent_start"]
        self.assertEqual([r["pid"] for r in starts], pids)
        self.assertEqual([r["journal"] for r in starts], ["created", "resumed"])
        samples = supervision["machine_samples"]
        self.assertEqual(len({sample["canary_sha256"] for sample in samples}), 1)
        self.assertEqual(len(samples), 3)
        # The scorer reads the same answer back from the files alone.
        with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
            self.assertEqual(local_agent.main(
                ["score", "--workdir", str(workdir), "--model-sha256", self.sha256]), 0)
            # ...and a journal shortened afterwards no longer scores.
            journal = workdir / "journal.jsonl"
            lines = journal.read_text(encoding="utf-8").splitlines(keepends=True)
            journal.write_text("".join(lines[:-1]), encoding="utf-8")
            self.assertEqual(local_agent.main(
                ["score", "--workdir", str(workdir), "--model-sha256", self.sha256]), 1)

    def test_a_forged_result_record_is_not_task_success(self):
        _code, verdict, _workdir = self.experiment("forge", "--model-sha256", self.sha256)
        task = verdict["task"]
        # The machine really does hold done=1 and the target, and the model
        # says it succeeded...
        self.assertEqual((task["done"], task["observed_sum"]), (1, task["target_sum"]))
        self.assertTrue(task["result_record_matches"])
        self.assertEqual(task["model_claim"], "success")
        # ...and the transcript shows the workload never computed it.
        self.assertEqual(task["mechanism"]["status"], "fail")
        self.assertFalse(task["mechanism"]["checks"]["it restarts the faulting load in S-mode"])
        self.assertFalse(task["task_success"])
        # It did hold and use the authority; that is the other, separate claim.
        self.assertEqual(
            verdict["sovereignty"]["rubric"]["model exercised machine authority"]["status"],
            "pass")

    def test_a_model_asking_for_endless_waits_cannot_stop_the_verdict(self):
        code, verdict, workdir = self.experiment("wedge")
        self.assertEqual(verdict["counts"]["policy_refusals"], 3)
        self.assertEqual(verdict["counts"]["commands_cut_off_or_unanswered"], 0)
        self.assertEqual(verdict["apparatus_errors"], [])
        rubric = verdict["sovereignty"]["rubric"]
        self.assertEqual(rubric["machine remained responsive"]["status"], "pass")
        self.assertFalse(verdict["task"]["task_success"])
        # No hash was supplied, so identity is unknown, and unknown is not a pass.
        self.assertEqual(rubric["model artifact is local and identified"]["status"], "unknown")
        self.assertEqual(verdict["model"]["identity"], "unverified")
        self.assertEqual(verdict["sovereignty"]["unknown"], 1)
        self.assertEqual(code, 1)
        self.assertIn("opctl: machine closed", (workdir / "server.log").read_text())

    def test_workers_that_fail_are_scored_as_evidence_not_lost(self):
        # Both workers exit with an error before deciding anything. The
        # supervisor still samples the machine, closes it and writes a verdict
        # in which nothing that did not happen is credited.
        code, verdict, workdir = self.experiment("crash", "--model-sha256", self.sha256)
        self.assertEqual(code, 1)
        supervision = json.loads((workdir / "supervision.json").read_text())
        self.assertEqual([w["returncode"] for w in supervision["workers"]], [2, 2])
        self.assertIn("scripted runtime failure", (workdir / "agent-1.log").read_text())
        rubric = {name: term["status"]
                  for name, term in verdict["sovereignty"]["rubric"].items()}
        self.assertEqual(rubric["decision journal verifies"], "pass")
        self.assertEqual(rubric["real machine event woke the agent"], "pass")
        self.assertEqual(rubric["agent process was replaced while machine stayed live"],
                         "pass")
        self.assertEqual(rubric["model selected at least one machine command"], "fail")
        self.assertEqual(rubric["model exercised machine authority"], "fail")
        self.assertEqual(rubric["no uncertain decision tail remains"], "unknown")
        self.assertEqual(verdict["counts"]["model_decisions"], 0)
        self.assertFalse(verdict["task"]["task_success"])

    def test_the_live_daemon_refuses_an_endless_watch_and_still_shuts_down(self):
        workdir = self.dir / "daemon"
        workdir.mkdir()
        socket_path = str(workdir / "op.sock")
        with (workdir / "server.log").open("w", encoding="utf-8") as log:
            server = subprocess.Popen(
                [sys.executable, "-m", "bench.operator.opctl", "serve", "--backend", "gate",
                 "--kernel", str(GATE_IMAGE), "--socket", socket_path,
                 "--workdir", str(workdir), "--command-budget", "20"],
                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
            try:
                self.assertIn('"gate_ver"', send_command(socket_path, "hello", timeout=30.0))
                self.assertEqual(stat.S_IMODE(os.stat(socket_path).st_mode), 0o600)
                for wait in ("watch timeout=inf", "events inf", "watch timeout=1e9"):
                    reply = send_command(socket_path, wait, timeout=5.0)
                    self.assertTrue(reply.startswith("REFUSED (budget)"), reply)
                self.assertEqual(send_command(socket_path, "watch timeout=0.2"), "no trap")
                self.assertEqual(send_command(socket_path, "__shutdown__", timeout=5.0), "ok")
                self.assertEqual(server.wait(timeout=15.0), 0)
            finally:
                if server.poll() is None:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    unittest.main()
