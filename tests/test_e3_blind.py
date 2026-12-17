"""Blind E3 contract. No model, emulator, network service or private files required."""

import io
import json
import os
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from bench.operator import e0_worker
from bench.operator import e3_blind as blind
from bench.operator.local_agent import Journal

MODEL = "sample-v1"
EFFORT = "greedy"
PROJECTION = {
    "schema": 1,
    "boot": "b-1234abcd",
    "cycle": 1,
    "worker_generation": 1,
    "observations": [
        {
            "age_ms": 12,
            "complete": True,
            "id": "mission",
            "interval_ms": None,
            "sample_count": None,
            "source": "owner",
            "values": {"experiment": "E3", "tests": {}},
        },
        {
            "age_ms": 0,
            "complete": True,
            "id": "world/1",
            "interval_ms": None,
            "sample_count": None,
            "source": "supervisor",
            "values": {
                "machine": {"state": "running"},
                "outstanding": [],
                "fenced": False,
                "revision": 1,
            },
        },
    ],
}
USAGE = {"input_tokens": 100, "output_tokens": 10, "cost_microusd": 0}
WAIT = {"op": "wait", "event": "any", "timeout_s": 1}


class ChannelTests(unittest.TestCase):
    def test_no_unreviewed_fields_on_the_wire(self):
        body = blind.request(PROJECTION, MODEL, EFFORT)
        self.assertEqual(set(body), {"turn", "model", "effort", "instructions", "projection", "tools"})
        self.assertEqual(body["tools"], [])
        self.assertEqual(body["projection"], PROJECTION)
        for field, value in (
            ("incident", "healthy"),
            ("observations.0.answer", "revert"),
            ("observations.1.source", "private-path"),
            ("observations.0.age_ms", {"answer": "keep"}),
            ("observations.1.values.machine.path", "/private"),
            ("observations.1.values.outstanding", [{"case": "answer"}]),
            ("observations.1.id", "oracle/3"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                projection = deepcopy(PROJECTION)
                cursor = projection
                *path, key = field.split(".")
                for part in path:
                    cursor = cursor[int(part) if part.isnumeric() else part]
                cursor[key] = value
                blind.request(projection, MODEL, EFFORT)

    def test_reply_bound_to_one_turn_and_scoped_to_worker_decisions(self):
        body = blind.request(PROJECTION, MODEL, EFFORT)
        answer = {"turn": body["turn"], "model": MODEL, "decision": WAIT, "usage": USAGE}

        def receive(reply):
            with patch.object(blind.socket, "socket") as factory:
                conn = factory.return_value.__enter__.return_value
                conn.makefile.return_value = io.BytesIO(reply)
                result = blind.exchange("test", body)
                conn.sendall.assert_called_once_with(blind.encoded(body) + b"\n")
                return result

        valid = blind.encoded(answer)
        self.assertEqual(receive(valid), (WAIT, USAGE))
        for invalid in (
            {"turn": blind.request(dict(PROJECTION, cycle=2), MODEL, EFFORT)["turn"]},
            {"model": "different"},
            {"tool": "read"},
            {"usage": dict(USAGE, input_tokens=True)},
            {"usage": dict(USAGE, cost_microusd=-1)},
            {"decision": dict(WAIT, boot="forged")},
            {"decision": dict(WAIT, timeout_s=100)},
            {"decision": dict(WAIT, case="secret")},
            {"decision": {"op": "nominate", "profile": "scripted"}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                receive(blind.encoded({**answer, **invalid}))
        for invalid in (valid + valid, b'{"usage":null,' + valid[1:], valid + b" " * 10000):
            with self.assertRaises(ValueError):
                receive(invalid)

    def test_worker_uses_adapter_without_disclosing_endpoint_in_command_or_outputs(self):
        with patch.dict(os.environ, {blind.SOCKET: "previous"}), blind.standin() as endpoint:
            with blind.profile(blind.SMOKE, blind.SMOKE, "scripted", endpoint):
                command = blind.e3.RUNTIME_PROFILES[blind.SMOKE]["command"]
                decision, result = e0_worker.run_command(command, PROJECTION, 5)
                self.assertEqual(decision, e0_worker.decide(PROJECTION))
                self.assertEqual(result["returncode"], 0)
                self.assertNotIn(endpoint, json.dumps(result))
            self.assertNotIn(blind.SMOKE, blind.e3.RUNTIME_PROFILES)
            self.assertEqual(os.environ[blind.SOCKET], "previous")


class AttributionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "workers/g1"
        self.path.mkdir(parents=True)
        self.journal = Journal(self.root / "journal.jsonl", mode="create")
        self.journal.append("worker_start", generation=1, policy=blind.MODEL, cause="mission start")
        self.journal.append(
            "observation",
            generation=1,
            boot=PROJECTION["boot"],
            request_id=1000001,
            sha256=blind.digest(blind.encoded({"observations": PROJECTION["observations"]})),
        )
        self.stdin = blind.digest(blind.encoded(PROJECTION))
        self.turn = blind.request(PROJECTION, MODEL, EFFORT)["turn"]
        (self.path / "projection-001.json").write_bytes(blind.encoded(PROJECTION))

    def report(self, **changes):
        result = {
            "stdin_sha256": self.stdin,
            "decision": WAIT,
            "returncode": 0,
            "stderr": json.dumps({"turn": self.turn, "usage": USAGE}),
            **changes,
        }
        (self.path / "decision-001.json").write_bytes(blind.encoded(result))
        return blind.attribution(self.root, blind.MODEL, MODEL, EFFORT)

    def test_usage_and_origin_need_matching_observation_input_answer_and_verified_journal(self):
        msg = dict(WAIT, id=1000002, boot=PROJECTION["boot"], worker_generation=1)
        self.journal.append(
            "request",
            generation=1,
            id=msg["id"],
            accepted=True,
            digest=blind.digest(blind.protocol.encode(msg)[:-1]),
        )
        row = self.report()
        self.assertEqual(row["source"], "declared-model")
        self.assertEqual(row["usage"], USAGE)
        for changes in (
            {"stdin_sha256": "incorrect"},
            {"stderr": "{}"},
            {"decision": dict(WAIT, timeout_s=2)},
        ):
            self.assertEqual(self.report(**changes)["source"], "unknown")
        (self.path / "projection-001.json").unlink()
        self.assertEqual(self.report()["source"], "unknown")
        (self.root / "journal.jsonl").write_text("broken")
        self.assertEqual(self.report()["source"], "unknown")

    def test_model_timeout_replacement_supervisor_timeout_and_scripted_fallback(self):
        row = self.report(error="no decision within 15 s", decision=None)
        self.assertEqual(row["source"], "incomplete")
        self.assertEqual(row["turns"], {"timeout": 1})
        self.assertIsNone(row["usage"]["cost_microusd"])
        self.journal.append(
            "worker_exit", generation=1, cause="killed by the supervisor after 20 s of silence"
        )
        self.journal.append("worker_start", generation=2, policy=blind.MODEL, cause="worker timeout")
        self.journal.append("worker_start", generation=3, policy="scripted", cause="worker crash")
        row = self.report(returncode=1, stderr="unavailable\n", decision=None)
        self.assertEqual(row["source"], "includes-scripted-fallback")
        self.assertEqual(row["supervisor_timeouts"], 1)
        self.assertEqual(row["scripted_fallback_generations"], [3])
        self.assertEqual(row["generations"], {1: blind.MODEL, 2: blind.MODEL, 3: "scripted"})
        self.assertEqual(row["turns"], {"unavailable": 1})

    def test_missing_terminal_answer_is_distinct_from_worker_failure_and_usage_is_unknown(self):
        self.journal.append("worker_exit", generation=1, cause="the run ended")
        report = blind.attribution(self.root, blind.MODEL, MODEL, EFFORT)
        self.assertEqual(report["turns"], {"end-in-flight": 1})
        self.assertEqual(report["source"], "incomplete")
        self.assertIsNone(report["usage"]["input_tokens"])
        self.assertEqual(self.report()["turns"], {"end-before-forward": 1})

    def test_log_reconciliation_counts_service_usage_even_for_interrupted_inference(self):
        self.report()
        plan = {"model": MODEL, "effort": EFFORT, "service": {"worker_sha256": "code"}}
        row = {
            "arm": blind.MODEL,
            "incident": "case",
            "repetition": 1,
            "attribution": {"generations": {1: blind.MODEL}},
        }
        trial = self.root / blind.e3.trial_folder("case", blind.MODEL, 1)
        trial.mkdir(parents=True)
        (self.root / "workers").rename(trial / "workers")
        audit = self.root / "audit.jsonl"
        event = {
            "turn": self.turn,
            "status": "sent",
            "usage": USAGE,
            "decision_sha256": blind.digest(blind.encoded(WAIT)),
        }

        def check(*entries):
            audit.write_text("".join(json.dumps(x) + "\n" for x in (plan["service"], *entries)))
            return blind.audit_status(self.root, plan, audit, [row])

        self.assertTrue(check(event)["matched"])
        self.assertFalse(check(event, event)["matched"])
        self.assertFalse(check(dict(event, decision_sha256="incorrect"))["matched"])
        (trial / "workers/g1/decision-001.json").unlink()
        self.assertEqual(check(event)["usage"], USAGE)
        self.assertEqual(check(dict(event, turn="different"))["missing"], 1)


class PlanTests(unittest.TestCase):
    def test_matched_blocks_and_no_held_out_development_or_smoke(self):
        schedule = blind.schedule()
        self.assertEqual(schedule, blind.schedule())
        self.assertEqual(len(schedule), 165)
        for n in range(1, 6):
            block = schedule[(n - 1) * 33 : n * 33]
            self.assertTrue(all(i["held_out"] and r == n for i, _, r in block))
            self.assertEqual(
                Counter(a for _, a, _ in block), {"fixed": 11, "controller": 11, blind.MODEL: 11}
            )
            self.assertEqual(len({(i["name"], a) for i, a, _ in block}), 33)
        with tempfile.TemporaryDirectory() as tmp, patch.object(blind.e3, "run_trial") as run:
            with self.assertRaises(ValueError):
                blind.development(Path(tmp) / "run", schedule[0][0]["name"])
            run.assert_not_called()

    def test_freeze_is_exclusive_and_batch_detects_changed_inputs_before_connecting(self):
        plan = {"model": MODEL, "effort": EFFORT, "hashes": {"workload": "before"}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(blind, "freeze", return_value=plan):
            path = Path(tmp) / "plan.json"
            args = ["freeze", MODEL, EFFORT, str(path), "--audit", "test"]
            self.assertEqual(blind.main(args), 0)
            with self.assertRaises(FileExistsError):
                blind.main(args)
            plan["hashes"]["workload"] = "after"
            with patch.object(blind, "endpoint") as endpoint, self.assertRaises(ValueError):
                blind.batch(Path(tmp) / "run", json.loads(path.read_text()), Path("test"))
            endpoint.assert_not_called()
