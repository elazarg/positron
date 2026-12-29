"""Check what the resident can infer about a second past action."""

import csv
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from functools import partial
from itertools import product
from pathlib import Path

from bench.reflex_lab import feedback, guest, memory, memory_score
from bench.reflex_lab import memory_audit as audit
from bench.reflex_lab.__main__ import experiment
from bench.reflex_lab.memory_model import EXTRA, MAPS, QUESTIONS, Slot, probe

RESULTS = guest.ROOT / "bench/results/reflex-lab/memory-03716ae3"


def host(*args):
    return subprocess.check_output(
        [
            "cargo",
            "run",
            "--quiet",
            "--release",
            "--locked",
            "--manifest-path",
            "workloads/reflex-lab/Cargo.toml",
            "--example",
            "memory",
            "--",
            *args,
        ],
        cwd=guest.ROOT,
        text=True,
    )


class Memory(unittest.TestCase):
    def test_earlier_devices_and_their_losses_are_unchanged(self):
        data = guest.ROOT / "bench/results/reflex-lab/effects-9432cafd/run.json"
        prior = json.loads(data.read_text())
        for model, old in ((511, 106), (219, 74), (27, "stretch"), (255, "streak")):
            for q in QUESTIONS:
                if q < 64:
                    self.assertEqual(probe(model, q), feedback.probe(old, q))
            (record,) = (
                r
                for r in prior["trials"]
                if r["model"] == old
                and r["slack"] == 0
                and r["feedback"]
                and r["intervene"]
            )
            table = audit.original(model)
            self.assertEqual(table, record["selection"]["table"])
            rerun = memory.control(model, table)
            self.assertEqual(record["replay"], rerun["replay"])
            for k, v in rerun["fixture"].items():
                self.assertEqual(record["native"][k], v)

    def test_vary_just_the_earlier_read_on_identical_sources(self):
        # Post-run controls. Use the same injections in both arms.
        for model, reference, earlier, same_sources in (
            (27, 219, 4, 5),
            (255, 511, 37, 39),
        ):
            for m in MAPS:
                self.assertEqual(probe(m, earlier), probe(m, same_sources))
            pair = (same_sources, same_sources | 64)
            self.assertEqual([probe(model, q) for q in pair], [1, 0])
            self.assertEqual([probe(reference, q) for q in pair], [1, 1])

    def test_all_questions_and_an_undetectable_longer_history(self):
        self.assertEqual(len(audit.HISTORIES), 9)
        self.assertEqual(
            set(audit.HISTORIES.values()), set(product(range(3), repeat=2))
        )
        self.assertEqual(len(audit.COVER), 27)
        for q in QUESTIONS:
            self.assertEqual(probe(511, q), probe(EXTRA, q))
        with self.assertRaises(ValueError):
            probe(511, 0)
        choice = audit.select(EXTRA, 1, 9)
        self.assertIsNone(memory.conflict(choice))
        replay = memory.control(EXTRA, choice["table"])["replay"]
        self.assertEqual(replay["first_failure"]["mask"], 15)
        self.assertEqual(replay["first_failure"]["missed"], [3])

    def test_hidden_arrivals_force_a_read_on_either_wire(self):
        for m in MAPS:
            for revise, budget in memory.MODES:
                choice = audit.select(m, revise, budget)
                self.assertTrue((audit.COVER[choice["table"]] >> m) & 1)
                for h in range(9):
                    if not choice["known"] & (1 << h):
                        self.assertEqual(choice["table"] >> (2 * (h % 3)) & 3, 3)
            self.assertEqual(audit.select(m, 1, 4)["table"], 0xFFF)

    def test_traffic_counts_against_a_clocked_slot(self):
        # Exercise both lost and delayed reports on an unsafe proposal.
        m = 27
        table = audit.original(m)
        rules = [[table >> k & 1] * 2 for k in range(12)]
        totals = [0, 0]
        for quiet in MAPS:
            observed = feedback.patterns(
                m, 0, 1, rules, factory=partial(Slot, quiet=quiet)
            )
            totals[0] += observed["services"]
            totals[1] += observed["failed"]
        self.assertEqual(tuple(totals), audit.simulate(table, m))
        self.assertEqual(audit.simulate(0xFFF, m), (512 * 512 * 13, 0))
        self.assertGreater(totals[1], 0)

    @unittest.skipUnless(shutil.which("cargo"), "Requires Cargo")
    def test_costs_budgets_and_fixed_sets(self):
        expected = audit.sweep()
        output = host()
        self.assertEqual(output, (RESULTS / "host.csv").read_text())
        rows = csv.DictReader(output.splitlines())
        for r, actual in zip(expected["curves"], rows, strict=True):
            self.assertEqual({k: int(value) for k, value in actual.items()}, r)
            if not r["revise"]:
                self.assertLessEqual(
                    r["services"], expected["fixed"][r["budget"]]["services"]
                )

    @unittest.skipUnless(shutil.which("cargo"), "Requires Cargo")
    def test_all_8704_paths(self):
        rows = csv.DictReader(host("--paths").splitlines())
        expected = (
            (r["revise"], r["budget"], m) for r in audit.sweep()["curves"] for m in MAPS
        )
        for (revise, budget, m), r in zip(expected, rows, strict=True):
            self.assertEqual(
                (int(r["revise"]), int(r["budget"]), int(r["model"])),
                (revise, budget, m),
            )
            s = audit.select(m, revise, budget)
            self.assertEqual(
                [p[0] for p in s["probes"]], list(map(int, r["questions"].split()))
            )
            for key in (
                "known",
                "value",
                "table",
                "original",
                "counterexample",
                "services",
            ):
                self.assertEqual(s[key], int(r[key]))

    def test_archived_decisions_and_streams(self):
        run = json.loads((RESULTS / "run.json").read_text())
        out = io.StringIO()
        memory_score.write(run, out)
        self.assertEqual(out.getvalue(), (RESULTS / "comparison.csv").read_text())
        for row in run["trials"]:
            s = row["selection"]
            if row["revise"]:
                conflict = memory.conflict(s)
                self.assertEqual(s["counterexample"], conflict[1] if conflict else 0)
            if row["model"] == EXTRA:
                self.assertEqual(bool(row["replay"]["failed"]), bool(row["revise"]))
            else:
                self.assertTrue(row["native"]["ok"] and row["native"]["intact"])
                self.assertEqual(row["replay"]["failed"], 0)

    def test_when_a_contradiction_matters_from_reset(self):
        # Diagnostic after selection. If all earlier arrivals were serviced,
        # the slot is empty and only the two past outcomes affect its future.
        def safe(arrivals, quiet, table):
            seen = set()
            work = [(0, 0)]
            while work:
                history = work.pop()
                if history in seen:
                    continue
                seen.add(history)
                older, last = history
                index = 3 * older + last
                ready_bit = arrivals >> index & 1
                if not (table >> (2 * last + ready_bit) & 1):
                    return False
                quiet_bit = quiet >> index & 1
                empty_read = table >> (2 * last + quiet_bit) & 1
                work.extend([(last, 2), (last, empty_read)])
            return True

        run = json.loads((RESULTS / "run.json").read_text())
        successes = changed_but_quiet = 0
        for row in run["trials"]:
            m = row["model"]
            if not row["revise"] or m == EXTRA:
                continue
            s = row["selection"]
            valid = [safe(m, quiet, s["original"]) for quiet in MAPS]
            self.assertEqual(valid[0], not row["legacy"]["replay"]["failed"])
            self.assertEqual(all(valid), not s["counterexample"])
            self.assertTrue(all(safe(m, quiet, s["table"]) for quiet in MAPS))
            changed_but_quiet += int(valid[0] and s["counterexample"] != 0)
            successes += sum(valid)
        self.assertEqual((successes, changed_but_quiet), (11184, 48))

    def test_reject_edits_to_the_proposal_or_its_history(self):
        for field in ("original", "counterexample", "response", "control", "duplicate"):
            with self.subTest(field=field):
                run = json.loads((RESULTS / "run.json").read_text())
                row = run["trials"][1]
                if field in ("original", "counterexample"):
                    row["selection"][field] ^= 1
                elif field == "response":
                    row["selection"]["probes"][-1][1] ^= 1
                elif field == "control":
                    row["legacy"]["replay"]["failed"] += 1
                else:
                    run["trials"][1] = run["trials"][0]
                with self.assertRaises(ValueError):
                    memory_score.check_trials(run)

    @unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
    @unittest.skipUnless(
        guest.GATE.exists() and guest.IMAGE.exists() and shutil.which("cargo"),
        "Build gate and reflex-lab first",
    )
    def test_the_guest_challenges_both_earlier_failures(self):
        with tempfile.TemporaryDirectory() as folder:
            run = experiment(Path(folder), checker="memory", pair=True)
        memory_score.check_trials(run, pair=True)
        self.assertLess(run["checker"]["bytes"], 8192)
        self.assertEqual(len(run["trials"]), 4)
        for row in run["trials"]:
            self.assertTrue(row["native"]["ok"])
            self.assertEqual(row["replay"]["failed"], 0)
            if row["revise"]:
                self.assertFalse(row["legacy"]["fixture"]["ok"])
                self.assertEqual(
                    memory.conflict(row["selection"])[1],
                    row["selection"]["counterexample"],
                )
                self.assertNotEqual(
                    row["selection"]["original"], row["selection"]["table"]
                )
