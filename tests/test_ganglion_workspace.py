"""One intention survives provider and decision worker changes."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.ganglion import Action, Worker
from harness.keep import Keep
from harness.workspace import Workspace
from tests.test_native_world import Memory


class Requests(unittest.TestCase):
    def setUp(self):
        self.world = Workspace()
        self.addCleanup(self.world.close)
        self.first, self.other = Memory(), Memory()
        self.world.attach("F", self.first)
        self.first.offline = True

    def test_resume_and_verify_lost_reply_across_two_replacements(self):
        job = Keep(self.world, b"A", ("F",))
        job.advance()
        self.assertEqual(job.status, "waiting")
        self.assertIsNone(self.world.pending)
        self.world.attach("G", self.other)
        job.replace(Worker())
        job.advance()
        self.assertEqual(self.other.rows, [])
        self.first.offline = False
        self.first.interrupt = True
        stale = job.propose()
        job.replace(Worker())
        self.assertFalse(job.apply(stale))
        self.assertEqual(self.first.rows, [])
        job.advance()
        self.assertEqual(job.status, "unknown")
        self.assertEqual(self.world.pending.data, b"A")
        self.first.offline = True
        job.advance()
        self.assertEqual(job.status, "unknown")
        job.replace(Worker())
        self.first.offline = False
        job.advance()
        self.assertEqual(job.result.data, b"A")
        self.assertEqual(job.status, "verified")
        self.assertEqual(self.first.rows, [b"A"])
        self.assertEqual(self.other.rows, [])
        self.assertIsNone(self.world.pending)

    def test_scope_is_fixed_and_original_instance_required(self):
        job = Keep(self.world, b"A", ("F",))
        self.world.detach("F")
        replacement = Memory()
        self.world.attach("F", replacement)
        job.advance()
        self.assertEqual(job.status, "waiting")
        self.assertIn("attachment changed", job.reason)
        self.assertEqual(replacement.rows, [])

    def test_choose_another_allowed_store_only_before_dispatch(self):
        self.world.attach("G", self.other)
        job = Keep(self.world, b"A", ("F", "G"))
        self.other.interrupt = True
        job.advance()
        self.assertEqual(job.status, "unknown")
        self.first.offline = False
        self.other.offline = True
        job.advance()
        self.assertEqual(job.status, "unknown")
        self.assertEqual(self.first.rows, [])
        self.other.offline = False
        self.assertEqual(job.advance().source, "G")
        self.assertEqual(self.other.rows, [b"A"])

    def test_already_matching_head_suffices_even_on_full_store(self):
        self.first.offline = False
        self.first.rows = [b"B", b"A"]
        self.world.attach("G", self.other)
        job = Keep(self.world, b"A", ("G", "F"))
        self.assertEqual(job.advance().revision, 2)
        self.assertEqual(self.other.rows, [])
        self.assertEqual(self.first.rows, [b"B", b"A"])

    def test_wait_without_spinning_or_overwriting_prior_intent(self):
        calls = []
        job = Keep(self.world, b"A", ("F",), record=calls.append)
        job.advance()
        self.assertEqual([c["operation"] for c in calls], ["wait"])
        with self.assertRaises(ValueError):
            Keep(self.world, b"B", ("F",))
        with self.assertRaises(ValueError):
            self.world.save(b"B")
        self.first.offline = False
        self.first.rows = [b"B", b"C"]
        job.advance()
        self.assertEqual(job.status, "waiting")
        self.assertEqual(self.first.rows, [b"B", b"C"])
        self.assertEqual(len(calls), 3)

    def test_recheck_capacity_before_dispatch_and_reject_cancelled_step(self):
        self.first.offline = False
        job = Keep(self.world, b"A", ("F",))
        pending = job.propose()
        self.first.rows = [b"B", b"C"]
        self.assertFalse(job.apply(pending))
        self.assertEqual(self.first.rows, [b"B", b"C"])
        self.first.rows = []
        step = job.propose()
        job.cancel()
        self.assertFalse(job.apply(step))
        job.advance()
        self.assertEqual(self.first.rows, [])
        self.assertIsNone(self.world.deferred)

    def test_stop_checks_keeps_unverified_effect_with_owner(self):
        self.first.offline = False
        self.first.interrupt = True
        job = Keep(self.world, b"A", ("F",))
        job.advance()
        with self.assertRaises(ValueError):
            self.world.reconcile()
        job.cancel()
        with self.assertRaises(ValueError):
            Keep(self.world, b"B", ("F",))
        self.assertEqual(self.world.reconcile().data, b"A")
        self.assertEqual(self.first.rows, [b"A"])

    def test_absence_and_conflict_cannot_establish_success(self):
        self.first.offline = False
        self.first.interrupt = True
        for actual, status in [([], "missing"), ([b"B"], "conflict")]:
            with self.subTest(status=status):
                job = Keep(self.world, b"A", ("F",))
                job.advance()
                self.first.rows = actual
                job.advance()
                self.assertFalse(job.active)
                self.assertEqual(job.status, status)
                self.assertIsNone(job.result)

    def test_one_proposal_can_only_dispatch_once(self):
        self.first.offline = False
        job = Keep(self.world, b"A", ("F",))
        decision = job.propose()
        self.assertTrue(job.apply(decision))
        self.assertFalse(job.apply(decision))
        job.replace(Worker())
        self.assertEqual(job.advance().data, b"A")
        self.assertEqual(self.first.rows, [b"A"])

    def test_oversize_waits_and_request_freezes_mutable_input(self):
        data = bytearray(b"abcdef")
        self.first.offline = False
        job = Keep(self.world, data, ("F",))
        data.clear()
        job.advance()
        self.assertEqual(job.status, "waiting")
        self.assertEqual(job.data, b"abcdef")
        self.assertEqual(self.first.rows, [])

    def test_unreadable_head_cannot_starve_an_allowed_alternative(self):
        self.first.offline = False
        self.first.rows = [b"B"]
        self.world.attach("G", self.other)
        job = Keep(self.world, b"A", ("F", "G"))
        with patch.object(self.first, "read", side_effect=OSError):
            self.assertEqual(job.advance().source, "G")
        self.assertEqual(self.first.rows, [b"B"])
        self.assertEqual(self.other.rows, [b"A"])

    def test_owner_checks_worker_proposals(self):
        job = Keep(self.world, b"A", ("F",))
        with (
            patch.object(
                job.worker,
                "choose",
                return_value=Action("append", "F", "draft", "attempt/F"),
            ),
            self.assertRaisesRegex(ValueError, "unavailable operation"),
        ):
            job.advance()
        self.assertIsNone(self.world.pending)

    def test_shortest_route_competing_proofs_and_cycles(self):
        worker = Worker()
        first = Action("read", "1", "start", "end")
        second = Action("read", "2", "other", "end")
        slow = Action("probe", "1", "start", "middle")
        back = Action("cycle", "1", "middle", "start")
        finish = Action("check", "1", "middle", "end")
        offers = [slow, back, finish, first, second]
        self.assertIs(worker.choose("end", {"start", "other"}, offers), first)
        self.assertIs(worker.choose("end", {"start"}, offers[:3]), slow)
        self.assertIsNone(worker.choose("end", {"start"}, offers[:2]))
        self.assertIsNone(worker.choose("end", {"end"}, offers))

    @unittest.skipUnless(os.name == "posix", "Linux folder experiment")
    def test_replay_recorded_provider_changes(self):
        from bench.keep_workspace import compare

        path = Path(__file__).resolve().parents[1] / "bench/results/workspace/keep.json"
        rows = json.loads(path.read_text())["comparison"]
        self.assertEqual(len(rows), 6)
        for row in rows:
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(
                    compare(Path(tmp), row["arm"], len(row["allowed"]) == 2), row
                )
