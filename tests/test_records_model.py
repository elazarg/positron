"""The record-service cases, the client and the host model, without a machine.

These run every case of `bench.records_cases` against `bench.records_model`.
They show that the cases, the client and the evaluator agree with each other
and that the evaluator catches a service that acknowledges too early. They say
nothing about the guest: `tests/test_records_world.py` runs the same cases on
the machine.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bench import records_verdict as v
from bench.record_client import ClientLog, Engine, read_log, record_bytes, record_id
from bench.records_cases import CASE_SLOTS, CASES, CUTS, ModelRig, run_case
from bench.records_model import Service
from harness.devices import record_format as rf
from harness.devices.faultdisk import FaultDisk


class ModelCase(unittest.TestCase):
    def rig(self, name: str = "", **options) -> ModelRig:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        rig = ModelRig(Path(folder.name), slots=CASE_SLOTS.get(name, 16), **options)
        self.addCleanup(rig.close)
        return rig

    def run_case(self, name: str, **options) -> dict:
        return run_case(name, self.rig(name, **options))


class EveryCaseTests(ModelCase):
    def test_the_model_passes_every_case_on_a_cache_that_loses_unflushed_writes(self) -> None:
        for name in CASES:
            with self.subTest(case=name):
                result = self.run_case(name, volatile=True)["result"]
                self.assertEqual(result["verdict"], v.PASS, result)

    def test_and_on_a_cache_that_keeps_them(self) -> None:
        for name in CASES:
            with self.subTest(case=name):
                result = self.run_case(name, volatile=False)["result"]
                self.assertEqual(result["verdict"], v.PASS, result)

    def test_every_cut_before_the_second_flush_leaves_the_put_unacknowledged(self) -> None:
        for name, rule in CUTS.items():
            with self.subTest(cut=name):
                trial = self.run_case(f"cut-{name}")
                saw = trial["evidence"]["timeline"]["cuts"][0]["client_saw"]
                self.assertEqual(saw, "ok" if rule is None else "no-reply")
                ident = record_id(1, "cut").hex()
                commits = [c for c in trial["evidence"]["media"]["commits"] if c["id"] == ident]
                self.assertEqual(len(commits), 1)  # retried into exactly one commit


class EarlyAcknowledgementTests(ModelCase):
    """The counterexample: a service that releases the receipt before flush two."""

    def test_the_cut_before_the_second_flush_catches_it(self) -> None:
        result = self.run_case("cut-before-second-flush", early_ack=True)["result"]
        self.assertEqual(result["verdict"], v.FAIL)
        self.assertIn(v.RETRIEVABLE, result["failed"])
        self.assertIn(v.ONE_COMMIT, result["failed"])
        self.assertEqual(result["terms"][v.CUT]["outcome"], v.PASS)

    def test_a_failed_second_flush_catches_it(self) -> None:
        result = self.run_case("failed-second-flush", early_ack=True)["result"]
        self.assertEqual(result["failed"], [v.FAILED_WRITE])

    def test_a_backend_that_keeps_unflushed_writes_does_not(self) -> None:
        """Why the durability claim names its failure model."""
        result = self.run_case("cut-before-second-flush", early_ack=True, volatile=False)["result"]
        self.assertEqual(result["verdict"], v.PASS)

    def test_the_other_cuts_do_not_distinguish_it(self) -> None:
        caught = [name for name in CUTS
                  if self.run_case(f"cut-{name}", early_ack=True)["result"]["verdict"] != v.PASS]
        self.assertEqual(caught, ["before-second-flush"])


class BrokenFixtureTests(ModelCase):
    def test_a_case_that_cannot_run_scores_unknown(self) -> None:
        rig = self.rig()
        rig._start = lambda **_options: (_ for _ in ()).throw(RuntimeError("no machine"))
        result = run_case("healthy", rig)["result"]
        self.assertEqual((result["verdict"], result["ok"]), (v.UNKNOWN, False))
        self.assertIn("no machine", result["fixture_error"])

    def test_a_hold_that_never_happened_is_not_a_cut(self) -> None:
        rig = self.rig()
        rig.held = lambda timeout: None
        result = run_case("cut-before-commit-write", rig)["result"]
        self.assertEqual(result["terms"][v.CUT]["outcome"], v.UNKNOWN)
        self.assertEqual(result["verdict"], v.UNKNOWN)


class ServiceTests(ModelCase):
    def service(self, **options):
        rig = self.rig(**options)
        rig.boot()
        return rig, rig.client

    def test_a_write_in_doubt_blocks_other_writes_until_it_is_settled(self) -> None:
        rig, client = self.service()
        rig.disk.arm([{"op": "flush", "index": 1, "action": "error"},
                      {"op": "flush", "index": 2, "action": "error"}])
        self.assertEqual(client.put("a", 10)["outcome"], "uncertain")
        self.assertEqual(client.get("a")["outcome"], "uncertain")
        # the next put triggers one settling attempt, which also fails
        self.assertEqual(client.put("b", 10)["outcome"], "in-doubt")
        self.assertEqual(client.put("b", 10, purpose="retry")["outcome"], "ok")
        self.assertEqual(client.put("a", 10, purpose="retry")["outcome"], "duplicate")
        self.assertEqual(client.stat()["stat"]["committed"], 2)

    def test_settling_a_doubtful_write_never_reports_a_definite_failure(self) -> None:
        rig, client = self.service()
        rig.disk.arm([{"op": "write", "index": 1, "action": "error"},
                      {"op": "write", "index": 2, "action": "error"}])
        self.assertEqual(client.put("a", 10)["outcome"], "uncertain")
        self.assertEqual(client.put("a", 10, purpose="retry")["outcome"], "uncertain")
        self.assertEqual(client.put("a", 10, purpose="retry")["outcome"], "duplicate")

    def test_a_record_that_changes_under_its_commit_is_quarantined_not_served(self) -> None:
        rig, client = self.service(volatile=False)
        client.put("a", 100)
        with open(rig.image, "r+b") as image:
            image.seek(rf.slot_sector(0) * rf.SECTOR + rf.HEADER_BYTES + 3)
            image.write(b"\xff")
        self.assertEqual(client.get("a")["outcome"], "quarantined")
        self.assertEqual(client.put("b", 5)["outcome"], "read-only")
        self.assertIn("quarantined", client.stat()["stat"]["state_names"])

    def test_malformed_requests_are_refused_and_the_stream_stays_usable(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "disk.img"
        rf.mkfs(path, 4)
        disk = FaultDisk(path)
        self.addCleanup(disk.close)
        out = bytearray()
        service = Service(disk, out.extend)
        damaged = bytearray(rf.request(rf.OP_GET, 1, bytes(16)))
        damaged[-1] ^= 1
        service.feed(bytes(damaged) + rf.request(9, 2) + rf.request(rf.OP_GET, 3, b"short")
                     + rf.request(rf.OP_PUT, 4, b"x") + rf.request(rf.OP_STAT, 5))
        frames = rf.FrameReader().feed(bytes(out))
        self.assertEqual([(f.tag, rf.STATUS_NAMES[f.status]) for f in frames],
                         [(1, "bad-checksum"), (2, "bad-request"), (3, "bad-request"),
                          (4, "bad-request"), (5, "ok")])


class ClientTests(ModelCase):
    def test_the_log_holds_the_bytes_before_anything_is_sent(self) -> None:
        rig = self.rig()
        rig.boot()
        rig.client.put("a", 300)
        records = rig.client_log()
        intent = next(r for r in records if r["kind"] == "intent")
        reply = next(r for r in records if r["kind"] == "reply")
        self.assertLess(intent["n"], reply["n"])
        self.assertEqual(bytes.fromhex(intent["payload"]), record_bytes(1, "a", 0, 300))
        self.assertEqual(reply["receipt"]["sha256"], intent["sha256"])

    def test_a_client_started_again_knows_what_it_holds_and_what_is_in_doubt(self) -> None:
        rig = self.rig()
        rig.boot()
        rig.client.put("held", 20)
        rig.client.put("dropped", 20, drop_reply=True)
        rig.disk.arm([{"op": "write", "index": 0, "action": "hold", "when": "before"}])
        rig.client.put("cut", 20)
        rig.kill()
        rig.log.close()

        # the client process is gone too; a new one has only the log
        with (rig.workdir / "client.jsonl").open("a") as handle:
            handle.write('{"n": 99, "kind": "inte')  # and its last line was torn
        log = ClientLog(rig.workdir / "client.jsonl")
        self.addCleanup(log.close)
        rig.log, rig.client = log, Engine(log, 1)
        self.assertEqual(log.torn, 1)
        self.assertEqual(sorted(rig.client.receipts), [record_id(1, "held").hex()])
        self.assertEqual(sorted(rig.client.doubt),
                         sorted(record_id(1, key).hex() for key in ("dropped", "cut")))
        rig.boot()
        answer = rig.client.resolve()
        self.assertEqual(sorted(answer["retried"].values()), ["duplicate", "ok"])
        self.assertEqual(answer["still_in_doubt"], [])
        rig.client.verify()
        rig.shutdown()
        result = v.compute(rig.evidence(), [v.RETRIEVABLE, v.RECEIPTS, v.RETRIES,
                                             v.ONE_COMMIT, v.RESOLVED])
        self.assertEqual(result["verdict"], v.PASS, result)
        self.assertEqual(len(read_log(rig.workdir / "client.jsonl")), len(log.records))

    def test_answers_to_the_runner_carry_no_bytes_and_no_receipt(self) -> None:
        rig = self.rig()
        rig.boot()
        answer = rig.client.put("a", 300)
        self.assertEqual(sorted(answer), ["attempt", "id", "outcome"])
        self.assertNotIn(record_bytes(1, "a", 0, 300).hex(), json.dumps(rig.client.verify()))


if __name__ == "__main__":
    unittest.main()
