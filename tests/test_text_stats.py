"""Provider selection and the text-stats/1 boundary."""

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.workspace import Counts, Snapshot, StatsOffer, Workspace, local_counts
from harness.worlds.native import service

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "worlds/native/counter.py"


class Fake:
    def __init__(self):
        self.seen = []
        self.wrong = self.closed = False

    def probe(self):
        return StatsOffer(6, "test counter")

    def count(self, data):
        self.seen.append(data)
        return Counts(0, 0) if self.wrong else local_counts(data)

    def close(self):
        self.closed = True


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Workspace()
        self.addCleanup(self.workspace.close)
        self.stats = self.workspace.statistics

    def test_local_unicode_and_line_rules(self):
        for text, chars, lines in [
            ("", 0, 0),
            ("\n\n", 2, 2),
            ("a\r\n", 3, 1),
            ("a\rb", 3, 1),
            ("\x00\n🌱e\u0301\u2028", 6, 2),
        ]:
            plan, counts = self.stats.measure(text.encode())
            self.assertEqual((plan.target, counts), ("local", Counts(chars, lines)))

    def test_limits_apply_to_bytes_before_dispatch(self):
        provider = Fake()
        self.stats.attach("other", provider)
        self.assertEqual(provider.seen, [b"", "A\n€".encode()])
        exact = "€€".encode()
        self.assertEqual(self.stats.plan(6).target, "other")
        plan, counts = self.stats.measure(exact + b"!")
        self.assertEqual((plan.target, counts), ("local", Counts(3, 1)))
        self.assertIn("exceed", plan.reason)
        self.assertEqual(len(provider.seen), 2)
        self.assertEqual(self.stats.measure(exact)[0].target, "other")
        self.assertEqual(provider.seen[-1], exact)
        self.workspace.close()
        self.assertTrue(provider.closed)

    def test_failed_replacement_preserves_working_service_and_pending_save(self):
        self.workspace.pending = pending = Snapshot("folder", 7, b"v7")
        first, second = Fake(), Fake()
        self.stats.attach("first", first)
        second.wrong = True
        with self.assertRaisesRegex(ValueError, "probe"):
            self.stats.attach("second", second)
        self.assertTrue(second.closed)
        self.assertFalse(first.closed)
        self.assertEqual(self.stats.measure(b"next")[0].target, "first")
        self.assertIs(self.workspace.pending, pending)
        self.assertIsNone(self.workspace.plan(4).target)

    def test_wrong_result_rejected_and_provider_released(self):
        provider = Fake()
        self.stats.attach("wrong", provider)
        provider.wrong = True
        with self.assertRaisesRegex(ValueError, "disagreed"):
            self.stats.measure(b"draft")
        self.assertTrue(provider.closed)
        self.assertEqual(self.stats.measure(b"draft")[0].target, "local")

    def test_independent_process_and_graceful_replacement(self):
        client = service.StatsClient([sys.executable, EXAMPLE])
        self.stats.attach("example", client)
        self.assertEqual(self.stats.offer.max_bytes, 4096)
        for data in [b"A\0B\n", "א\n\nπ".encode(), b"x" * 4096]:
            plan, result = self.stats.measure(data)
            self.assertEqual((plan.target, result), ("example", local_counts(data)))
        self.stats.attach("replacement", Fake())
        self.assertEqual(client.process.returncode, 0)

    def test_broken_or_stale_frames_stop_the_service(self):
        hello = "print('text-stats/1 500 sample')\n"
        for code in [
            "print('another-operation/1 500 sample')",
            "print('text-stats/1 4 sample')",
            "print('text-stats/1 4294967296 sample')",
            "print('a'*300)",
            hello,
            hello + "print('bad reply')",
            hello + "print('2 0 0 0')",
            hello + "print('1 3 0 0')",
        ]:
            with self.subTest(code=code):
                client = service.StatsClient([sys.executable, "-u", "-c", code])
                with self.assertRaises((ValueError, RuntimeError, OSError)):
                    self.stats.attach("example", client)
                self.assertIsNotNone(client.process.returncode)
                self.assertEqual(self.stats.name, "local")

    def test_nonresponsive_service_is_reaped(self):
        client = service.StatsClient(
            [sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2
        )
        with self.assertRaisesRegex(TimeoutError, "timed out"):
            self.stats.attach("hung", client)
        self.assertIsNotNone(client.process.returncode)

    def test_missing_build_does_not_replace_existing_provider(self):
        self.stats.attach("working", Fake())
        with (
            patch.object(service, "OPERATOR", ROOT / "absent-provider"),
            self.assertRaisesRegex(ValueError, "cargo xtask build"),
        ):
            service.select(self.stats, "hosted")
        self.assertEqual(self.stats.name, "working")

    @unittest.skipIf(os.name == "nt", "The example script needs a Unix shebang")
    def test_terminal_switch_does_not_print_private_draft(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "harness.worlds.native",
                "--service",
                EXAMPLE,
                "--command",
                "set private",
                "--command",
                "stats",
                "--command",
                "compute local",
                "--command",
                "stats",
                "--command",
                "quit!",
            ],
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        self.assertIn("Counted by service", result.stdout)
        self.assertIn("Counted by local", result.stdout)
        self.assertNotIn("private", result.stdout + result.stderr)


class GateTests(unittest.TestCase):
    def exercise(self, name, evidence):
        w = Workspace()
        self.addCleanup(w.close)
        stats = w.statistics
        service.select(stats, name)
        self.assertIn(evidence, stats.offer.evidence)
        self.assertEqual(stats.offer.max_bytes, 65536)
        client = stats.provider
        for data in [
            b"",
            b"\n",
            b"a\r\nb\x00",
            b"x" * 4079 + "🌿\n".encode(),
            b"\n" * 65536,
        ]:
            plan, result = stats.measure(data)
            self.assertEqual((plan.target, result), (name, local_counts(data)))
        self.assertEqual(stats.measure(b"x" * 65537)[0].target, "local")
        self.assertEqual(client.seq, 7)
        self.assertEqual(stats.measure(b"small")[0].target, name)
        service.select(stats, "local")
        self.assertEqual(client.process.returncode, 0)

    @unittest.skipUnless(service.OPERATOR.is_file(), "requires cargo xtask build")
    def test_hosted(self):
        self.exercise("hosted", "Hosted gate 1")

    @unittest.skipUnless(
        os.getenv("POSITRON_NO_QEMU") != "1"
        and service.OPERATOR.is_file()
        and service.GATE.is_file()
        and shutil.which(os.getenv("QEMU_RISCV64", "qemu-system-riscv64")),
        "requires cargo xtask check and QEMU",
    )
    def test_rv64(self):
        self.exercise("rv64", "RV64 gate 4")
