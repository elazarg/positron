"""A derived copy is distinct from saving the draft, including after cancellation."""

import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from harness.counts import REPORT, keep_report
from harness.monitor.workspace import report
from harness.workspace import Snapshot, Workspace
from harness.worlds.native import attach
from harness.worlds.native.__main__ import terminal
from tests.test_text_stats import Fake

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "bench/results/workspace"


class Reports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "Notes"
        self.w = Workspace()
        self.addCleanup(self.w.close)
        attach(self.w, "folder", self.path)
        self.store = self.w.stores["folder"]

    def commands(self, lines):
        normal, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(normal), redirect_stderr(errors):
            status = terminal(self.w, lines, False)
        return status, normal.getvalue(), errors.getvalue()

    def test_missing_folder_or_cancelled_request_has_no_effect(self):
        self.w.detach("folder")
        with self.assertRaisesRegex(ValueError, "Attach storage"):
            keep_report(self.w, b"first")
        attach(self.w, "folder", self.path)
        job = keep_report(self.w, b"selected")
        proposal = job.propose()
        job.cancel()
        self.assertFalse(job.apply(proposal))
        self.assertEqual(list(self.path.iterdir()), [])

    def test_incorrect_service_falls_back_to_checked_local_report(self):
        fake = Fake()
        self.w.statistics.attach("service", fake)
        fake.wrong = True
        item = keep_report(self.w, "月".encode()).advance()
        self.assertTrue(fake.closed)
        self.assertEqual(item, Snapshot("folder", 1, b"1 character\n1 line\n", REPORT))
        repeated = keep_report(self.w, b"X").advance()
        self.assertEqual(repeated, item)
        self.assertEqual(self.store.probe().head, 1)
        self.assertEqual(self.w.load("folder").product, "draft")

    def test_replacement_service_never_receives_frozen_draft(self):
        first, second = Fake(), Fake()
        self.w.statistics.attach("service", first)
        job = keep_report(self.w, b"abc")
        proposal = job.propose()
        self.w.statistics.attach("service", second)
        second.seen.clear()
        job.apply(proposal)
        self.assertEqual(job.advance().data, b"3 characters\n1 line\n")
        self.assertEqual(second.seen, [])

    def test_manual_check_of_identical_bytes_does_not_save_draft(self):
        # Its own statistics happen to be exactly this text.
        same = b"22 characters\n2 lines\n"
        with patch.object(self.store, "read", side_effect=OSError):
            job = keep_report(self.w, same)
            self.assertIsNone(job.advance())
        self.assertEqual(self.w.pending, Snapshot("folder", 1, same, REPORT))
        job.cancel()
        view = report(len(same), workspace=self.w, names={"folder": "Notes"})
        self.assertEqual((view.now, view.next), ("Report unverified", "Check report"))
        self.assertEqual(self.w.reconcile().product, REPORT)
        self.assertEqual(self.w.save(same).product, "draft")
        self.assertEqual(self.store.probe().head, 1)

    def test_terminal_preserves_saved_note_across_verified_counts(self):
        status, out, errors = self.commands(["set old", "save", "keep-counts", "quit"])
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("Verified counts in folder revision 2", out)
        self.assertEqual(self.w.load("folder", 1).data, b"old")
        self.assertEqual(self.w.load("folder", 2).data, b"3 characters\n1 line\n")

    def test_terminal_open_warns_after_checking_pending_report(self):
        def lines():
            yield "set sample"
            with patch.object(self.store, "read", side_effect=OSError):
                yield "keep-counts"
            yield "cancel"
            yield "append later"
            yield "status"
            yield "check"
            yield "open folder"
            yield "show"
            yield "quit!"

        status, out, errors = self.commands(lines())
        self.assertEqual(status, 1)
        self.assertIn("Verified counts in folder revision 1", out)
        self.assertIn("sample\nlater", out)
        self.assertIn("Unsaved changes", errors)
        self.assertEqual(self.store.read(1), b"6 characters\n1 line\n")

    @unittest.skipUnless(sys.platform == "linux", "Opt-in restart owner")
    def test_request_never_uses_draft_journal(self):
        from harness.worlds.native.recovery import RecoveringWorkspace

        journal = self.path.parent / "editor.sqlite"
        other = self.path.parent / "Report"
        with closing(RecoveringWorkspace(other, journal)) as w:
            away = other.rename(self.path.parent / "away")
            job = keep_report(w, b"queued")
            self.assertIsNone(job.advance())
            self.assertIn(REPORT, job.outputs)
            self.assertIsNone(w.journal.current)
            away.rename(other)
        with closing(RecoveringWorkspace(other, journal)) as w:
            self.assertIsNone(w.restored)
            self.assertIsNone(w.deferred)
            self.assertEqual(w.offers["folder"].head, 0)


class Results(unittest.TestCase):
    def test_recorded_reports(self):
        data = json.loads((EVIDENCE / "reports.json").read_text())
        self.assertEqual(
            [r["readback"] for r in data["interruptions"]], ["automatic", "manual"]
        )
        for row in data["interruptions"]:
            self.assertTrue(
                row["edited_during_count"] and row["counter_stopped_before_put"]
            )
            self.assertEqual(
                (row["service_calls"], row["writes"], row["reads"]), (1, 1, 1)
            )
            self.assertEqual(row["reopened"], {"files": 1, "match": True})
            self.assertEqual(row["draft"], "In memory")
            self.assertEqual(row["caret"], "3.5")
            self.assertEqual(row["selection"], ["3.0", "3.5"])
        self.assertTrue(all(data["history"].values()))
        chrome = json.loads((EVIDENCE / "chrome.json").read_text())
        self.assertEqual(chrome["offline_page_requests"], 0)
        result = chrome["count_reports"]
        self.assertEqual(
            (result["queued_tab_revision"], result["browser_revision"]), (2, 4)
        )
        self.assertTrue(all(result.values()))

    @unittest.skipUnless(
        sys.platform == "linux" and shutil.which("xvfb-run") and shutil.which("xauth"),
        "Tk virtual display",
    )
    def test_real_window(self):
        try:
            import tkinter  # noqa: F401
        except ImportError:
            self.skipTest("Tk required")
        data = subprocess.check_output(
            ["xvfb-run", "-a", sys.executable, "-m", "bench.report_workspace"],
            cwd=ROOT,
            timeout=45,
        )
        self.assertEqual(
            json.loads(data), json.loads((EVIDENCE / "reports.json").read_text())
        )
