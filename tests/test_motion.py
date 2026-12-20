"""Test the learned movement model independently of the lab and its schedule."""

import json
import platform
import shutil
import unittest
from dataclasses import replace

from bench.operator import pointing, reach
from harness.motion import Motion, Reach, Reading, Report, Unreachable, View


def sample():
    return Reading(
        40,
        Report((17, -1), ((8, 3), (2, 11)), (2, 0, 0)),
        View((17, -1), "white", "other panel"),
    )


class Movement(unittest.TestCase):
    def setUp(self):
        self.start = sample()
        # The first slot and the first reporting channel are unrelated.
        self.effects = (Motion(1, 8), Motion(0, 11))
        self.training = []
        prior = self.start
        for slot in (1, 0, 1, 0):
            prior = self.effects[slot].apply(prior)
            self.training.append((slot, prior))
        self.control = Reach.learn(self.start, self.training)
        self.x = self.control.current.report.position[0]

    def test_plan_combines_routes_on_a_new_goal(self):
        self.assertEqual(self.control.effects, self.effects)
        target = self.x + 27
        slots = []
        while forecast := self.control.issue(target, (1, 0)):
            slots.append(forecast.slot)
            self.assertLessEqual(forecast.expected.view.position[0], target)
            self.assertEqual(self.control.observe(forecast.expected), "verified")
        self.assertEqual(sorted(slots), [0, 0, 1])
        self.assertEqual(self.control.current.report.position[0], target)

    def test_disabled_actions_and_unreachable_points_are_not_approximated(self):
        for distance, allowed in ((8, [1]), (8, [False]), (1, [0, 1]), (11, [])):
            with self.assertRaises(Unreachable):
                self.control.issue(self.x + distance, allowed)
        self.assertIsNone(self.control.pending)
        self.assertIsNone(self.control.issue(self.x, ()))
        with self.assertRaises(ValueError):
            self.control.issue(self.x + 4097, [0])

    def test_accepts_only_repeatable_effects_on_a_single_attachment(self):
        last = self.training[-1][1]
        for modified in (
            replace(last, view=None),
            replace(last, sequence=last.sequence + 1),
            replace(last, report=replace(last.report, protected=(1, 0, 0))),
            replace(last, report=replace(last.report, counters=((5, 5), (2, 13)))),
            Motion(1, 12).apply(self.training[-2][1]),
        ):
            with self.assertRaises(ValueError):
                Reach.learn(self.start, [*self.training[:-1], (0, modified)])
        with self.assertRaises(ValueError):
            Reach.learn(self.start, self.training[:-1])

    def test_no_second_reservation_while_any_witness_is_missing(self):
        for absent in (
            {"view": None},
            {"report": None},
            {"view": None, "report": None},
        ):
            model = Reach(self.start, self.effects)
            forecast = model.issue(25, (0,))
            after = forecast.expected
            self.assertTrue(model.observe(replace(after, **absent)).startswith("need "))
            self.assertEqual(model.observe(after), "stale")
            with self.assertRaises(ValueError):
                model.issue(25, (0,))
            self.assertEqual(model.pending, forecast)
            self.assertEqual(model.observe(replace(after, sequence=42)), "verified")

    def test_change_on_one_channel_cannot_be_retracted_by_unmoved_pair(self):
        model = Reach(self.start, self.effects)
        after = model.issue(25, (0,)).expected
        self.assertEqual(model.observe(replace(after, report=None)), "need report")
        self.assertEqual(
            model.observe(replace(self.start, sequence=42), settled=True), "conflict"
        )
        self.assertEqual(model.observe(replace(after, sequence=43)), "conflict")
        self.assertIsNotNone(model.pending)

    def test_wait_then_settle_or_defer(self):
        for delayed in (True, False):
            model = Reach(self.start, self.effects)
            step = model.issue(105, (0, 1))
            self.assertEqual(step.slot, 1)
            self.assertEqual(model.observe(replace(self.start, sequence=41)), "wait")
            later = step.expected if delayed else self.start
            self.assertEqual(
                model.observe(replace(later, sequence=42), settled=True),
                "verified" if delayed else "no motion",
            )
            self.assertEqual(model.issue(105, (0, 1)).slot, 1 if delayed else 0)

    def test_a_visible_cursor_alone_cannot_tell_which_route_moved_it(self):
        model = Reach(self.start, self.effects)
        forecast = model.issue(25, (0,))
        other = Motion(0, 8).apply(self.start)
        self.assertEqual(other.view, forecast.expected.view)
        self.assertEqual(other.report.position, forecast.expected.report.position)
        self.assertNotEqual(other.report.counters, forecast.expected.report.counters)
        self.assertEqual(model.observe(other), "conflict")
        with self.assertRaises(ValueError):
            model.issue(25, (0, 1))

    def test_disappearing_cursor_is_different_from_unobserved_view(self):
        forecast = self.control.issue(self.x + 8, (0,))
        after = forecast.expected
        hidden = replace(after.view, ink="absent", position=None)
        self.assertEqual(self.control.observe(replace(after, view=hidden)), "conflict")
        self.assertIsNotNone(self.control.pending)

    def test_invalid_or_missing_sequences(self):
        for count in (-1, False, 1.5):
            with self.assertRaises(ValueError):
                replace(self.start, sequence=count)
        forecast = self.control.issue(self.x + 8, (0,))
        after = forecast.expected
        self.assertEqual(
            self.control.observe(replace(after, sequence=after.sequence + 1)), "gap"
        )
        self.assertEqual(self.control.observe(after), "conflict")

    def test_the_original_trace_supplies_both_bindings(self):
        rows = json.loads(
            (pointing.ARCHIVE.parents[1] / "pointing-v1/trace.json").read_bytes()
        )["windows"]

        def read(row):
            link, view = row["link"], row["view"]
            return Reading(
                row["seq"],
                Report(
                    tuple(link["offset"]),
                    (tuple(link["touchpad"]), tuple(link["mouse"])),
                    tuple(link["selection"]),
                ),
                View(tuple(view["offset"]), view["ink"], view["panel"]),
            )

        model = Reach.learn(
            read(rows[0]), [(i // 2, read(r)) for i, r in enumerate(rows[1:5])]
        )
        self.assertEqual(model.effects, (Motion(1, 9), Motion(0, 9)))


class Evidence(unittest.TestCase):
    def test_measured_comparisons(self):
        data = json.loads(reach.ARCHIVE.read_bytes())
        self.assertEqual(len(data["trials"]), 96)
        self.assertEqual(reach.encode(data), reach.ARCHIVE.read_text())
        scores = reach.score(data)
        self.assertEqual(scores["learned"], scores["given"])
        self.assertEqual(
            scores["learned"],
            {
                "arrived": 48,
                "moves": 236,
                "delivered": 228,
                "waits": 48,
                "conflict": 32,
                "unresolved": 16,
                "overshoots": 0,
                "selection_changes": 0,
            },
        )
        self.assertEqual(scores["fastest only"]["arrived"], 40)
        self.assertEqual(scores["fastest only"]["unreachable"], 8)

    def test_incomplete_or_contradictory_record_is_rejected(self):
        for path, value in (
            (("result",), "conflict"),
            (("decisions", 0, 1), 99),
            (("rows", 5, 1, 1), 4),
            (("rows", 5, 7, 0), 1),
            (("rows", 5, 8, 0), 11),
            (("rows", 5, 6), 0),
            (("pending",), True),
        ):
            data = json.loads(reach.ARCHIVE.read_bytes())
            obj = data["trials"][0]
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                reach.score(data)
        data = json.loads(reach.ARCHIVE.read_bytes())
        data["trials"].pop()
        with self.assertRaises(ValueError):
            reach.score(data)

    @unittest.skipUnless(
        platform.machine() == "x86_64" and shutil.which("cc"),
        "native x86-64 compiler required",
    )
    def test_reproduce_all_live_choices(self):
        data = reach.collect()
        self.assertEqual(
            data["trials"], json.loads(reach.ARCHIVE.read_bytes())["trials"]
        )
