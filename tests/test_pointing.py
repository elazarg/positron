"""Regression checks for the two pointing paths in an in-memory dashboard."""

import json
import platform
import shutil
import unittest
from copy import deepcopy

from bench.operator import pointing


class PointingWindows(unittest.TestCase):
    def setUp(self):
        self.trace = json.loads(pointing.ARCHIVE.read_bytes())
        self.rows = self.trace["windows"]

    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64") and shutil.which("cc"),
        "native x86-64 compiler required",
    )
    def test_native_witnesses_repeat(self):
        # The CLI also checks exact build inputs. Source-only changes should
        # not require revising an immutable historical recording for this test.
        current = pointing.measure()
        self.assertEqual(current["windows"], self.rows)

    def test_fixed_selection_and_motion(self):
        self.assertEqual(pointing.replay(self.trace), 32)
        self.assertEqual(pointing.encode(self.trace), pointing.ARCHIVE.read_text())
        for row in self.rows:
            if row["link"]:
                self.assertEqual(row["link"]["selection"], [2, 0, 0])
            if row["view"]:
                self.assertEqual(row["view"]["panel"], self.rows[0]["view"]["panel"])
        for n, route in enumerate(("mouse", "mouse", "touchpad", "touchpad"), 1):
            self.assertEqual(self.rows[n]["attempt"], [route, "move"])
            for channel in ("link", "view"):
                self.assertEqual(self.rows[n][channel]["offset"], [9 * n, 0])

    def test_quiet_attempted_and_unobserved_are_distinct(self):
        rows = self.rows
        for n, attempt in (
            (5, None),
            (14, ["mouse", "move"]),
            (20, ["touchpad", "move"]),
        ):
            self.assertEqual(rows[n]["attempt"], attempt)
            for channel in ("link", "view"):
                self.assertEqual(rows[n][channel], rows[n - 1][channel])
        for n, missing, present in ((24, "view", "link"), (26, "link", "view")):
            self.assertIsNone(rows[n][missing])
            offset = rows[n][present]["offset"]
            self.assertNotEqual(offset, rows[n - 1][present]["offset"])
            self.assertEqual(offset, rows[n + 1][missing]["offset"])

    def test_interrupted_click_and_late_release(self):
        rows = self.rows
        self.assertTrue(rows[10]["link"]["armed"])
        self.assertFalse(rows[11]["link"]["armed"])
        self.assertEqual(rows[11]["link"]["cancellations"], 1)
        self.assertEqual(rows[11]["view"]["ink"], "absent")
        self.assertEqual(rows[12]["link"]["mouse"], [1, 5])
        self.assertEqual(rows[17]["link"]["mouse"], [2, 1])
        self.assertEqual(rows[17]["link"]["commits"], rows[10]["link"]["commits"])
        self.assertEqual(rows[31]["link"]["commits"], rows[17]["link"]["commits"] + 1)

    def test_counter_reset_with_motion(self):
        self.assertEqual(
            [row["link"]["mouse"] for row in self.rows[27:30]], [[2, 4], [2, 1], [2, 2]]
        )
        self.assertEqual(
            [row["view"]["offset"][0] for row in self.rows[27:30]], [99, 108, 117]
        )

    def test_rejects_altered_evidence(self):
        for path, value in (
            ((1, "seq"), True),
            ((3, "raw"), []),
            ((8, "view", "ink"), "white"),
            ((10, "link", "selection"), [1, 0, 0]),
            ((11, "view"), None),
            ((14, "attempt"), None),
            ((17, "link", "commits"), 4),
            ((22, "link", "touchpad"), [1, 0]),
            ((24, "view"), self.rows[11]["view"]),
            ((26, "link"), self.rows[25]["link"]),
            ((28, "link", "mouse"), [2, 5]),
            ((31, "view", "panel"), "00000000"),
        ):
            with self.subTest(path=path):
                record = deepcopy(self.trace)
                target = record["windows"]
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                with self.assertRaises(ValueError):
                    pointing.replay(record)

    def test_requires_complete_series_and_provenance(self):
        for portion in (self.rows[:-1], self.rows[::-1], None):
            with self.assertRaises(ValueError):
                pointing.replay(self.trace | {"windows": portion})
        del self.trace["provenance"]["sources_sha256"][pointing.SOURCE]
        with self.assertRaises(ValueError):
            pointing.replay(self.trace)
