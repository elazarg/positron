"""A PAD2 report receipt can describe a past state accurately."""

import json
import struct
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

from bench.operator import report_age
from harness.cockpit import render
from tests.git_history import require_revision
from tools import (
    touch_boot,
    touch_desktop,
    touch_observer,
    touch_receiver,
    touch_startup,
)
from tools.boot_cycle import build


def report(held, retried):
    return SimpleNamespace(
        data=struct.pack("<11I", 2, held, *([0] * 9)), retried_report=retried
    )


class Selection(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_new_sample_answers_for_the_current_selection(self):
        ask = AsyncMock(side_effect=[report(1, True), report(0, False)])
        state = await render.focus(SimpleNamespace(request=ask))
        self.assertEqual(state["held"], 0)
        self.assertEqual(ask.await_args_list, [call(offset=20)] * 2)

    async def test_another_retry_leaves_the_selection_unresolved(self):
        ask = AsyncMock(side_effect=[report(1, True), report(1, True)])
        with self.assertRaisesRegex(ValueError, "Current selection unknown"):
            await render.focus(SimpleNamespace(request=ask))
        self.assertEqual(ask.await_args_list, [call(offset=20)] * 2)


class ReportAge(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(report_age.ARCHIVE.read_text())

    def test_recompute_guests_from_training_and_observations(self):
        self.assertEqual(
            report_age.score(self.data),
            {"guests": 4, "retrieved": 12, "outdated": 8, "predicted": 12},
        )

    def test_reject_wrong_build_missing_guest_and_incomplete_comparison(self):
        for mutate in (
            lambda d: d["services"].pop("plot"),
            lambda d: d.update(receiver=touch_observer.MANAGED_SOURCE),
            lambda d: d["guests"].pop(),
            lambda d: d["guests"][3].update(training_sha256=""),
            lambda d: d["guests"][0]["cases"][1]["before"].update(held=0),
            lambda d: d["guests"][0]["cases"][2].update(forecast=None),
            lambda d: d["guests"][0]["cases"][0]["passive"].pop(),
            lambda d: d["guests"][0]["cases"][0]["retry"].update(held=1),
            lambda d: d["guests"][0]["cases"][1]["during_loss"].update(label="P LIVE"),
            lambda d: d["guests"][1]["cases"][0]["fresh"].update(sequence=4),
        ):
            with self.subTest(mutate=mutate):
                row = deepcopy(self.data)
                mutate(row)
                with self.assertRaises(ValueError):
                    report_age.score(row)

    def test_published_desktop_and_guest_preview_have_distinct_receivers(self):
        require_revision(self, touch_receiver.RECEIVER)
        require_revision(self, touch_startup.PRELOAD_REV)
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            touch_receiver.source_tree(work)
            touch_startup.configure(work, preload=True)
            prior, app = touch_desktop.sources(work, managed=True)
            boot, current = touch_desktop.sources(work, managed=True, sequenced=True)
        self.assertEqual(app, current)
        name = "touch/session.c"
        self.assertEqual({k for k in boot if prior[k] != boot[k]}, {name})
        self.assertIn(b"PAD1", prior[name])
        self.assertEqual(sha256(boot[name]).hexdigest(), self.data["session"])
        self.assertEqual(touch_boot.line_count(boot, current), self.data["lines"])
        self.assertNotIn(self.data["receiver"], touch_observer.DASHBOARD_RECEIVERS)

    def test_every_service_in_the_link_map_keeps_its_address(self):
        rows = [f"1 {k} {v + 0x140000000:x} file.obj" for k, v in build.ABI.items()]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "dashboard.map")
            path.write_text("\n".join(rows))
            self.assertEqual(build.check_layout(path), build.ABI)
            for bad in (rows[:-1], [*rows[:-1], "1 wrapper 140000000 file.obj"]):
                path.write_text("\n".join(bad))
                with self.assertRaisesRegex(ValueError, "layout"):
                    build.check_layout(path)
