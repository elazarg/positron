"""Check a lost acknowledgement separately from the observable effect."""

import json
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from bench.operator import copy_handoff as trial
from harness.autonomy import Operator, View
from harness.workspace import Snapshot, Workspace
from tests.test_native_world import Memory


class Publication(unittest.TestCase):
    def setUp(self):
        self.world = Workspace()
        self.addCleanup(self.world.close)
        self.store = Memory()
        self.offer = self.world.attach("folder", self.store)
        self.unsettled = replace(self.offer, settled=False)

    def test_save_stays_pending_after_return_until_probe_has_settled(self):
        probe = self.store.probe
        with (
            patch.object(self.store, "probe", side_effect=[self.offer, self.unsettled]),
            self.assertRaisesRegex(RuntimeError, "can still finish"),
        ):
            self.world.save(b"sun")
        self.assertTrue(self.world.readback.returned)
        self.assertEqual(self.world.pending, Snapshot("folder", 1, b"sun"))
        self.assertEqual(self.world.readback.observation, "in progress")
        self.assertEqual(probe().head, 1)
        with self.assertRaisesRegex(ValueError, "revision 1"):
            self.world.save(b"moon")
        self.assertEqual(self.world.reconcile().data, b"sun")
        self.assertEqual(self.store.rows, [b"sun"])

    def test_uncertain_provider_cannot_receive_the_next_copy(self):
        with patch.object(self.store, "probe", return_value=self.unsettled):
            with self.assertRaisesRegex(ValueError, "can still finish"):
                self.world.save(b"sun")
            owner = Operator(self.world, "Editor")
            view = View(1, b"sun", "draft", False)
            frame = owner.request("Save it", view, "folder")
            owner.confirm(frame["request"], "draft", view)
            self.assertIsNone(owner.wake(view.draft))
            self.assertIsNone(self.world.pending)
            self.assertEqual(self.store.rows, [])

    def test_only_the_original_check_can_settle_the_private_prediction(self):
        self.world.hold(Snapshot("folder", 1, b"sun"), reopen=True)
        owner = Operator(self.world, "Editor")
        changed = owner.prediction()
        changed.update(revision=2, reopen=False)
        self.assertEqual(owner.prediction(), trial.PREDICTION)
        with self.assertRaisesRegex(ValueError, "fresh workspace"):
            self.world.reconcile()
        self.assertEqual(owner.prediction(), trial.PREDICTION)
        self.store.rows.extend([b"moon", b"sun"])
        with (
            patch.object(
                self.store,
                "probe",
                return_value=replace(self.store.probe(), reopen=True),
            ),
            self.assertRaisesRegex(ValueError, "Another version"),
        ):
            self.world.reconcile()
        self.assertEqual(self.world.readback.observation, "different")
        self.assertIsNone(owner.prediction())


class Handoff(unittest.TestCase):
    def setUp(self):
        self.report = json.loads(trial.ARCHIVE.read_text())

    def test_observable_outcomes_and_weaker_rules(self):
        scores = trial.verify(self.report)
        self.assertEqual(scores["workspace"]["correct"], 20)
        self.assertEqual(scores["return_only"]["unanswered"], 16)
        self.assertEqual(scores["newest_only"]["premature"], 6)
        self.assertEqual(scores["newest_only"]["wrong"], 6)

    def test_equal_bytes_do_not_distinguish_writers(self):
        for edited in (True, False):
            rows = {
                row["case"]: row
                for row in self.report["trials"]
                if row["edited"] == edited
            }
            a, b = rows["lost"], rows["identical"]
            self.assertNotEqual(a.pop("case"), b.pop("case"))
            self.assertNotEqual(a.pop("publishers"), b.pop("publishers"))
            self.assertEqual(a, b)

    def test_score_rejects_missing_cases_and_changed_observations(self):
        for mutate in (
            lambda r: r["trials"].pop(),
            lambda r: r["trials"][0]["prediction"].update(revision=True),
            lambda r: r["trials"][2]["checks"][0].update(returned=True),
            lambda r: r["trials"][4]["checks"][0].update(settled=True),
            lambda r: r["trials"][4]["checks"][0].update(conclusion="missing"),
            lambda r: r["trials"][5].update(can_reopen=True),
            lambda r: r["trials"][6].update(writes=2),
            lambda r: r["trials"][14]["display"].update(now="I wrote it"),
            lambda r: r["trials"][16].update(read_revisions=[2]),
            lambda r: r["trials"][18]["checks"][1]["files"].clear(),
            lambda r: r["scores"]["workspace"].update(correct=19),
        ):
            with self.subTest(mutate=mutate):
                damaged = deepcopy(self.report)
                mutate(damaged)
                with self.assertRaises(ValueError):
                    trial.verify(damaged)

    @unittest.skipUnless(sys.platform == "linux", "Linux folder")
    def test_reproduce_in_fresh_processes(self):
        self.assertTrue(trial.same(trial.run(), self.report))


if __name__ == "__main__":
    unittest.main()
