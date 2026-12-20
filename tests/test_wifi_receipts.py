"""Private driver receipts on ordinary temporary files, with faked operations."""

import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bench import wifi_handbook as book
from bench import wifi_library as library
from bench import wifi_load as load
from bench import wifi_receipts as log
from bench import wifi_service as service

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "private-value-that-must-not-appear"


def pending(report):
    return [row["name"] for row in report["dispatch_or_result_unknown"]]


@unittest.skipUnless(os.name == "posix", "private files and local advisory locks")
class Receipts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "job.jsonl"
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(log, "DEFAULT", self.root / "default"))

    def args(self, *extra):
        return load.modes.parser("test").parse_args(
            ["--journal", str(self.path), *extra]
        )

    def check_log(self, state, unknown=()):
        report = log.inspect(self.path)
        self.assertEqual(report["driver"], state)
        self.assertEqual(report["current_radio_state"], "unknown")
        self.assertEqual(pending(report), list(unknown))
        self.assertNotIn(PRIVATE, json.dumps(report))
        self.assertNotIn(PRIVATE, self.path.read_text())
        return report["records"]

    def read_cli(self):
        return subprocess.run(
            [sys.executable, "-m", "bench.wifi_receipts", str(self.path)],
            cwd=ROOT,
            capture_output=True,
            timeout=10,
            check=False,
        )

    def test_default_session_is_private_and_guest_is_opt_in(self):
        parser = load.modes.parser("test")
        with log.recording(parser.parse_args(["--accel", "tcg"])):
            log.intent("guard")
        self.assertFalse(log.DEFAULT.exists())
        with log.recording(parser.parse_args(["--session", PRIVATE, "--library"])):
            log.observed("service", completed=7, phase=PRIVATE, payload=PRIVATE)
            self.path = Path(json.loads(self.stderr.getvalue())["wifi_journal"])
            self.assertEqual(self.path.parent, log.DEFAULT)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
            self.check_log("active")
        rows = self.check_log("returned")
        self.assertEqual(rows[0]["mode"], "library")
        self.assertEqual(rows[1]["completed"], 7)
        self.assertNotIn("phase", rows[1])
        self.assertIsNone(log.ACTIVE.get())
        with self.assertRaises(FileExistsError), log.recording(self.args()):
            self.fail("must not resume or overwrite another job")
        self.assertEqual(self.check_log("returned"), rows)

    def test_disappearing_process_and_read_only_cli(self):
        child = """
from bench import wifi_receipts as log
from types import SimpleNamespace
import os, sys
with log.recording(SimpleNamespace(journal=sys.argv[1], session=None, accel='tcg', mode='library')):
    log.intent('publication', serial=2, volume=1, attempt=1)
    os._exit(73)
"""
        process = subprocess.run(
            [sys.executable, "-c", child, str(self.path)],
            cwd=ROOT,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(process.returncode, 73)
        before = self.path.read_bytes()
        rows = self.check_log("missing", ["publication"])
        self.assertEqual(rows[-1]["serial"], 2)
        report = self.read_cli()
        self.assertEqual(report.returncode, 2)
        self.assertEqual(json.loads(report.stdout), log.inspect(self.path))
        self.assertEqual(self.path.read_bytes(), before)

    def test_sigint_during_async_work_preserves_cleanup_and_interrupt_status(self):
        child = """
from bench import wifi_receipts as log
from types import SimpleNamespace
import asyncio, signal, sys
async def job():
    args = SimpleNamespace(journal=sys.argv[1], session=None, accel='tcg', mode='command')
    with log.recording(args):
        log.intent('loader')
        try:
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(0)
        finally:
            log.intent('stop')
            log.receipt('stop', stopped=True)
try:
    asyncio.run(job())
except KeyboardInterrupt:
    raise SystemExit(130)
"""
        process = subprocess.run(
            [sys.executable, "-c", child, str(self.path)],
            cwd=ROOT,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(process.returncode, 130)
        rows = self.check_log("interrupted", ["loader"])
        self.assertTrue(rows[-2]["stopped"])

    async def test_driver_return_and_cli_are_distinct_from_trial_success(self):
        outcome = {"alive": False}
        with patch.object(load.wake, "run", return_value=outcome) as driver:
            self.assertEqual(
                await load.run(self.args("--accel", "tcg", "--bare")), outcome
            )
            driver.assert_awaited_once()
        self.assertEqual(self.check_log("returned")[0]["mode"], "bare")
        report = await asyncio.to_thread(self.read_cli)
        self.assertEqual(report.returncode, 0)
        self.assertIsNone(json.loads(report.stdout)["last_cycle"])

    def test_cancellation_masked_by_cleanup_keeps_latest_cycle_separate(self):
        with self.assertRaises(KeyError), log.recording(self.args("--runtime")):
            log.observed("cycle", runtime=False)
            log.observed("stopped", stopped=True)
            log.intent("switch")
            log.receipt("switch", translation_off=True)
            log.observed("restored")
            self.assertEqual(
                log.inspect(self.path)["last_cycle"]["radio_stop"], "observed"
            )
            log.observed("cycle", runtime=True)
            log.intent("loader")
            try:
                raise asyncio.CancelledError()
            finally:
                log.intent("stop")
                raise KeyError(PRIVATE)
        self.check_log("interrupted", ["loader", "stop"])
        self.assertEqual(
            log.inspect(self.path)["last_cycle"],
            {
                "runtime": True,
                "radio_stop": "unknown",
                "translation_off": "unknown",
                "dashboard_restored": "unknown",
            },
        )

    def test_reject_torn_receipt_bad_sequence_extra_fields_and_wrong_identity(self):
        with log.recording(self.args("--library")):
            log.intent("publication", serial=2, volume=1, attempt=1)
            log.receipt("publication", serial=2, volume=1, attempt=1)
        rows = self.check_log("returned")
        line = rows[2]
        prefix = b"".join(self.path.read_bytes().splitlines(keepends=True)[:2])
        for damage, suffix in (
            ({}, b""),
            ({"n": 4}, b"\n"),
            ({"serial": 1}, b"\n"),
            ({"serial": True}, b"\n"),
            ({"attempt": 2}, b"\n"),
            ({"attempt": True}, b"\n"),
            ({"other": PRIVATE}, b"\n"),
            ({"stage": 2}, b"\n"),
        ):
            self.path.write_bytes(prefix + json.dumps(line | damage).encode() + suffix)
            report = log.inspect(self.path)
            self.assertEqual(report["driver"], "damaged")
            self.assertEqual(pending(report), ["publication"])
            self.assertEqual(report["records"], rows[:2])
            self.assertNotIn(PRIVATE, json.dumps(report))
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            log.inspect(self.path)

    def test_unrelated_batch_receipt_does_not_resolve_the_request(self):
        with log.recording(self.args("--resident")):
            log.intent("batch", completed=3, requested=4)
            log.receipt("batch", completed=6, requested=4)
        rows = self.check_log("damaged", ["batch"])
        self.assertEqual(rows[-1]["kind"], "intent")

    def test_full_storage_blocks_new_work_but_never_cleanup(self):
        with self.assertRaises(OSError), log.recording(self.args()):
            log.intent("loader")
            with patch.object(log.os, "fsync", side_effect=OSError(PRIVATE)):
                log.observed("firmware", stage=4)
            for action in log.CLEANUP:
                log.intent(action)
                log.receipt(action)
            with self.assertRaises(OSError):
                log.intent("batch")
        self.check_log("missing", ["loader"])

    def test_failed_intent_sync_prevents_dispatch(self):
        dispatch = Mock()
        with (
            self.assertRaises(OSError),
            log.recording(self.args()),
            patch.object(log.os, "fsync", side_effect=OSError(PRIVATE)),
        ):
            log.intent("guard")
            dispatch()
        dispatch.assert_not_called()
        self.check_log("missing", ["guard"])

    async def cycle_error(self, at, error):
        calls = []

        async def request(offset):
            if offset == 30 and at == "command":
                raise error
            return SimpleNamespace(data=b"")

        async def connect(args, experiment):
            return await experiment(
                None, SimpleNamespace(request=request, retries=0), None, "physical"
            )

        async def trial(op, release, prior, collect):
            calls.append(release)
            if release == "loader":
                await collect(op)
            if release == "switch" and at == "switch":
                raise error
            if release == "switch" and at == "dashboard":
                await collect(op)
                raise error
            return {"stage": 4}, {}

        page = {"stage": 4, "cause": 0, "closed": 2, "faults": 0}
        with (
            patch.object(load.wake, "run", connect),
            patch.object(load.board, "ready", return_value={"generation": 13}),
            patch.object(load.board, "state", return_value={}),
            patch.object(
                load.board, "template", side_effect=[("ring", {}), ("loader", {})]
            ),
            patch.object(load.board, "signed", side_effect=lambda key, raw: raw),
            patch.object(load.wake, "program", return_value=("switch", {})),
            patch.object(load.wake, "prepare", return_value={"private": PRIVATE}),
            patch.object(load.wake, "probe", return_value={"off": "yes"}),
            patch.object(load.board, "trial", trial),
            patch.object(load.reports, "load", side_effect=[{"stage": 2}, page, page]),
            patch.object(load.reports, "alive", return_value=True),
            patch.object(load.reports, "header", return_value={}),
            patch.object(
                load.reports,
                "command_report",
                return_value={"passed": True, "faults": 0},
            ),
            patch.object(
                load, "stop_loader", side_effect=error if at == "stop" else None
            ) as stop,
            patch.object(load.asyncio, "sleep", AsyncMock()),
        ):
            expected = load.Unfinished if isinstance(error, ValueError) else type(error)
            with self.assertRaises(expected):
                await load.run(self.args("--session", PRIVATE, "--command"))
            stop.assert_awaited_once()
        self.assertEqual(calls, ["ring", "loader", "switch"])

    async def test_failed_command_preserves_earlier_observations_and_cleanup(self):
        for error, state in (
            (ValueError(PRIVATE), "failed"),
            (KeyError(PRIVATE), "failed"),
            (KeyboardInterrupt(), "interrupted"),
            (asyncio.CancelledError(), "interrupted"),
        ):
            with self.subTest(error=type(error).__name__):
                await self.cycle_error("command", error)
                rows = self.check_log(state, ["loader"])
                self.assertTrue(any(r.get("closed") == 2 for r in rows))
                self.assertTrue(any(r.get("stopped") for r in rows))
                self.assertTrue(rows[-2]["translation_off"])
                self.path.unlink()

    async def test_interruption_during_cleanup_does_not_claim_shutdown(self):
        await self.cycle_error("switch", KeyboardInterrupt())
        rows = self.check_log("interrupted", ["switch"])
        self.assertTrue(any(r.get("passed") for r in rows))
        self.assertFalse(any(r.get("translation_off") for r in rows))
        self.path.unlink()
        await self.cycle_error("stop", KeyError(PRIVATE))
        rows = self.check_log("failed", ["loader", "stop"])
        self.assertTrue(rows[-2]["translation_off"])

    async def test_off_observation_survives_interrupted_dashboard_return(self):
        await self.cycle_error("dashboard", KeyboardInterrupt())
        self.check_log("interrupted", ["switch"])
        cycle = log.inspect(self.path)["last_cycle"]
        self.assertEqual(cycle["radio_stop"], "observed")
        self.assertEqual(cycle["translation_off"], "observed")
        self.assertEqual(cycle["dashboard_restored"], "unknown")

    async def test_batch_completion_survives_missing_timing_readback(self):
        before = {"phase": service.IDLE, "commands": 0, "completed": 0, "active_ms": 0}
        after = {
            "phase": service.IDLE,
            "commands": 1,
            "completed": 1,
            "requested": 1,
            "active_ms": 1,
            "tx": 1,
            "done": 1,
        }
        op = SimpleNamespace(request=AsyncMock(side_effect=[None, KeyError(PRIVATE)]))
        with (
            self.assertRaises(KeyError),
            log.recording(self.args("--resident")),
            patch.object(service, "status", return_value=after),
        ):
            await service.batch(op, before, 1)
        rows = self.check_log("failed")
        self.assertEqual((rows[-2]["name"], rows[-2]["completed"]), ("batch", 1))

    async def test_publication_commit_is_distinct_from_receipt_and_delivery(self):
        data = bytes(book.SIZE)
        metadata = {"sha256": sha256(data).hexdigest(), "revision": PRIVATE}
        op = SimpleNamespace(request=AsyncMock(side_effect=OSError(PRIVATE)))
        with (
            self.assertRaises(OSError),
            log.recording(self.args("--handbook")),
            patch.object(book, "request", return_value={"tx": 1}),
            patch.object(
                book,
                "counters",
                return_value={"commits": 1, "sends": 1, "seen": 0, "missed": 1},
            ),
        ):
            await book.receive(op, data, metadata, {})
        rows = self.check_log("failed", ["publication"])
        self.assertEqual((rows[-2]["name"], rows[-2]["seen"]), ("committed", 0))
        self.assertNotIn(metadata["sha256"], self.path.read_text())
        self.path.unlink()

        state = {"completed": 1}
        row = {"serial": 2, "tip": PRIVATE, "attempts": [{"book": {"seen": 1}}]}
        with (
            self.assertRaises(KeyError),
            log.recording(self.args("--library")),
            patch.object(service, "emit"),
            patch.object(book, "receive", return_value={"batch_us": 3, "active_ms": 2}),
            patch.object(library.join, "application_report", return_value={}),
            patch.object(library, "card", side_effect=KeyError(PRIVATE)),
        ):
            await library.deliver(
                op, None, state, [(), (data, metadata)], "reference", row
            )
        rows = self.check_log("failed")
        self.assertEqual(
            (rows[-2]["name"], rows[-2]["serial"], rows[-2]["volume"]),
            ("delivered", 2, 1),
        )
