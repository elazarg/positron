"""Check the resident simulator, calibration evidence and native handoff."""

import csv
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from bench.reflex_lab import device, guest, screen
from bench.reflex_lab.__main__ import compare, experiment

RESULTS = guest.ROOT / "bench/results/reflex-lab/v1"
CRATE = guest.ROOT / "workloads/reflex-lab"
SCREEN = RESULTS.parent / "screen-v1/run.json"


def recording():
    return json.loads((RESULTS / "run.json").read_text())


class ReflexLab(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cargo"), "Rust host tests require Cargo")
    def test_core_and_models(self):
        subprocess.run(
            [
                "cargo",
                "test",
                "--quiet",
                "--locked",
                "--manifest-path",
                CRATE / "Cargo.toml",
                "--lib",
            ],
            cwd=guest.ROOT,
            check=True,
        )

    def test_external_controller_only_transfers_once_when_ready(self):
        peer = device.Controller({0: 1, 5: 3})
        peer.interrupt(5)
        self.assertFalse(peer.wait(2))
        with self.assertRaises(ValueError):
            peer.transfer(b"", None)
        with self.assertRaises(ValueError):
            peer.interrupt(1)
        self.assertTrue(peer.wait(1))
        peer.transfer(b"", None)
        with self.assertRaises(ValueError):
            peer.transfer(b"", None)

    def test_measurements(self):
        run = recording()
        self.assertEqual(set(run["cases"]), set(device.PROFILES))
        for hart, addr in [(1, guest.LAB), (2, guest.CODE)]:
            setting, lower, upper, cfg, satp = run["pmp"][str(hart)]
            self.assertEqual(
                (setting, lower, upper, cfg & 0xFFFFFF, satp),
                (addr | 16, addr >> 2, (addr + guest.CELL) >> 2, 0x080F08, 0),
            )
        self.assertLess(run["lab"]["bytes"], 8192)
        for name, case in run["cases"].items():
            states = device.PROFILES[name]
            changes = iter(device.CHANGES.get(name, []))
            for i, row in enumerate(case["rounds"]):
                with self.subTest(name=name, round=i):
                    truth, counts = device.controls(states)
                    self.assertEqual(row["controls"], counts)
                    for key in ("probes", "split_probes"):
                        samples = row[key]
                        self.assertEqual(
                            len(samples), len({(g, t) for g, t, _ in samples})
                        )
                        for g, t, ready in samples:
                            self.assertEqual(device.sample(states, g, t), ready)
                        if truth is not None:
                            for g, t in enumerate(truth):
                                self.assertIn([g, t, 1], samples)
                                if t:
                                    self.assertIn([g, t - 1, 0], samples)
                    if row["decision"] != "try":
                        self.assertIsNone(row["delays"])
                        self.assertNotIn("code_sha256", row)
                        self.assertNotIn("native", case)
                        continue
                    self.assertEqual(row["delays"], truth)
                    self.assertEqual(
                        row["sample"],
                        device.capture(case["layout"], states, 0, truth[0]).hex(),
                    )
                    self.assertEqual(row["snapshot_bytes"], 64)
                    self.assertGreaterEqual(row["forks"], 96)
                    self.assertEqual(
                        {d for _, d, _, _ in row["repairs"] if d}, set(range(1, 6))
                    )
                    # Independently reconstruct all plateaus that the guest repaired.
                    table = [0] * 16
                    for gap, damage, actual, expected in row["repairs"]:
                        if damage == 0:
                            self.assertEqual(table[gap], actual)
                            table[gap:] = [expected] * (16 - gap)
                        else:
                            self.assertEqual((actual, expected), (8, 9))
                    self.assertEqual(table, truth)
                    states = next(changes, states)
                    for gap, tick, ready in row["review"]:
                        self.assertEqual(device.sample(states, gap, tick), ready)
            if case["result"] == "validated":
                self.check_native(case, states)

    def check_native(self, case, states):
        frames = device.frames(case["layout"])
        native = case["native"]
        actions = native["actions"]
        self.assertEqual(len(actions), 17)
        delivered = bytearray()
        for (packet, fault), (gap, delay, recorded, action) in zip(
            frames, actions, strict=True
        ):
            self.assertTrue(device.sample(states, gap, delay))
            if delay:
                self.assertFalse(device.sample(states, gap, delay - 1))
            self.assertEqual((recorded, action), (fault, 9 if fault else 8))
            if not fault:
                delivered.extend(packet)
        self.assertEqual(sha256(delivered).hexdigest(), native["forwarded_sha256"])
        self.assertEqual(native["events"][4], [0, 0, 0, 1])
        self.assertEqual(native["events"][-2:], [[0, 0, 1, 0], [0, 0, 0, 0]])
        self.assertEqual(native["multi_contact"], "cancelled by class driver")

    def test_changes_and_refusals(self):
        cases = recording()["cases"]
        self.assertEqual(cases["timeout"]["result"], "timeout")
        self.assertEqual(cases["broken"]["result"], "framing")
        self.assertEqual(cases["unstable"]["result"], "unstable")
        self.assertNotIn("native", cases["unstable"])
        self.assertEqual(len(cases["unstable"]["rounds"]), 2)
        first, second = cases["drift"]["rounds"]
        self.assertEqual((first["delays"][5], second["delays"][5]), (1, 4))
        self.assertGreater(cases["reversal"]["rounds"][0]["split_revision"], 0)
        for name in ("spot", "notch"):
            self.assertEqual(cases[name]["native"]["blocked"], [11, 3])
            self.assertEqual(len(cases[name]["native"]["actions"]), 2)
        self.assertEqual(cases["boundaries"]["result"], "validated")
        self.assertEqual(
            cases["spot"]["rounds"][0]["probes"],
            cases["boundaries"]["rounds"][0]["probes"],
        )
        self.assertEqual(len(cases["boundaries"]["rounds"]), 2)

    def test_fixed_calibration_and_proposal_checks(self):
        result = json.loads(SCREEN.read_text())
        first = recording()
        for key in ("lab", "gate", "pmp", "timebase_hz"):
            self.assertEqual(result[key], first[key])
        reference = first["cases"]["sleep"]["rounds"][0]
        for key in ("probes", "review", "sample"):
            self.assertEqual(result[key], reference[key])
        self.assertEqual(
            result["cases"], list(screen.challenges(device.PROFILES["sleep"]))
        )
        rows = result["proposals"]
        self.assertEqual(len({r["sha256"] for r in rows.values()}), 15)
        self.assertEqual(
            list(screen.score(result)),
            [
                ("direct", 15, 13, 0),
                ("low bit", 8, 6, 12890),
                ("each bit", 3, 1, 43786),
                ("plus pairs", 2, 0, 48630),
            ],
        )
        for name, r in rows.items():
            failed = r["failed_pass"]
            mistakes = []
            for (gap, ready, fault, prefix), (delay, action) in zip(
                result["cases"], r["native"], strict=True
            ):
                self.assertEqual(ready, reference["delays"][gap])
                self.assertEqual(bool(fault), prefix != result["sample"])
                if delay != ready:
                    self.assertIsNone(action)
                    mistakes.append("timer")
                elif action != (9 if fault else 8):
                    self.assertEqual(action, 8)
                    mistakes.append(fault)
            self.assertEqual(bool(failed), bool(mistakes))
            self.assertEqual(failed == 0, name in ("learned", "xor"))
            self.assertEqual(r["witness"] is None, not failed)
            if name.startswith(("omit-", "bit-")):
                kind, field = name.split("-")
                self.assertEqual(failed, 1 if kind == "omit" else 2)
                self.assertEqual(
                    r["witness"], [0, screen.FIELDS.index(field) + 1, 8, 9]
                )
            elif name == "pair":
                self.assertEqual(
                    (mistakes, failed, r["witness"]), (["both"], 9, [0, 1, 8, 9])
                )
            elif name in ("early", "late"):
                self.assertEqual((mistakes, failed), (["timer"], 1))

    def test_sweep(self):
        with (RESULTS / "sweep.csv").open() as source:
            rows = list(csv.DictReader(source))
        for key in rows[-1]:
            if key != "shape":
                self.assertEqual(
                    int(rows[-1][key]), sum(int(row[key]) for row in rows[:-1])
                )
        self.assertEqual(int(rows[-1]["profiles"]), 8 + 15 * 8 * 7 + 105 * 8 * 7 * 7)
        with (RESULTS / "timing.csv").open() as source:
            times = list(csv.DictReader(source))
        self.assertEqual(len(times), 8)
        for row in times:
            self.assertEqual(row["profiles"], rows[-1]["profiles"])
            self.assertEqual(row["instructions"], times[0]["instructions"])
            self.assertGreater(int(row["elapsed_ns"]), 0)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(
    guest.GATE.exists() and guest.IMAGE.exists(), "Build gate and reflex-lab first"
)
class LiveReflexLab(unittest.TestCase):
    def test_rehearse_retract_and_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            actual = experiment(Path(folder), ["boundaries", "notch"])
        compare(actual, recording())

    @unittest.skipUnless(shutil.which("cargo"), "Building the checker requires Cargo")
    def test_screen_on_guest(self):
        with tempfile.TemporaryDirectory() as folder:
            actual = experiment(Path(folder), screening=True)
        self.assertEqual(actual, json.loads(SCREEN.read_text()))
