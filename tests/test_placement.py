"""A decision's scope and the delay on its critical path are separate variables."""

import json
import unittest
from dataclasses import replace

from bench.operator import placement as p


class Placement(unittest.TestCase):
    def test_recompute_every_alignment_from_originals(self):
        saved = json.loads(
            (p.RESULTS / "ganglion/placement-v1/replay.json").read_text()
        )
        self.assertEqual(p.run(), saved)
        self.assertEqual(len(saved["timing"]), 6)
        for row in saved["timing"].values():
            self.assertEqual(len(row["offsets"]), 40)
            self.assertLess(row["no_wait"]["p95_us"], p.DEADLINE)
            self.assertGreater(row["round_trip"]["p95_us"][0], p.DEADLINE)

    def test_threshold_and_no_incomplete_evidence(self):
        observations = [p.DEADLINE - 1] * 228 + [p.DEADLINE] * 12
        self.assertEqual(p.timing(observations), {"late": 12, "p95_us": p.DEADLINE - 1})
        with self.assertRaises(ValueError):
            p.timing(observations[1:])
        run = json.loads((p.RESULTS / "ganglion/kvm-fixed.json").read_text())
        with self.assertRaisesRegex(ValueError, "trip series"):
            p.replay(run, [100] * 39)
        run["visible"].pop()
        with self.assertRaisesRegex(ValueError, "dashboard"):
            p.replay(run, [100] * 40)

    def test_grouping_changes_what_survives_parent_loss(self):
        for name, finished in {
            "parent": [],
            "leaves": ["move"],
            "pointer+surface": ["move", "pin"],
            "pointer+store": ["move", "release"],
            "surface+store": ["move", "copy"],
            "peers": list(p.NEED),
            "local_all": list(p.NEED),
        }.items():
            with self.subTest(placement=name):
                actual = p.coordination(name)
                self.assertEqual(actual["while_stalled"], finished)
                self.assertEqual(set(actual["after_recovery"]), set(p.NEED))

    def test_recheck_exact_dependencies_and_reserve_shared_resource_once(self):
        for name in p.PLACEMENTS:
            t = p.Trial(name)
            t.parent = True
            moving, copying = t.propose("move"), t.propose("copy")
            t.devices["store"] = replace(t.devices["store"], revision=2)
            self.assertTrue(t.apply(moving))
            self.assertFalse(t.apply(copying))
            t.devices["store"] = replace(t.devices["store"], idle=False)
            self.assertIsNone(t.propose("release"))
            t.devices["store"] = replace(t.devices["store"], idle=True)
            release = t.propose("release")
            self.assertTrue(t.grant("new transfer"))
            self.assertFalse(t.apply(release))
            self.assertFalse(t.grant("other transfer"))
            self.assertEqual(t.usb, "new transfer")
