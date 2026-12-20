"""What active program, if any, can use a recovered report?"""

import io
import json
import os
import struct
import tempfile
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

from bench import wifi_board as driver
from bench import wifi_receipts as journal
from bench.operator import report_owner as experiment
from harness import x86_ble as ble
from harness import x86_touch as touch

LOADER = struct.pack("<4I32s", 27, 1, 0, 1, bytes([1]) * 32)
DASHBOARD = struct.pack("<4I32s", 13, 0, 0, 1, bytes([2]) * 32)


def state(data, *, retry=False, seq=14, receipt=b"test receipt"):
    return SimpleNamespace(data=data, retried_report=retry, next=seq, receipt=receipt)


def trial(*responses):
    return driver.TrialReports(
        SimpleNamespace(request=AsyncMock(side_effect=responses)), LOADER
    )


class Owner(unittest.IsolatedAsyncioTestCase):
    async def test_a_recovered_version_can_match_an_obsolete_starting_record(self):
        reply = state(struct.pack("<I", 27), retry=True)
        for current in (LOADER, DASHBOARD):
            op = SimpleNamespace(
                request=AsyncMock(side_effect=[state(LOADER), reply, state(current)])
            )
            if current == LOADER:
                self.assertEqual((await touch.active_revision(op))["generation"], 27)
            else:
                with self.assertRaisesRegex(ValueError, "Recovered version"):
                    await touch.active_revision(op)
            self.assertEqual(
                op.request.await_args_list,
                [call(offset=13), call(offset=14), call(offset=13)],
            )

    async def test_ordinary_read_and_earlier_receiver_make_one_request(self):
        for answer in (state(b"current"), SimpleNamespace(data=b"earlier")):
            link = trial(answer)
            self.assertIs(await link.request(offset=25), answer)
            link.operator.request.assert_awaited_once_with(offset=25)

    async def test_same_receipt_and_same_owner_can_continue(self):
        cached, fresh = state(b"earlier", retry=True), state(b"now", seq=15)
        link = trial(cached, state(LOADER), fresh)
        self.assertIs(await link.request(offset=25), cached)
        self.assertIs(await link.request(offset=26), fresh)
        self.assertEqual(
            link.operator.request.await_args_list,
            [call(offset=25), call(offset=13), call(offset=26)],
        )

    async def test_changed_owner_receipt_and_sequence_all_close_the_channel(self):
        cached = state(b"earlier", retry=True)
        for current in (
            state(DASHBOARD),
            state(LOADER, seq=15),
            state(LOADER, receipt=b"other"),
        ):
            link = trial(cached, current)
            with self.assertRaises(driver.TrialEnded) as stopped:
                await link.request(ble.SYNC, 25)
            self.assertIs(stopped.exception.reply, cached)
            self.assertIs(stopped.exception.resident, current)
            self.assertEqual(stopped.exception.page, 25)
            with self.assertRaises(ValueError):
                await link.request(offset=27)
            self.assertEqual(link.operator.request.await_count, 2)

    async def test_unsuccessful_readback_cannot_restore_authority(self):
        link = trial(state(b"old", retry=True), ConnectionError("unknown"))
        with self.assertRaises(ConnectionError):
            await link.request(offset=27)
        self.assertFalse(link.active)
        with self.assertRaises(ValueError):
            await link.request(ble.PAD_UPDATE, 65533)
        self.assertEqual(link.operator.request.await_count, 2)

    @unittest.skipUnless(os.name == "posix", "POSIX journal")
    async def test_receipt_survives_without_promoting_uncertain_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt"
            args = SimpleNamespace(journal=path, session=None, accel="tcg", bare=False)
            link = trial(state(b"raw observation", retry=True), state(DASHBOARD))
            with (
                redirect_stderr(io.StringIO()),
                self.assertRaises(driver.TrialEnded),
                journal.recording(args),
            ):
                journal.intent("loader")
                await link.request(offset=27)
                journal.receipt("loader")
            result = journal.inspect(path)
            self.assertEqual(result["driver"], "failed")
            self.assertEqual(
                [x["name"] for x in result["dispatch_or_result_unknown"]], ["loader"]
            )
            self.assertEqual(
                result["records"][2:4],
                [
                    {
                        "n": 3,
                        "kind": "observed",
                        "name": "recovered_report",
                        "page": 27,
                        "generation": 27,
                        "sequence": 14,
                    },
                    {
                        "n": 4,
                        "kind": "observed",
                        "name": "report_owner",
                        "confirmed": False,
                    },
                ],
            )
            for marker in (
                b"raw observation",
                b"test receipt",
                DASHBOARD.hex().encode(),
            ):
                self.assertNotIn(marker, path.read_bytes())


class Archive(unittest.TestCase):
    def setUp(self):
        self.report = json.loads(experiment.ARCHIVE.read_bytes())

    def test_both_guest_matrices_recount_each_prefix(self):
        first = json.loads(experiment.ARCHIVE.with_name("before.json").read_bytes())
        expected = {"trials": 20, "driver_active": 40, "recovered_after_return": 16}
        self.assertEqual(
            experiment.score(first, baseline=True), expected | {"caller_stopped": None}
        )
        self.assertEqual(
            experiment.score(self.report), expected | {"caller_stopped": 16}
        )
        with self.assertRaises((ValueError, KeyError)):
            experiment.score(first)

    def test_no_second_dispatch_late_ownership_or_missing_coverage(self):
        for change in (
            "second",
            "prefix",
            "owner",
            "next",
            "after",
            "card",
            "missing",
            "stopped",
        ):
            report = deepcopy(self.report)
            guest = report["guests"][0]
            case = guest["cases"][-1]
            result = case["reports"][-1]
            match change:
                case "second":
                    result["attempts"] = 3
                case "prefix":
                    case["reports"].pop(0)
                case "owner":
                    result["resident"] = case["reports"][0]["resident"]
                case "next":
                    result["next"] += 1
                case "after":
                    case["after"]["sequence"] += 1
                case "card":
                    case["after"]["pin"] = 3
                case "missing":
                    report["guests"].pop()
                case "stopped":
                    case["stopped_at"] = None
            with self.subTest(change=change), self.assertRaises(ValueError):
                experiment.score(report)
