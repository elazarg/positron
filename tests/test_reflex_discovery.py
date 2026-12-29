"""Cross-check the anonymous controller experiment against a clocked device."""

import csv
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bench.reflex_lab import audit, controllers, device, guest, score
from bench.reflex_lab.__main__ import experiment
from bench.reflex_lab.controllers import CHALLENGES, FAMILY, Controller, probe

RESULTS = guest.ROOT / "bench/results/reflex-lab/discover-cff16fec"


def transitions(table):
    return [[(table >> key) & 1, key & 3] for key in range(16)]


class ControllerDiscovery(unittest.TestCase):
    def test_calibration_cannot_see_actions_that_change_the_next_signal(self):
        for name, index in (("two", 12), ("mute", 44)):
            for q in range(32):
                self.assertEqual(probe(CHALLENGES[name], q), probe(FAMILY[index], q))
        with self.assertRaises(ValueError):
            probe(FAMILY[0], 32)
        dev = Controller(CHALLENGES["mute"])
        self.assertEqual(dev.tick(0), 0)
        self.assertEqual(dev.tick(1), 1)
        self.assertEqual(dev.service(), [0])
        self.assertEqual(dev.tick(2), 0)
        self.assertEqual(dev.tick(None), 1)
        self.assertEqual(dev.service(), [2])

    def test_observing_after_the_read_distinguishes_the_two_slots(self):
        # Post-run diagnostic only. Neither planner had this experiment.
        for spec, expected in ((FAMILY[44], [1, 1]), (CHALLENGES["mute"], [1, 0])):
            observations = []
            for read in (False, True):
                peer = Controller(spec)
                peer.tick(0)
                self.assertEqual(peer.tick(1), 1)
                if read:
                    self.assertEqual(peer.service(), [0])
                observations.append(peer.tick(None))
                self.assertEqual(peer.service(), [1])
            self.assertEqual(observations, expected)

    def test_arrival_precedes_read_and_zero_is_a_real_tag_in_a_stream(self):
        for spec, batch in (
            (FAMILY[12], [0, 1, 2]),
            (FAMILY[44], [2]),
            (CHALLENGES["two"], [0, 1]),
        ):
            peer = Controller(spec)
            self.assertEqual([peer.tick(t) for t in (0, 1, 2, None)], [0, 1, 1, 1])
            self.assertEqual(peer.service(), batch)
            self.assertEqual(peer.service(), [])
        for i in (12, 28, 44, 60):
            self.assertEqual(probe(FAMILY[i], 16), 0)
        self.assertEqual([probe(FAMILY[i], 23) for i in (12, 28, 44, 60)], [1, 1, 3, 2])

    def test_late_lost_and_absent_are_distinct(self):
        cases = [(12, 0, [], [0]), (12, 1, [], []), (44, 1, [0], [])]
        for index, slack, missed, late in cases:
            row = controllers.replay(FAMILY[index], slack, transitions(0xFF), (0, 1), 2)
            self.assertEqual((row["missed"], row["late"]), (missed, late))
            self.assertEqual(row["ok"], not missed and not late)
        result = controllers.patterns(FAMILY[12], 0, transitions(0))
        self.assertEqual(result["failed"], 510)
        self.assertEqual(result["first_failure"]["missed"], [0])
        self.assertEqual(result["missed"], 2048)

    def test_table_bitsets_match_stream_failures(self):
        # In particular, every-other-tick service can lose the older report
        # before a read. A late delivery is still wrong under a strict goal.
        for index in (12, 28, 44, 60, 15, 51):
            valid, weights = audit.screen(index)
            self.assertEqual(sum(weights), 128)
            for slack in (0, 1):
                for table in (0xFF, 0xAAAA, 0xFFFF, 0xEE, 0xCCCC):
                    legal = bool(valid[slack] & (1 << table))
                    counts = controllers.patterns(
                        FAMILY[index], slack, transitions(table)
                    )
                    self.assertEqual(legal, counts["failed"] == 0)

    def test_lowest_minimum_over_all_unsigned_tables(self):
        for group in ((0,), (12, 44), (28, 12, 29), (32, 33, 34, 35)):
            for slack in (0, 1):
                legal = audit.ALL
                weights = [0] * 16
                for index in group:
                    valid, counts = audit.screen(index)
                    legal &= valid[slack]
                    for i, count in enumerate(counts):
                        weights[i] += count
                bits = legal.to_bytes(8192, "little")
                winner = min(
                    (audit.cost(weights, table), table)
                    for table in range(65536)
                    if bits[table // 8] & (1 << (table % 8))
                )
                self.assertEqual(winner, audit.best(group, slack))

    def test_search_accounts_for_every_observation(self):
        for r in audit.sweep()["curves"]:
            slack, budget, policy = r["slack"], r["budget"], r["policy"]
            if policy == "fixed":
                self.assertLessEqual(len(r["questions"]), budget)
                continue
            probes = services = 0
            for index, spec in enumerate(FAMILY):
                s = audit.select(spec, slack, budget, policy)
                self.assertTrue(s["live"] & (1 << index))
                self.assertLessEqual(len(s["probes"]), budget)
                probes += len(s["probes"])
                valid, weights = audit.screen(index)
                self.assertTrue(valid[slack] & (1 << s["table"]))
                services += audit.cost(weights, s["table"])
            self.assertEqual((services, probes), (r["services"], r["probes"]))
            fixed = audit.fixed(slack, budget)
            fixed_cost = sum(
                audit.best(g, slack)[0] for g in audit.partition(audit.START, fixed)
            )
            task = audit.choose(audit.START, slack, budget, "task")
            self.assertLessEqual(task[:2], (fixed_cost, 64 * len(fixed)))
            self.assertLessEqual(task[:2], (services, probes))

    @unittest.skipUnless(shutil.which("cargo"), "Requires Cargo")
    def test_rust_sweep_agrees_at_every_budget(self):
        output = subprocess.check_output(
            [
                "cargo",
                "run",
                "--quiet",
                "--release",
                "--locked",
                "--manifest-path",
                "workloads/reflex-lab/Cargo.toml",
                "--example",
                "discover",
            ],
            cwd=guest.ROOT,
            text=True,
        )
        self.assertEqual(output, (RESULTS / "host.csv").read_text())
        actual = list(csv.DictReader(output.splitlines()))
        expected = [
            {k: str(v) for k, v in r.items() if k != "survivors"}
            for r in audit.sweep()["curves"]
            if r["policy"] != "fixed"
        ]
        self.assertEqual(actual, expected)

    def test_recorded_trials_and_all_host_controls(self):
        run = json.loads((RESULTS / "run.json").read_text())
        out = io.StringIO()
        score.write(run, out)
        self.assertEqual(out.getvalue(), (RESULTS / "comparison.csv").read_text())
        curves = {
            (r["slack"], r["policy"]): r
            for r in run["audit"]["curves"]
            if r["budget"] == 4
        }
        for r in csv.DictReader(out.getvalue().splitlines()):
            if r["policy"] != "wire":
                self.assertEqual(
                    int(r["unsafe"])
                    + int(r["fixture_failed"])
                    + int(r["pattern_failed"]),
                    0,
                )
            reference = curves.get((int(r["slack"]), r["policy"]))
            if reference:
                for key in ("probes", "survivors", "services"):
                    self.assertEqual(int(r[key]), reference[key])
        for r in run["trials"]:
            if r["controller"] == "mute" and r["policy"] == "task":
                self.assertEqual(r["native"]["missed"], [1, 4, 10, 15])
                self.assertNotIn("events", r["native"])
                self.assertIsNotNone(r["replay"]["first_failure"])
            if isinstance(r["controller"], int):
                self.assertGreater(r["selection"]["live"].bit_count(), 1)

    def test_reject_tampered_observations_and_lost_history(self):
        for defect in ("probes", "history", "service", "duplicate"):
            with self.subTest(defect=defect):
                run = json.loads((RESULTS / "run.json").read_text())
                trial = run["trials"][0]
                if defect == "probes":
                    trial["selection"]["probes"][0][1] ^= 1
                elif defect == "history":
                    table = trial["selection"]["table"]
                    run["programs"][str(table)]["transitions"][0][1] ^= 1
                elif defect == "service":
                    trial["native"]["delivered"][0][1] += 1
                else:
                    run["trials"][1] = trial
                with self.assertRaises(ValueError):
                    score.check_trials(run)

    @unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
    @unittest.skipUnless(
        guest.GATE.exists() and guest.IMAGE.exists() and shutil.which("cargo"),
        "Build gate and reflex-lab first",
    )
    def test_guest_chooses_probes_and_delivers_the_stream(self):
        with tempfile.TemporaryDirectory() as folder:
            run = experiment(Path(folder), checker="discover", pair=True)
        self.assertLess(run["checker"]["bytes"], 8192)
        self.assertEqual(len(run["trials"]), 8)
        for r in run["trials"]:
            self.assertEqual(r["replay"]["failed"], 0)
            self.assertTrue(r["native"]["ok"])
            self.assertEqual(r["native"]["events"], device.expected_events("thinkpad"))
        for refusal in run["refusals"].values():
            self.assertTrue(refusal["withheld"])
