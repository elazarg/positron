"""A question chosen by the guest must be recoverable from its observations."""

import json
import shutil
import unittest

from bench.input_lab import build, monitor, sweeps
from bench.input_lab.replay import parse, replay
from bench.input_lab.wire import Frame, Trial
from bench.portable_boot.guest import WRITES
from tools.build_x86 import ROOT

DATA = ROOT / "bench/results/input-lab/v0.13.16"


def recording(accel, name):
    trace = Trial()
    for raw in monitor.recorded(DATA / accel / (name + ".frames")):
        trace.accept(Frame.read(raw))
    return trace


class Evidence(unittest.TestCase):
    def test_same_module_with_and_without_observer(self):
        summary = json.loads((DATA / "sweeps.json").read_text())
        control = json.loads((DATA / "control.json").read_text())
        paired = json.loads((DATA / "cycle.json").read_text())
        previous = json.loads((DATA.parent / "v0.13.15/control.json").read_text())
        self.assertEqual(summary["baseline"], sweeps.FIXED)
        for k, v in summary["fixed"].items():
            self.assertEqual(v, previous["manifest"][k])
        manifest = summary["manifest"]
        self.assertEqual(manifest["version"], "v0.13.16-lab")
        if build.VERSION == manifest["version"]:
            self.assertEqual(
                manifest["inputs"],
                {name: build.digest(data) for name, data in build.snapshot().items()},
            )
        self.assertEqual(manifest, control["manifest"])
        self.assertEqual(
            paired["manifest"]["control"],
            {k: manifest[k] for k in paired["manifest"]["control"]},
        )
        self.assertEqual(list(summary["runs"]), ["kvm", "tcg"])
        for accel in ("kvm", "tcg"):
            rows = summary["runs"][accel]
            self.assertEqual(tuple(r["case"] for r in rows), sweeps.CASES)
            self.assertEqual(
                [r["case"] for r in control["runs"][accel]],
                ["usb", "synthetic-pad", "controls", "absent", "damaged", "monitor"],
            )
            for row in rows + control["runs"][accel]:
                self.assertEqual(row["initial"]["internal"], row["drives"]["internal"])
                for stats in row["drives"].values():
                    self.assertFalse(any(stats[k] for k in WRITES))
            for row in rows:
                case = row["case"]
                self.assertEqual(row["result"]["edited"], "sun")
                self.assertEqual(
                    row["result"]["selected"],
                    "processor" if case.startswith("distance-") else None,
                )
            (cycle,) = [r for r in paired["runs"] if r["accelerator"] == accel]
            for flag in (
                "dropped_read",
                "dropped_map_read",
                "trial_consumed",
                "internal_identical",
                "returned_without_reset",
            ):
                self.assertIs(cycle[flag], True)
            self.assertEqual(cycle["internal_write_or_discard_attempts"], 0)
            self.assertEqual(cycle["pointer"]["map_card"], 2)
            self.assertFalse(cycle["pointer"]["keyboard_counted"])

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_fixture_and_held_out_checks(self):
        summary = json.loads((DATA / "sweeps.json").read_text())
        for accel, rows in summary["runs"].items():
            reports = {}
            for row in rows:
                name = row["case"]
                with self.subTest(accel=accel, case=name):
                    trial = recording(accel, name)
                    self.assertEqual(
                        build.digest(trial.contents()), row["result"]["trace_sha256"]
                    )
                    sweeps.check_reports(trial, name)
                    result = replay(trial, reports=True)
                    reports[name] = result["reports"]
                    self.assertEqual(result["verdict"], row["result"]["verdict"])
                    self.assertEqual(result["reason"], row["result"]["reason"])
                    self.assertEqual(result["fields"], row["result"]["fields"])
            self.assertEqual(len(reports["fixed"]), 10)
            self.assertEqual(reports["fixed"], reports["distance-x"][:10])
            self.assertEqual(reports["distance-x"][:27], reports["wrong-way"][:27])
            self.assertEqual(replay(recording(accel, "plug"))["samples"], 30)

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_reject_invented_probe_and_wrong_candidate_count(self):
        trial = recording("kvm", "distance-x")
        data = trial.contents()
        # Keyboard, next cue, no refusal, X undecided. The trial must
        # recompute both the question and the candidate counts.
        start = data.index(bytes((128, 11, 0, 0)))
        for index, replacement in [(start + 1, 12), (start + 13, 1)]:
            changed = data[:index] + bytes([replacement]) + data[index + 1 :]
            with self.assertRaisesRegex(ValueError, "Replayed decisions disagree"):
                parse(changed, 8)
        end = data.index(bytes((128, 3, 0)), start)
        with self.assertRaisesRegex(ValueError, "local input"):
            parse(data[:end] + bytes([132]) + data[end + 1 :], 8)
        prefix = parse(data[:end], 11, final=False)
        self.assertEqual(prefix["awaiting"], "right and back")
        self.assertEqual(prefix["decisions"][-1]["candidates"], [2, 1])
