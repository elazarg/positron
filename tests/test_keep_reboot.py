"""Exercise the scoreboard without booting a VM or touching any drive."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

from bench import keep_reboot as trial

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/workspace/reboot.json"


class Results(unittest.TestCase):
    def test_matrix(self):
        record = json.loads(ARCHIVE.read_bytes())
        self.assertEqual(record["baseline"], trial.BASE)
        self.assertEqual(record["distinct_boots"], 72)
        self.assertNotEqual(
            record["initramfs_sha256"]["baseline"],
            record["initramfs_sha256"]["current"],
        )
        self.assertEqual(
            sum(c["boots"] for c in record["cases"]), record["distinct_boots"]
        )
        remaining = {(a, *entry) for a in ("kvm", "tcg") for entry in trial.TRIALS}
        for case in record["cases"]:
            cut, version = case["cut"], case["version"]
            remaining.remove((case["accel"], version, cut))
            steps = case["observations"]
            self.assertTrue(case["same_inode"])
            self.assertEqual(case["boots"], len(steps) + 1)
            self.assertEqual(
                [o["phase"] for o in steps], list(trial.phases(version, cut))[1:]
            )
            self.assertEqual(steps[-1]["result"], "idle")
            self.assertFalse(steps[-1]["reads"] or steps[-1]["puts"])
            if version == "baseline" and cut == "published":
                self.assertEqual(steps[0]["selected_links"], 1)
            if version == "current":
                for event in steps:
                    self.assertEqual(event["staging"], 0)
                    self.assertEqual(event["selected_links"], 0)
            if cut == "moved":
                self.assertTrue(steps[0]["device_changed"])
                self.assertFalse(steps[0]["filesystem_changed"])
                self.assertEqual(
                    steps[0]["result"],
                    "verified" if version == "current" else "waiting",
                )
            if cut == "substitute":
                self.assertTrue(steps[0]["filesystem_changed"])
                self.assertFalse(steps[0]["device_changed"])
                self.assertFalse(steps[0]["puts"] or steps[0]["versions"])
                self.assertEqual(steps[0]["result"], "waiting")
            outputs = steps[-2]
            put = cut in ("waiting", "moved", "substitute")
            self.assertEqual(
                [s for step in steps for s in step["puts"]], [1] if put else []
            )
            if cut == "published":
                self.assertEqual(outputs["reads"], [1])
                self.assertEqual(outputs["result"], "verified")
            if cut in ("issued", "conflict"):
                self.assertTrue(steps[-1]["review"])
                self.assertTrue(steps[-1]["restored"])
                self.assertEqual(
                    outputs["result"], "missing" if cut == "issued" else "conflict"
                )
            else:
                self.assertFalse(steps[-1]["restored"])
            files = (
                []
                if cut in ("issued", "cancelled")
                else ["other" if cut == "conflict" else "selected"]
            )
            self.assertEqual(steps[-1]["versions"], files)
        self.assertFalse(remaining)

    def test_reject_missing_readback_duplicate_put_and_stale_names(self):
        disk = {"fsid": 71, "device": 5, "inode": 12}
        row = {
            **disk,
            "staging": 0,
            "selected_links": 0,
            "review": False,
            "active": False,
            "versions": ["selected"],
            "puts": [],
        }
        events = {
            "prepare": {**disk, "cut": "published", "issued": 1},
            "resume": {
                **row,
                "restored": True,
                "attempted": 1,
                "result": "verified",
                "reads": [1],
            },
            "audit": {
                **row,
                "restored": False,
                "attempted": None,
                "result": "idle",
                "reads": [],
            },
        }
        trial.check_results("current", "published", events)
        for phase, change in [
            ("resume", {"reads": []}),
            ("resume", {"reads": [2]}),
            ("resume", {"puts": [1]}),
            ("resume", {"versions": ["other"]}),
            ("resume", {"staging": 1}),
            ("audit", {"puts": [1]}),
            ("audit", {"versions": []}),
            ("audit", {"fsid": 72}),
            ("audit", {"inode": 13}),
        ]:
            with (
                self.subTest(phase=phase, change=change),
                self.assertRaises(ValueError),
            ):
                damaged = deepcopy(events)
                damaged[phase].update(change)
                trial.check_results("current", "published", damaged)
