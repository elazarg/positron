"""Replay the decisions independently of the ThinkPad or either guest."""

import json
import unittest
from hashlib import sha256

from bench.portable_boot.guest import WRITES
from bench.readback import score, study, workspace
from bench.reflex_lab.guest import ROOT

RUN = ROOT / "bench/results/readback/70304b48"


class ReadbackEvidence(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((RUN / "trial.json").read_bytes())

    def test_decisions_screens_and_comparisons(self):
        data = self.record
        rows = list(score.totals(data))
        self.assertIn(("disk", "cold", 44, 79360, 25, 55808, 25), rows)
        self.assertIn(("disk", "declared", 0, 0, 25, 55808, 25), rows)
        self.assertIn(("disk", "repeat", 0, 0, 25, 55808, 25), rows)
        self.assertTrue(all(row[-1] == 0 for row in rows if row[0] == "ram"))
        self.assertEqual(
            (RUN / "costs.csv").read_text().splitlines()[1:],
            [",".join(map(str, row)) for row in rows],
        )
        self.assertEqual(
            {p.name: sha256(p.read_bytes()).hexdigest() for p in RUN.glob("*.png")},
            data["screens"],
        )
        self.assertTrue(data["stores"]["disk"]["nvme"])
        for name, files in data["files"].items():
            self.assertEqual([row["size"] for row in files], study.SIZES)
            for row in files:
                self.assertEqual(row["read_alignment"], 512 if name == "disk" else 0)
                self.assertTrue(row["controls"]["buffered"]["same"])

    def test_counters_and_coverage(self):
        def samples(obj):
            if isinstance(obj, dict):
                if obj.get("device_bytes") is not None:
                    yield obj
                for item in obj.values():
                    yield from samples(item)
            if isinstance(obj, list):
                for item in obj:
                    yield from samples(item)

        rows = list(samples(self.record))
        self.assertEqual(len(rows), 232)
        self.assertEqual(sum(r["charged"] == 0 for r in rows), 27)
        for row in rows:
            self.assertEqual(row["charged"], row["device_bytes"])

    def test_one_request_even_after_lost_and_stale_replies(self):
        boots = self.record["runs"]
        self.assertCountEqual(
            [(boot["accelerator"], boot["case"]) for boot in boots],
            [(acc, case) for acc in ("kvm", "tcg") for case in workspace.CASES],
        )
        for row in boots:
            case = row["case"]
            self.assertEqual(row["reopened"], "sun")
            self.assertEqual(row["writes"], 1)
            self.assertEqual(row["observed"][1], ["sunri", workspace.CHECKING])
            expected = {"ram": workspace.UNKNOWN, "conflict": workspace.CONFLICT}
            self.assertEqual(
                row["observed"][-1], ["sunrise", expected.get(case, workspace.VERIFIED)]
            )
            self.assertEqual(row["frames"][2], ["W", 0, "A", True])
            self.assertEqual(
                row["frames"][3], ["R", 1, "N" if case == "ram" else "D", True]
            )
            self.assertEqual(
                [f[1] for f in row["frames"] if f[0] == "R"],
                [1, 2, 3] if case == "change" else [1, 2],
            )
            self.assertEqual(set(row["guest_disks"]), {"stick", "internal"})
            for stats in row["guest_disks"].values():
                self.assertFalse(any(stats[key] for key in WRITES))
            if case == "change":
                a, b, c = row["attempts"]
                self.assertFalse(b["calibration"])
                self.assertEqual(b["read"]["returned"], 3)
                self.assertEqual(b["read"]["charged"], 0)
                self.assertFalse(b["forwarded"])
                self.assertEqual(a["plan"], c["plan"])
                self.assertTrue(c["forwarded"])

    def test_replay_detects_an_invented_observation_or_prior(self):
        for target in ("history", "decision", "charge", "code", "missing"):
            data = json.loads((RUN / "trial.json").read_bytes())
            step = data["runs"][0]["attempts"][0]
            if target == "history":
                step["plan"]["probes"][0][0] ^= 1
            elif target == "decision":
                step["forwarded"] = False
            elif target == "charge":
                step["read"]["charged"] = 0
            elif target == "code":
                step["plan"]["sha256"] = "0" * 64
            else:
                data["modeled"].pop()
            with self.subTest(target=target), self.assertRaises(ValueError):
                list(score.totals(data))
