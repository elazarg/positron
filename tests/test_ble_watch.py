"""Shared journal and scorer with no physical controller required."""

import asyncio
import json
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from bench import ble_watch as watch
from bench.operator.local_agent import Journal
from harness.live.bridge import Bridge


class WatchTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.path = self.directory / "watch.jsonl"

    def test_only_new_ready_reports_count(self):
        report = dict(updated=2, updated_ns=2_300_000_000, next=3, transport_retries=0)
        self.path.write_text(json.dumps(dict(report, phase="ready", text="private")))
        self.assertEqual(watch.snapshot(self.path), report)
        self.assertTrue(watch.fresh(report, 2_200_000_000, 2_400_000_000))
        for prior, now in ((2.3, 2.4), (2.2, 2.29), (2.2, 5)):
            self.assertFalse(watch.fresh(report, round(prior * 1e9), round(now * 1e9)))
        for change in (dict(phase="paused"), dict(next=True), dict(updated_ns=0),
                       dict(updated="bad"), dict(transport_retries=-1)):
            self.path.write_text(json.dumps({**report, "phase": "ready", **change}))
            self.assertIsNone(watch.snapshot(self.path))

    def journal(self, repeated=False):
        journal = Journal(self.path, mode="create")
        def append(kind, sec, **fields):
            ns = sec * watch.SECOND
            journal.append(kind, t_ns=ns, time_ns=ns, **fields)

        append("baseline", 0, updated=0)
        append("sample", 1, updated=1, next=3)
        append("cut", 2, exitcode=-signal.SIGKILL)
        append("resume", 3, prior_count=3)
        append("sample", 8, updated=1 if repeated else 8, next=3)
        append("sample", 16, updated=16, next=3)
        append("end", 21)

    def test_missing_coverage_and_broken_chain(self):
        self.assertEqual(watch.score(self.directory)["journal"]["outcome"], "unknown")
        self.journal()
        result = watch.score(self.directory)
        self.assertEqual(result["controller_publication"]["outcome"], "pass")
        self.assertEqual(result["one_second"]["outcome"], "fail")
        self.assertEqual(result["client"]["outcome"], "unknown")
        self.path.write_bytes(self.path.read_bytes()[:-4])
        result = watch.score(self.directory)
        self.assertEqual(result["journal"]["outcome"], "fail")
        self.assertEqual(result["controller_publication"]["outcome"], "unknown")

    def test_duplicate_before_and_after_replacement_does_not_count(self):
        self.journal(repeated=True)
        self.assertEqual(watch.score(self.directory)["controller_publication"]["outcome"], "fail")

    def test_replay_publication_at_measured_poll_completion_times(self):
        # Replay only the timing of completed polls. No radio or hardware claims.
        root = Path(__file__).resolve().parents[1] / "bench/results/x86-ble"
        for name in ("link-rate", "interval"):
            data = json.loads((root / (name + ".json")).read_text())
            ends = [p[-1] / 1000 for p in data["poll_tx_rx_pairs_ms"]]
            stamps = []
            bridge = Bridge(Mock(fast=False), lambda phase: stamps.append(now) if phase == "ready" else None)
            times = iter(ends)
            now = 0

            async def step():
                nonlocal now
                now = next(times, None)
                return "ready" if now is not None else "paused"

            bridge.step = step
            with patch("harness.live.bridge.time", Mock(monotonic=lambda: now)), patch(
                    "harness.live.bridge.asyncio.sleep", new=AsyncMock()):
                asyncio.run(bridge.serve())
            self.assertEqual(stamps, ends)
            for second in range(1, 22):
                self.assertTrue(any(second <= t < second + 1 for t in stamps))
