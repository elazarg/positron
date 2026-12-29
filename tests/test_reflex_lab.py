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

from bench.reflex_lab import device, guest, pending, screen
from bench.reflex_lab.__main__ import compare, experiment

RESULTS = guest.ROOT / "bench/results/reflex-lab/v1"
CRATE = guest.ROOT / "workloads/reflex-lab"
SCREEN = RESULTS.parent / "screen-v1/run.json"
PENDING = RESULTS.parent / "pending-v1/run.json"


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
                "--example",
                "pending",
                "--example",
                "discover",
                "--example",
                "effects",
                "--example",
                "memory",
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

    def test_recovery_keeps_the_pending_report_and_prior_driver_events(self):
        result = json.loads(PENDING.read_text())
        old = recording()
        for key in ("gate", "lab", "pmp", "timebase_hz"):
            self.assertEqual(result[key], old[key])
        notch = old["cases"]["notch"]
        for key in ("code_sha256", "probes", "review", "delays"):
            self.assertEqual(result[key], notch["rounds"][0][key])
        reference = old["cases"]["sleep"]["native"]
        self.assertEqual(len(result["trials"]), 10)
        for i, row in enumerate(result["trials"]):
            slack, wake = i // 5, 4 + i % 5
            self.assertEqual((row["slack"], row["wake"]), (slack, wake))
            self.assertEqual(row["acknowledged"], reference["events"][:2])
            table = bytearray(pending.STOP)
            for age, ready, before, after in row["plan"]["changes"]:
                self.assertEqual((ready, table[age], before), (0, 9, 9))
                self.assertEqual(after, age + slack + 1)
                table[age] = after
            self.assertEqual(row["plan"]["table"], table.hex())
            self.assertEqual(row["plan"]["steps"], 54 if slack else 150)
            self.check_trace(row["result"], row["trace"], table, wake)
            native = row["native"]
            self.assertEqual(native["actions"][:2], notch["native"]["actions"])
            if wake == 8:
                self.assertEqual(native["expired"], [11, 7])
                self.assertEqual(len(native["actions"]), 2)
                self.assertEqual(row["result"], "stop")
                continue
            self.assertEqual(row["result"], "read")
            age = row["trace"][-1][0]
            self.assertLessEqual(age - wake, slack)
            self.assertEqual(native["actions"][2], [11, age, None, 8])
            self.assertEqual(len(native["actions"]), 17)
            for key in ("events", "forwarded_sha256", "multi_contact"):
                self.assertEqual(native[key], reference[key])

    def check_trace(self, result, trace, table, wake, start=3):
        age = start
        for tick, ready, command in trace[:-1]:
            self.assertEqual((tick, ready), (age, 0))
            self.assertLess(age, wake)
            self.assertTrue(age < command < 8)
            self.assertEqual(table[age], command)
            age = command
        ready = int(age >= wake)
        command = table[age + 8 * ready]
        self.assertEqual(trace[-1], [age, ready, command])
        if command == 9:
            self.assertEqual(result, "stop")
        elif command == 8 and ready:
            self.assertEqual(result, "read")
        else:
            self.assertTrue(ready or command <= age or command >= 8)
            self.assertEqual(result, "blocked")

    def test_single_entry_edits_and_a_different_starting_tick(self):
        result = json.loads(PENDING.read_text())
        base = bytes.fromhex(result["trials"][-1]["plan"]["table"])
        rows = result["mutations"]
        self.assertEqual(len(rows), 16 * 9)
        self.assertEqual(sum(row[3] for row in rows), 5208)
        self.assertEqual(
            pending.score(rows, screened=False), (144, 45, 1071, 495, 81, 3, 87)
        )
        self.assertEqual(pending.score(rows, screened=True), (99, 0, 792, 396, 0, 0, 0))
        seen = set()
        for index, cmd, changes, _, cases in rows:
            table = bytearray(base)
            self.assertNotEqual(table[index], cmd)
            table[index] = cmd
            seen.add(bytes(table))
            self.assertEqual(bool(changes), index in (3, 5, 7, 13, 15))
            for wake, (res, trace) in zip(range(4, 9), cases, strict=True):
                self.check_trace(res, trace, table, wake)
            for age, ready, before, after in changes:
                entry = age + 8 * ready
                self.assertEqual(table[entry], before)
                table[entry] = after
            # Independently execute the revised lookup table at every wake.
            for wake in range(4, 9):
                age = 3
                while age < wake and age < 7:
                    self.assertTrue(age < table[age] <= min(age + 2, 7))
                    age = table[age]
                self.assertEqual(table[age + 8 * (age >= wake)], 9 if wake == 8 else 8)
        self.assertEqual(len(seen), len(rows))
        case = result["changed_start"]
        stale = base[:4] + bytes([8]) + base[5:]
        self.assertIn(stale, seen)
        self.check_trace("blocked", case["blocked"], stale, case["wake"], start=4)
        fixed = bytes.fromhex(case["plan"]["table"])
        self.assertEqual(case["plan"]["changes"], [[4, 0, 8, 6], [6, 0, 9, 7]])
        self.check_trace("read", case["read"], fixed, case["wake"], start=4)
        self.assertEqual(case["read"][-1], [6, 1, 8])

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
            actual = experiment(Path(folder), checker="screen")
        self.assertEqual(actual, json.loads(SCREEN.read_text()))

    @unittest.skipUnless(shutil.which("cargo"), "Building the checker requires Cargo")
    def test_pending_transfer_on_guest(self):
        with tempfile.TemporaryDirectory() as folder:
            actual = experiment(Path(folder), checker="pending", mutations=False)
        self.assertEqual(actual, dict(json.loads(PENDING.read_text()), mutations=[]))
