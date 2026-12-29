"""Replay the decisions independently of the ThinkPad or either guest."""

import errno
import json
import unittest
from hashlib import sha256

from bench.portable_boot.guest import WRITES
from bench.readback import score, study, workspace
from bench.reflex_lab.guest import ROOT

ARCHIVE = ROOT / "bench/results/readback"
RUN = ARCHIVE / "70304b48"
REVISION = ARCHIVE / "210e97df"


class ReadbackEvidence(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((RUN / "trial.json").read_bytes())
        self.revision = json.loads((REVISION / "trial.json").read_bytes())

    def test_decisions_screens_and_comparisons(self):
        self.assertEqual(self.record["desktop"], self.revision["desktop"])
        self.check_sweep(RUN, self.record, 44, 79360)
        self.check_sweep(REVISION, self.revision, 0, 0)

    def check_sweep(self, path, data, probes, extra):
        rows = list(score.totals(data))
        self.assertIn(("disk", "cold", probes, extra, 25, 55808, 25), rows)
        self.assertIn(("disk", "declared", 0, 0, 25, 55808, 25), rows)
        self.assertIn(("disk", "sector", 0, 0, 25, 55808, 25), rows)
        self.assertIn(("disk", "repeat", 0, 0, 25, 55808, 25), rows)
        self.assertTrue(all(row[-1] == 0 for row in rows if row[0] == "ram"))
        self.assertEqual(
            (path / "costs.csv").read_text().splitlines()[1:],
            [",".join(map(str, row)) for row in rows],
        )
        self.assertEqual(
            {p.name: sha256(p.read_bytes()).hexdigest() for p in path.glob("*.png")},
            data["screens"],
        )
        self.assertTrue(data["stores"]["disk"]["nvme"])
        for name, files in data["files"].items():
            self.assertEqual([row["size"] for row in files], study.SIZES)
            for row in files:
                self.assertEqual(row["read_alignment"], 512 if name == "disk" else 0)
                self.assertTrue(row["controls"]["buffered"]["same"])
                if data.get("revision_only"):
                    disk = name == "disk"
                    self.assertEqual(
                        [a["source"] for a in row["attempts"]],
                        ["declared", "retained"] if disk else ["unknown"] * 2,
                    )
                    for attempt in row["attempts"]:
                        (read,) = attempt["reads"]
                        self.assertEqual(read["returned"], row["size"])
                        self.assertEqual(
                            read["charged"], read["requested"] if disk else 0
                        )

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

        for data, count in [(self.record, 232), (self.revision, 182)]:
            rows = list(samples(data))
            self.assertEqual(len(rows), count)
            self.assertEqual(sum(r["charged"] == 0 for r in rows), 27)
            for row in rows:
                self.assertEqual(row["charged"], row["device_bytes"])

    def test_undeclared_alignment_costs_are_modeled(self):
        cases = [r for r in self.revision["modeled"] if r["model"] < 4]
        self.assertEqual(len(cases), 32)
        for i, commands, requested in [(0, 56, 145408), (1, 32, 96256)]:
            reads = [r for c in cases for r in c["attempts"][i]["reads"]]
            self.assertEqual(len(reads), commands)
            self.assertEqual(
                sum(r["errno"] == errno.EINVAL for r in reads), commands - 32
            )
            self.assertEqual(sum(r["requested"] for r in reads), requested)
            self.assertEqual(sum(r["charged"] or 0 for r in reads), 96256)

    def test_one_request_even_after_lost_and_stale_replies(self):
        self.check_boots(self.record["runs"], workspace.CASES)
        self.check_boots(
            self.revision["runs"], workspace.CASES + workspace.REPLACEMENTS
        )

    def check_boots(self, boots, cases):
        self.assertCountEqual(
            [(boot["accelerator"], boot["case"]) for boot in boots],
            [(acc, case) for acc in ("kvm", "tcg") for case in cases],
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
                [1, 2, 3] if case in ("change", "inflight") else [1, 2],
            )
            self.assertEqual(set(row["guest_disks"]), {"stick", "internal"})
            for stats in row["guest_disks"].values():
                self.assertFalse(any(stats[key] for key in WRITES))
            if case in ("change", "inflight"):
                a, b, c = row["attempts"]
                if "calibration" in b:
                    self.assertFalse(b["calibration"])
                    self.assertEqual(a["plan"], c["plan"])
                    read = b["read"]
                else:
                    (read,) = b["reads"]
                    self.assertEqual(
                        [s["source"] for s in (a, b, c)],
                        ["declared", "retained", "declared"],
                    )
                self.assertEqual(read["returned"], 3)
                self.assertEqual(read["charged"], 512 if case == "inflight" else 0)
                self.assertFalse(b["forwarded"])
                self.assertTrue(c["forwarded"])
                self.assertEqual(row["frames"][5], ["R", 2, "N", False])
                self.assertEqual(row["frames"][-1], ["R", 3, "D", False])

    def test_whole_reader_replacement(self):
        resident = self.revision["resident"]
        self.assertEqual(resident["guest_generations"], 5)
        self.assertEqual(resident["checker"]["bytes"], 3384)
        self.assertEqual(set(resident["pmp"]), {"1", "2"})
        generation = 1
        for boot in self.revision["runs"]:
            self.assertEqual(boot["generations"][0], generation)
            if boot["case"] in workspace.REPLACEMENTS:
                generation += 1
                self.assertEqual(boot["attempts"][1]["source"], "retained")
            self.assertEqual(boot["generations"][-1], generation)
            if boot["case"] == "inflight":
                self.assertEqual(boot["attempts"][1]["worker_error"], "RigClosed")
                self.assertEqual(
                    boot["observed"][-4:-1],
                    [
                        [draft, workspace.UNKNOWN]
                        for draft in ("sunrise", "sunrises", "sunrise")
                    ],
                )

    def test_replay_requires_a_fresh_completion_after_loss(self):
        for target in ("generation", "loss", "forwarded", "prior"):
            data = json.loads((REVISION / "trial.json").read_bytes())
            boot = next(row for row in data["runs"] if row["case"] == "inflight")
            _, interrupted, retry = boot["attempts"]
            if target == "generation":
                boot["generations"][-1] -= 1
            elif target == "loss":
                del interrupted["worker_error"]
            elif target == "forwarded":
                interrupted["forwarded"] = True
            else:
                retry["source"] = "retained"
            with self.subTest(target=target), self.assertRaises(ValueError):
                list(score.totals(data))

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
