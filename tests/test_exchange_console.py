"""Terminal workflows, including a controller in a second process."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from bench.control_loop import GATE, ROOT
from bench.exchange import IMAGE, LANES, SEARCH, allocate
from bench.exchange_console import explain, message


class ConsoleTests(unittest.TestCase):
    def test_repeated_launches_preserve_all_earlier_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "my-run"
            allocate(base)
            (base / "input.json").write_text("original")
            self.assertEqual(allocate(base).name, "my-run-2")
            self.assertEqual(allocate(base).name, "my-run-3")
            self.assertEqual((base / "input.json").read_text(), "original")

    def test_explain_old_verdict_and_interrupted_boot(self):
        out = io.StringIO()
        with redirect_stdout(out):
            explain(ROOT / "bench/results/exchange-v0/adapt")
        self.assertIn("Switched workers after frame", out.getvalue())
        self.assertIn("106,569 frames", out.getvalue())
        self.assertIn("sent 0 commands", out.getvalue())
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(out):
            history = [dict(action="boot", state=dict(verified=561))]
            (Path(tmp) / "history.json").write_text(json.dumps(history))
            explain(Path(tmp))
        self.assertIn("No final check", out.getvalue())

    def test_quiet_window_explains_changes_in_physical_units(self):
        result = message("quiet", dict(sequence=[313, 313], tenant=[222365, 257686],
                                       stream=[88186, 92732]))
        for text in ("4,546 more frames", "35,321 times", "sent 0 commands"):
            self.assertIn(text, result)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(all(p.exists() for p in (GATE, IMAGE, SEARCH, LANES))
                     and shutil.which("qemu-system-riscv64"), "build exchange images and install QEMU")
class ConsoleBootTests(unittest.TestCase):
    def test_second_terminal_then_new_workload_and_repeat_batch(self):
        command = [str(ROOT / "positron"), "bench", "exchange"]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "case"
            launch = [*command, "--workdir", str(run), "--seed", "887123"]
            with subprocess.Popen([*launch, "--live", "--tangled"], cwd=ROOT, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT) as process:
                try:
                    deadline = time.monotonic() + 15
                    while not (run / "history.json").exists():
                        if process.poll() is not None:
                            self.fail(process.stdout.read())
                        if time.monotonic() > deadline:
                            self.fail("no live console")
                        time.sleep(.05)
                    for operation, expected in (("plan", "4 of 4"), ("reclaim", "still need"),
                                                 ("auto", "Switched workers"), ("watch", "rewrote")):
                        reply = subprocess.check_output([*command, "--send", str(run), operation],
                                                        cwd=ROOT, text=True, timeout=30)
                        self.assertIn(expected, reply)
                    text, _ = process.communicate("new easy\nreclaim\nwatch\nquit\n", timeout=20)
                finally:
                    if process.poll() is None:
                        process.stdin.close()
                        process.wait(timeout=15)
            self.assertEqual(process.returncode, 0, text)
            self.assertFalse((run / "control.sock").exists())
            self.assertIn("2/2 layouts fit", text)
            self.assertIn("0 mismatches", text)
            self.assertTrue((run / "trial/final.json").is_file())
            saved = (run / "final.json").read_bytes()
            output = subprocess.check_output([*launch, "--json"], cwd=ROOT, text=True, timeout=30)
            self.assertEqual(json.loads(output)["error"], 0)
            self.assertTrue((Path(tmp) / "case-2/verdict.json").is_file())
            self.assertEqual((run / "final.json").read_bytes(), saved)
