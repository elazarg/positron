"""A worker can change during a question or an effect. The workspace remains."""

import json
import sys
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from harness.adviser import AdviserError
from harness.autonomy import Operator, View
from harness.counts import REPORT
from harness.workspace import Offer, Workspace
from harness.workspace_worker import Local, Process, choice, decide, separate

DRAFT = View(7, b"sun", "draft", True)


class Store:
    def __init__(self, limit=255):
        self.slots = []
        self.limit = limit
        self.available = True
        self.lose = False
        self.writes = 0

    def probe(self):
        if not self.available:
            return Offer(None, None, 0, "Offline")
        return Offer(len(self.slots), self.limit, 10 - len(self.slots), "Ready", True)

    def put(self, number, data):
        self.writes += 1
        if (
            not self.available
            or number != len(self.slots) + 1
            or len(data) > self.limit
        ):
            raise ValueError("Unavailable")
        self.slots.append(data)
        if self.lose:
            self.available = False
            raise TimeoutError

    def read(self, number):
        if not self.available:
            raise OSError
        return self.slots[number - 1]

    def close(self):
        pass


class Script:
    name = "Observer"

    def __init__(self):
        self.frames = []

    def respond(self, frame):
        self.frames.append(frame)
        return decide(frame)


class Continuity(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.store = Store()
        self.w.attach("folder", self.store)
        self.owner = Operator(self.w, "Hosted editor")

    def ask(self, view=DRAFT):
        return self.owner.request("save it", view, "folder")

    def bind(self, view=DRAFT, role="draft"):
        frame = self.ask(view)
        self.assertEqual(self.owner.answer(frame, decide(frame), view), role)
        return self.owner.confirm(frame["request"], role, view)

    def test_ambiguity_asks_without_publishing_and_keeps_the_answer(self):
        view = replace(DRAFT, selected=None)
        frame = self.ask(view)
        self.assertEqual(self.owner.answer(frame, decide(frame), view), "ask")
        self.assertEqual(self.store.writes, 0)
        self.owner.replace(separate())
        self.assertEqual(self.owner.words, "save it")
        self.assertEqual(self.owner.copy().state, "paused")
        self.owner.confirm(frame["request"], "counts", view)
        item = self.owner.wake(view.draft)
        self.assertEqual(item.product, REPORT)
        self.assertEqual(self.store.slots, [b"3 characters\n1 line\n"])
        self.assertEqual(self.owner.restart(view.draft).state, "blocked")
        self.assertFalse(self.owner.fallback)

    def test_count_turn_exposes_only_measurement_and_is_bounded(self):
        view = replace(DRAFT, draft="private\n€".encode())
        first = self.ask(view)
        reply = {"turn": first["turn"], "choice": "count"}
        self.assertEqual(self.owner.answer(first, reply, view), "observe")
        self.owner.replace(Local())
        second = self.owner.question()
        self.assertEqual(
            second["conversation"], [{"count": {"characters": 9, "lines": 2}}]
        )
        self.assertNotIn("private", json.dumps(second))
        self.assertNotIn("count", second["choices"])
        self.assertEqual(
            self.owner.answer(second, dict(reply, turn=second["turn"]), view),
            "unavailable",
        )
        self.assertEqual(self.store.writes, 0)

    def test_old_questions_and_late_answers_cannot_bind_even_identical_text(self):
        old = self.ask()
        self.owner.cancel()
        new = self.ask()
        with self.assertRaisesRegex(ValueError, "out of date"):
            self.owner.confirm(old["request"], "draft", DRAFT)
        self.assertEqual(self.owner.answer(old, decide(old), DRAFT), "stale")
        self.owner.replace(Local())
        self.assertEqual(self.owner.answer(new, decide(new), DRAFT), "stale")
        fresh = self.owner.question()
        self.assertEqual(self.owner.answer(fresh, decide(fresh), DRAFT), "draft")
        self.assertEqual(self.owner.answer(fresh, decide(fresh), DRAFT), "stale")
        self.assertEqual(self.store.writes, 0)

    def test_confirmations_do_not_cross_boot_even_with_same_identity(self):
        old = self.ask()
        new = Operator(self.w, self.owner.where, operator=self.owner.operator)
        current = new.request("save it", DRAFT, "folder")
        self.assertNotEqual(old["request"], current["request"])
        with self.assertRaisesRegex(ValueError, "out of date"):
            new.confirm(old["request"], "draft", DRAFT)
        self.assertEqual(new.answer(current, decide(current), DRAFT), "draft")
        self.assertEqual(self.store.writes, 0)

    def test_altering_the_detached_frame_cannot_introduce_a_new_choice(self):
        view = replace(DRAFT, counts_visible=False)
        frame = self.ask(view)
        frame["choices"].append("counts")
        reply = {"turn": frame["turn"], "choice": "counts"}
        self.assertEqual(self.owner.answer(frame, reply, view), "unavailable")
        self.assertEqual(self.store.writes, 0)

    def test_changing_selection_view_revision_or_attachment_discards_a_turn(self):
        for changed in (
            replace(DRAFT, selected="counts"),
            replace(DRAFT, draft=b"new"),
            replace(DRAFT, revision=9),
            replace(DRAFT, counts_visible=False),
        ):
            old = self.ask()
            self.assertEqual(self.owner.answer(old, decide(old), changed), "stale")
        old = self.ask()
        self.w.detach("folder")
        other = Store()
        self.w.attach("folder", other)
        self.assertEqual(self.owner.answer(old, decide(old), DRAFT), "stale")
        self.assertEqual((self.store.writes, other.writes), (0, 0))

    def test_selected_revision_is_the_only_write_even_after_worker_change(self):
        self.store.lose = True
        job = self.bind()
        self.assertIsNone(self.owner.wake(DRAFT.draft))
        proposal = job.propose()
        previous = self.w.pending
        self.assertEqual(self.owner.copy().state, "unknown")
        worker = Script()
        self.owner.replace(worker)
        self.assertFalse(job.apply(proposal))
        self.assertIsNone(self.owner.wake(b"sunrise"))
        self.assertIs(self.w.pending, previous)
        self.assertEqual(self.owner.restart(b"sunrise").state, "blocked")
        self.store.available = True
        self.assertEqual(self.owner.wake(b"sunrise"), previous)
        self.assertEqual(self.owner.copy().state, "passed")
        self.assertEqual(self.owner.restart(b"sunrise", recheck=True).state, "blocked")
        self.assertEqual(self.owner.restart(b"sun", recheck=True).state, "passed")
        self.assertEqual(self.store.writes, 1)
        self.assertEqual(self.store.slots, [b"sun"])
        self.assertIsNone(self.owner.wake(b"sunrise"))
        frame = worker.frames[0]
        self.assertEqual(frame["attempt"], 1)
        self.assertEqual(frame["worker"], 2)
        self.assertEqual(frame["recent"][-1]["worker"], 1)
        self.assertEqual([row["worker"] for row in self.owner.observations], [1, 2, 2])
        self.assertTrue(frame["draft_changed"])
        self.assertEqual(frame["words"], "save it")
        self.assertEqual(
            frame["conversation"][0], {"confirmed": "draft", "revision": 7}
        )
        self.assertEqual(frame["recent"][-1]["observed"], "unknown")
        self.assertNotIn("sun", json.dumps(worker.frames))
        self.assertEqual([a["operation"] for a in frame["offers"]], ["check"])
        self.store.lose = False
        self.owner.remember(self.w.save(b"sunrise"))
        self.assertEqual(self.owner.restart(b"sunrise", recheck=True).state, "passed")
        self.store.slots[-1] = b"different"
        self.assertEqual(self.owner.restart(b"sunrise", recheck=True).state, "unknown")

    def test_worker_generation_survives_rebinding_a_copy_job(self):
        self.owner.replace(Local())
        first = Script()
        self.owner.replace(first)
        self.bind()
        self.owner.wake(DRAFT.draft)
        self.assertEqual(first.frames[1]["recent"][-1]["worker"], 3)

        # The next job starts its own counter. The editor keeps its worker.
        self.store.lose = True
        newer = replace(DRAFT, revision=8, draft=b"moon")
        self.bind(newer)
        self.owner.wake(newer.draft)
        self.store.available = True
        next_worker = Script()
        self.owner.replace(next_worker)
        self.owner.wake(newer.draft)
        handoff = next_worker.frames[0]
        self.assertEqual(handoff["worker"], 4)
        self.assertEqual(
            [(r["operation"], r["worker"]) for r in handoff["recent"]],
            [("read", 3), ("append", 3)],
        )
        self.assertEqual(self.owner.observations[-1]["worker"], 4)
        self.assertEqual(self.store.slots, [b"sun", b"moon"])

    def test_moving_the_worker_does_not_move_the_attempt(self):
        self.store.lose = True
        worker = Script()
        self.owner.replace(worker)
        self.bind()
        self.owner.wake(b"sun")
        self.assertEqual(self.w.pending.revision, 1)
        with closing(Workspace()) as world:
            other = Store(4)
            world.attach("session", other)
            new = Operator(
                world, "Tab simulation", worker=worker, operator=self.owner.operator
            )
            other_frame = new.request("save it", DRAFT, "session")
            self.assertEqual(other_frame["operator"], worker.frames[0]["operator"])
            self.assertNotEqual(other_frame["boot"], worker.frames[0]["boot"])
            self.assertEqual(other_frame["offer"]["max_bytes"], 4)
            self.assertEqual(other_frame["destination"], "session")
            self.assertIsNone(other_frame["attempt"])
            self.assertEqual(
                new.answer(other_frame, worker.respond(other_frame), DRAFT), "draft"
            )
            self.assertEqual(other.writes, 0)
        self.assertEqual(self.owner.copy().state, "unknown")

    def test_worker_failure_never_resolves_words_but_bound_task_can_continue(self):
        self.owner.replace(Process((sys.executable, "-c", "print('{', end='')")))
        frame = self.ask()
        with self.assertRaises(AdviserError):
            self.owner.worker.respond(frame)
        self.assertEqual(self.owner.answer(frame, None, DRAFT), "unavailable")
        self.assertEqual(self.store.writes, 0)
        self.owner.confirm(frame["request"], "draft", DRAFT)
        self.assertEqual(self.owner.wake(b"sun").revision, 1)
        self.assertTrue(self.owner.fallback)
        self.assertEqual(self.store.writes, 1)

    def test_refuse_unoffered_roles_and_route_fields(self):
        view = replace(DRAFT, counts_visible=False)
        frame = self.ask(view)
        for invalid in ("counts", "append", False, {}, None):
            with self.assertRaises(AdviserError):
                choice(frame, {"choice": invalid, "turn": frame["turn"]})
        with self.assertRaises(ValueError):
            self.owner.confirm(frame["request"], "counts", view)
        with self.assertRaises(AdviserError):
            choice(frame, dict(decide(frame), destination="elsewhere"))
        self.assertEqual(self.store.writes, 0)

    def test_cancel_after_lost_reply_keeps_manual_check(self):
        self.store.lose = True
        self.bind()
        self.owner.wake(DRAFT.draft)
        self.owner.cancel()
        self.assertIsNone(self.owner.wake(b"sunrise"))
        self.assertEqual(self.owner.copy().state, "unknown")
        with self.assertRaises(ValueError):
            self.ask()
        self.store.available = True
        self.owner.remember(self.w.reconcile())
        self.assertEqual(self.owner.copy().state, "passed")
        self.assertEqual(self.store.writes, 1)
        self.assertEqual(self.owner.restart(b"sun", recheck=True).state, "passed")

    def test_check_bound_to_the_original_store_instance(self):
        self.bind()
        self.owner.wake(b"sun")
        self.w.detach("folder")
        clone = Store()
        clone.slots = self.store.slots.copy()
        self.w.attach("folder", clone)
        self.assertEqual(self.owner.restart(b"sun", recheck=True).state, "unknown")

    @unittest.skipUnless(sys.platform == "linux", "Linux recovery")
    def test_issued_copy_survives_loss_of_its_workspace(self):
        from harness.worlds.native.recovery import RecoveringWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            folder, journal = Path(tmp) / "folder", Path(tmp) / "journal"
            with closing(RecoveringWorkspace(folder, journal)) as w:
                self.owner = Operator(w, "Linux")
                self.bind()
                with patch.object(w.destination, "read", side_effect=TimeoutError):
                    self.assertIsNone(self.owner.wake(b"sunrise"))
                self.assertEqual(w.journal.current.slot, 1)
            with closing(RecoveringWorkspace(folder, journal)) as w:
                self.assertEqual(w.restored, b"sun")
                worker = Script()
                owner = Operator(w, "Linux", worker=worker)
                self.assertEqual(owner.copy().state, "unknown")
                with patch.object(w.destination, "put") as put:
                    self.assertEqual(owner.wake(w.restored).revision, 1)
                    put.assert_not_called()
                self.assertEqual(owner.copy().state, "passed")
                self.assertEqual(
                    worker.frames[0]["conversation"], [{"recovered": "draft"}]
                )
                self.assertEqual(worker.frames[0]["attempt"], 1)
                self.assertEqual(worker.frames[0]["words"], "")
                self.assertNotEqual(self.owner.boot, owner.boot)
                self.assertEqual(owner.restart(b"sun", recheck=True).state, "passed")
