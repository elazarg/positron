"""Portability checks against the same public trace and the Web Storage adapter."""

import json
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bench.keep_replay import EXPECTED, replay
from harness.keep import Keep
from harness.workspace import Workspace
from harness.worlds.native import Folder
from tests.test_native_world import Memory
from tests.test_tab_world import BROWSER, SESSION, Area
from worlds.tab.storage import PREFIX, WebStorage

ROOT = Path(__file__).resolve().parents[1]


class Portability(unittest.TestCase):
    def setUp(self):
        self.world = Workspace()
        self.addCleanup(self.world.close)
        self.window = SimpleNamespace(localStorage=Area(), sessionStorage=Area())

    def test_matching_tab_revision_needs_sufficient_lifetime(self):
        self.window.sessionStorage.rows[PREFIX + "00000001"] = "same"
        self.world.attach("session", WebStorage(self.window, SESSION))
        job = Keep(self.world, b"same", ("session",), reopen=True)
        self.assertIsNone(job.advance())
        self.assertIn("fresh workspace", job.reason)
        job.cancel()
        local = Keep(self.world, b"same", ("session",)).advance()
        self.assertEqual(local.revision, 1)
        self.assertEqual(len(self.window.sessionStorage.rows), 1)

    def test_lifetime_can_change_before_append_or_reconciliation(self):
        store = Memory()
        probe = store.probe
        eligible = True
        store.probe = lambda: replace(probe(), reopen=eligible)
        self.world.attach("store", store)
        job = Keep(self.world, b"A", ("store",), reopen=True)
        stale = job.propose()
        eligible = False
        self.assertFalse(job.apply(stale))
        self.assertEqual(store.rows, [])
        eligible = True
        self.assertTrue(job.apply(job.propose()))
        eligible = False
        self.assertIsNone(job.advance())
        self.assertEqual(job.status, "unknown")
        self.assertIsNotNone(self.world.pending)
        eligible = True
        self.assertEqual(job.advance().data, b"A")
        self.assertEqual(store.rows, [b"A"])

    def test_lifetime_can_change_before_reusing_a_matching_head(self):
        store = Memory()
        store.rows = [b"A"]
        self.world.attach("store", store)
        job = Keep(self.world, b"A", ("store",), reopen=True)
        with patch.object(
            store, "probe", return_value=replace(store.probe(), reopen=True)
        ):
            proposal = job.propose()
        self.assertEqual(proposal.action.operation, "read")
        job.apply(proposal)
        self.assertIsNone(job.result)
        self.assertTrue(job.active)

    def test_manual_check_preserves_lifetime_after_stopping_automatic_checks(self):
        store = Memory()
        probe = store.probe
        self.world.attach("store", store)
        job = Keep(self.world, b"A", ("store",), reopen=True)
        with patch.object(store, "probe", return_value=replace(probe(), reopen=True)):
            self.assertTrue(job.apply(job.propose()))
        job.cancel()
        with self.assertRaisesRegex(ValueError, "fresh workspace"):
            self.world.reconcile()
        self.assertIsNotNone(self.world.pending)
        with patch.object(store, "probe", return_value=replace(probe(), reopen=True)):
            self.assertEqual(self.world.reconcile().data, b"A")
        self.assertEqual(self.world.save(b"B").data, b"B")

    def test_web_storage_replay_matches_all_three_recordings(self):
        report = json.loads(
            (ROOT / "bench/results/workspace/portable.json").read_text()
        )
        trial = replay(
            WebStorage(self.window, BROWSER), WebStorage(self.window, SESSION)
        )
        self.assertEqual(
            self.window.localStorage.rows, {PREFIX + "00000001": EXPECTED.decode()}
        )
        for name in ("folder", "rv64", "browser"):
            row = report[name]
            self.assertEqual(row["decisions"], trial["decisions"])
            self.assertEqual((row["reads"], row["writes"]), (1, 1))
            self.assertTrue(row["reopened"] and row["stale_proposal_rejected"])
        self.assertTrue(report["browser"]["matching_temporary_copy_excluded"])
        self.assertEqual(report["browser"]["offline_requests"], 0)
        self.assertEqual(report["rv64"]["guest_boots"], 2)

    @unittest.skipUnless(os.name == "posix", "Directory descriptors")
    def test_moved_folder_waits_for_the_original_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            original, moved = Path(tmp) / "folder", Path(tmp) / "moved"
            self.world.attach("F", Folder(original))
            job = Keep(self.world, b"A", ("F",), reopen=True)
            original.rename(moved)
            original.mkdir()
            self.assertIsNone(job.advance())
            self.assertEqual(list(original.iterdir()), [])
            self.assertEqual(list(moved.iterdir()), [])
            original.rmdir()
            moved.rename(original)
            self.assertEqual(job.advance().data, b"A")

    @unittest.skipUnless(
        os.getenv("POSITRON_NO_QEMU") != "1"
        and shutil.which("qemu-system-riscv64")
        and (ROOT / "build/workloads/record-store.elf").is_file(),
        "Requires QEMU record service",
    )
    def test_guest_image_changed_during_attachment(self):
        from harness.worlds.native.guest import Records

        with tempfile.TemporaryDirectory() as tmp:
            original, moved = Path(tmp) / "test.img", Path(tmp) / "moved.img"
            self.world.attach("guest", Records(original))
            job = Keep(self.world, b"A", ("guest",), reopen=True)
            original.rename(moved)
            original.touch()
            self.assertIsNone(job.advance())
            self.assertEqual(self.world.offers["guest"].head, 0)
            moved.replace(original)
            self.assertEqual(job.advance().data, b"A")
            self.world.detach("guest")
