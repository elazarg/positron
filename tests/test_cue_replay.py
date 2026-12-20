"""The offline replay must show the actual observations from each guest."""

import base64
import json
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from bench.operator import cue_replay
from bench.operator import visual_cue as trial


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = trial.load(trial.ARCHIVE)
        cls.html = cue_replay.html()
        start = '<script id="data" type="application/json">'
        cls.data = json.loads(cls.html.split(start)[1].split("</script>")[0])

    def test_one_page_without_external_assets(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertIn("form-action 'none'", self.html)
        self.assertIn("data:image/svg+xml;base64,", self.html)
        self.assertNotIn("{{", self.html)
        self.assertNotIn(" src=", self.html)
        self.assertNotIn("fetch(", self.html)
        self.assertEqual(self.html.count("</script>"), 2)

    def check_picture(self, picture, sample):
        rgb = zlib.decompress(base64.b64decode(picture["grid"], validate=True))
        self.assertEqual(rgb, trial.picture(sample))
        offset = 3 * (self.data["y"] * self.data["width"] + self.data["x"])
        self.assertEqual(picture["sample"], rgb[offset : offset + 3].hex())
        self.assertEqual(picture["source"], cue_replay.CARDS[sample["pin"]])
        self.assertEqual(picture["view"], cue_replay.VIEWS[sample["view"]])

    def test_both_presses_and_the_last_picture_of_the_previous_card(self):
        self.assertEqual(len(self.data["boots"]), 4)
        self.assertEqual((self.data["width"], self.data["height"]), (240, 125))
        for boot, test in zip(self.data["boots"], self.record["tests"], strict=True):
            self.assertEqual(boot["name"].upper(), test["title"])
            self.assertEqual(boot["accel"], test["accel"].upper())
            self.assertEqual(len(boot["cases"]), 12)
            previous = None
            for rows, case in zip(boot["cases"], test["cases"], strict=True):
                self.assertEqual(len(rows), 2)
                for step, row in enumerate(rows):
                    before, after = case["samples"][step : step + 2]
                    self.check_picture(row["picture"], before)
                    self.assertEqual(row["before"], before["held"])
                    self.assertEqual(row["after"], after["held"])
                    self.assertEqual(row["next"], before["sequence"])
                    self.assertEqual(row["next"] + 1, after["sequence"])
                    self.assertEqual(row["current"], case["forecasts"][step]["grid"])
                    self.assertIsNone(row["masked"])
                    if previous and not step:
                        self.check_picture(row["old"], previous)
                        self.assertEqual(
                            row["previous"], int(previous["label"] == "P HOLD")
                        )
                    else:
                        self.assertNotIn("old", row)
                        self.assertNotIn("previous", row)
                previous = case["samples"][-1]

    def test_show_measured_totals_with_the_right_denominators(self):
        self.assertEqual(len(self.data["examples"]), 4)
        self.assertEqual(
            self.data["totals"],
            {
                "grid": [96, 0, 0],
                "stale": [12, 32, 0],
                "selection_checked": [0, 0, 44],
                "masked": [0, 0, 96],
            },
        )

    def test_export_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "result.html"
            target.write_text("keep", encoding="utf-8")
            with (
                patch("sys.argv", ["cue_replay", str(target)]),
                patch.object(cue_replay, "html", return_value=self.html),
                self.assertRaises(FileExistsError),
            ):
                cue_replay.main()
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")
