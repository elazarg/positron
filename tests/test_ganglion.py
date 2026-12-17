"""Offline replay of the CPU policy, decisions and independent witnesses."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bench import ganglion
from tools import touch_observer

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "bench" / "results" / "ganglion"


def load(accel="kvm", arm="retained"):
    return json.loads((ARCHIVE / f"{accel}-{arm}.json").read_text())


class Policy(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "native C compiler required")
    def test_native_policy_and_guest_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / "worker"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    ROOT / "tests/native/ganglion.c",
                    "-o",
                    program,
                ],
                check=True,
            )
            lines = []
            for path in sorted(ARCHIVE.glob("*.json")):
                result = json.loads(path.read_text())
                lines.append(str(ord(ganglion.ARMS[result["arm"]])))
                lines.extend(" ".join(map(str, r)) for r in result["trace"])
            subprocess.run([program], input="\n".join(lines), text=True, check=True)

    def test_recorded_comparison(self):
        for accel in ("kvm", "tcg"):
            results = {}
            for arm in ganglion.ARMS:
                run = load(accel, arm)
                self.assertEqual((accel, arm), (run["platform"], run["arm"]))
                self.assertEqual(run["build"]["baseline"], touch_observer.GEN13_SHA)
                results[arm] = ganglion.score(run)
                self.assertTrue(all(results[arm]["checks"].values()), results[arm])
            self.assertLess(results["retained"]["late"], results["cleared"]["late"])
            self.assertLess(results["fixed"]["late"], results["retained"]["late"])

    def test_evidence_is_independent(self):
        for key, damage in [
            ("edits_visible", lambda r: r["visible"].pop(58)),
            ("progress_visible", lambda r: r["progress"].clear()),
            ("handoff", lambda r: r["report"].update(stale=0)),
            ("counters", lambda r: r["report"].update(probes=0)),
            ("local_text", lambda r: r.update(pad_preserved=False)),
            ("pin", lambda r: r["view"].update(outlines=[])),
            ("detached", lambda r: r.update(detached=False)),
            ("decision", lambda r: r["trace"][59].__setitem__(3, 0)),
            ("graph", lambda r: r["trace"][55].__setitem__(5, 2000)),
        ]:
            with self.subTest(key=key):
                run = load()
                damage(run)
                checks = ganglion.score(run)["checks"]
                self.assertEqual([k for k, v in checks.items() if not v], [key])

    def test_short_or_inconsistent_trace_is_rejected(self):
        run = load()
        run["trace"][2][2] = 1
        with self.assertRaisesRegex(ValueError, "Bad interval"):
            ganglion.score(run)
        run["trace"].pop()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            ganglion.score(run)
