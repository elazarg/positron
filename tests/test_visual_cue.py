"""Check cue selection without a guest, then replay the recorded RGB grids."""

import unittest
from copy import deepcopy

from bench.cockpit_witness import HEADER, PITCH
from bench.operator import visual_cue as trial
from harness.visible_effect import VisibleEffect


def rgb(stamps):
    return b"".join(bytes((0, 0, ord(s))) for s in stamps)


# Two equivalent cues, a static pixel, an unstable one and a drifting one.
LIVE = (rgb("AXLpr"), 0)
PAUSE = (rgb("BYLqs"), 1)
BACK = (rgb("AXLpt"), 0)
SWITCH = (LIVE, PAUSE, BACK)
IDLE = ((rgb("CZLuv"), 0), (rgb("CZLwv"), 0), (rgb("CZLuv"), 0))


class Learning(unittest.TestCase):
    def setUp(self):
        self.model = VisibleEffect.learn([SWITCH, IDLE])

    def test_no_label_and_no_card_required(self):
        self.assertEqual([c.index for c in self.model.cues], [0, 1])
        self.assertEqual(self.model.predict(*LIVE), 1)
        self.assertEqual(self.model.predict(*PAUSE), 0)
        self.assertEqual(self.model.predict(*IDLE[0]), 0)
        self.assertEqual(self.model.predict(rgb("A?abc"), 0), 1)

    def test_conflict_missing_or_stale_bit(self):
        self.assertIsNone(self.model.predict(rgb("AZabc"), 0))
        self.assertIsNone(self.model.predict(rgb("??abc"), 0))
        self.assertIsNone(self.model.predict(*LIVE, missing={0, 1}))
        self.assertIsNone(self.model.predict(LIVE[0], 1))
        self.assertEqual(self.model.predict(rgb("AZabc"), 0, missing={0}), 0)
        self.assertIsNone(VisibleEffect.learn([SWITCH]).predict(*LIVE))
        self.assertIsNone(VisibleEffect.learn([IDLE]).predict(*LIVE))

    def test_inconsistent_demonstrations_are_insufficient(self):
        self.assertEqual(VisibleEffect.learn([SWITCH, (LIVE, LIVE, LIVE)]).cues, ())
        for bad in (
            [],
            [(LIVE, PAUSE)],
            [(LIVE, PAUSE, PAUSE)],
            [(LIVE, (b"k", 1), LIVE)],
            [(LIVE, (PAUSE[0], True), LIVE)],
        ):
            with self.subTest(example=bad), self.assertRaises(ValueError):
                VisibleEffect.learn(bad)
        with self.assertRaises(ValueError):
            self.model.predict(b"x", 0)

    def test_sample_only_the_normalized_grid(self):
        image = bytearray(HEADER + bytes(PITCH * 1080))
        for y, x, color in (
            (32, 0, "s"),
            (40, 0, "a"),
            (40, 8, "b"),
            (48, 0, "c"),
            (1032, 1912, "d"),
            (1040, 0, "s"),
        ):
            start = len(HEADER) + y * PITCH + 3 * x
            image[start : start + 3] = rgb(color)
        grid = trial.grid(image)
        self.assertEqual(len(grid), 90_000)
        self.assertEqual(grid[:6], rgb("ab"))
        self.assertEqual(grid[720:723], rgb("c"))
        self.assertEqual(grid[-3:], rgb("d"))
        self.assertNotIn(rgb("s"), grid)
        with self.assertRaises(ValueError):
            trial.grid(image[:-1])


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = trial.load(trial.ARCHIVE)

    def test_new_boot_grids_change_without_changing_cues_or_predictions(self):
        second = trial.load(trial.ARCHIVE.with_name("repeat.json.xz"))
        self.assertEqual(trial.score(self.report), trial.score(second))
        for first, later in zip(
            self.report["training"], second["training"], strict=True
        ):
            self.assertEqual(
                trial.learn(first["cases"])[0], trial.learn(later["cases"])[0]
            )

        def screens(record):
            return [
                s["rgb"]
                for stage in ("training", "tests")
                for guest in record[stage]
                for c in guest["cases"]
                for s in c["samples"]
            ]

        pairs = zip(screens(self.report), screens(second), strict=True)
        self.assertEqual(sum(a != b for a, b in pairs), 79)

    def test_raw_visits_reproduce_every_effect_and_both_stale_controls(self):
        scores = trial.score(self.report)
        self.assertEqual(set(scores), {"kvm", "tcg"})
        for name, row in scores.items():
            with self.subTest(accel=name):
                self.assertEqual(row["cues"], 1)
                self.assertEqual(row["Predator"], row["ThinkPad"])
                self.assertEqual(
                    row["Predator"],
                    {
                        "grid": {"correct": 24, "wrong": 0, "unknown": 0},
                        "unchanged": {"correct": 16, "wrong": 8, "unknown": 0},
                        "bit": {"correct": 4, "wrong": 0, "unknown": 20},
                        "with_label": {"correct": 24, "wrong": 0, "unknown": 0},
                        "masked": {"correct": 0, "wrong": 0, "unknown": 24},
                        "stale": {"correct": 3, "wrong": 8, "unknown": 0},
                        "selection_checked": {"correct": 0, "wrong": 0, "unknown": 11},
                    },
                )

    def test_learned_coordinate_and_transfer_do_not_come_from_decoded_text(self):
        for record in self.report["training"]:
            data = deepcopy(record["cases"])
            for case in data:
                for sample in case["samples"]:
                    sample.update(label="", pin=0, view=None)
            model, _ = trial.learn(data)
            [found] = model.cues
            self.assertEqual(divmod(found.index, trial.WIDTH), (120, 139))
            self.assertEqual(
                {color.hex(): pair for color, pair in found.table},
                {"69e2f4": (0, 1), "ffca75": (1, 0), "0a2030": (0, 0)},
            )

    def test_missing_or_changed_observations_do_not_get_the_recorded_answer(self):
        for change in (
            "frame",
            "forecast",
            "sequence",
            "selection",
            "calibration",
            "guest",
        ):
            data = deepcopy(self.report)
            cases = data["tests"][0]["cases"]
            first = cases[0]["samples"][0]
            match change:
                case "frame":
                    first["rgb"] = first["rgb"][:-6]
                case "forecast":
                    cases[0]["forecasts"][0]["grid"] = None
                case "sequence":
                    first["sequence"] += 1
                case "selection":
                    first["pin"] = 2
                case "calibration":
                    data["tests"][0]["calibration"] = "0" * 64
                case "guest":
                    data["tests"].pop()
            with self.subTest(change=change), self.assertRaises(ValueError):
                trial.score(data)
