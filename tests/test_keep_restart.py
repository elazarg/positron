"""Linux selection recovery. No external controller, VM or physical hardware."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from harness.worlds.native.folders import MARKER
from harness.worlds.native.linux import Folder
from harness.worlds.native.recovery import RecoveringWorkspace

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = ROOT / "bench/results/workspace/restart.json"


@unittest.skipUnless(sys.platform == "linux", "Linux owner")
class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.folder = self.path / "notes"
        self.away = self.path / "away"
        self.db = self.path / "owner" / "private.sqlite"

    def start(self):
        return RecoveringWorkspace(self.folder, self.db)

    def test_no_implicit_journal_or_folder_marker(self):
        with closing(Folder(self.folder)) as store:
            store.put(1, b"regular")
        self.assertFalse(self.db.exists())
        self.assertEqual(os.listdir(self.folder), [Folder.filename(1)])

    def test_fsid_rechecked_at_the_same_directory(self):
        with (
            patch("os.fstatvfs", return_value=SimpleNamespace(f_fsid=7)),
            closing(self.start()) as w,
        ):
            w.queue(b"alpha")
            self.assertTrue(w.destination.expected.startswith("fs:7:"))
        with (
            patch("os.fstatvfs", return_value=SimpleNamespace(f_fsid=8)),
            closing(self.start()) as w,
        ):
            self.assertEqual(w.restored, b"alpha")
            self.assertIsNone(w.deferred.advance())
            self.assertEqual(os.listdir(self.folder), [MARKER])
            with patch("os.fstatvfs", return_value=SimpleNamespace(f_fsid=7)):
                self.assertEqual(w.deferred.advance().data, b"alpha")

    def test_legacy_device_and_unavailable_fsid(self):
        with (
            patch("os.fstatvfs", return_value=SimpleNamespace(f_fsid=0)),
            closing(self.start()) as w,
        ):
            w.queue(b"alpha")
            self.assertTrue(
                w.destination.expected.startswith(f"{self.folder.stat().st_dev}:")
            )
        # Older records only carry a device number and cannot compare filesystems.
        with (
            patch("os.fstatvfs", side_effect=AssertionError("Changed identity scheme")),
            closing(self.start()) as w,
        ):
            self.assertEqual(w.deferred.advance().data, b"alpha")

    def test_refuse_nontext_destination_before_opening_store(self):
        with closing(self.start()) as w:
            w.queue(b"alpha")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE queued_copy_v1 SET folder=?", (b"invalid",))
            db.commit()
        with self.assertRaisesRegex(ValueError, "Unreadable recovery record"):
            self.start()
        self.assertEqual(os.listdir(self.folder), [MARKER])

    def test_sync_sees_only_final_names_even_on_conflict(self):
        snapshots = []
        with closing(Folder(self.folder)) as store:
            sync = store._sync_directory

            def observe():
                snapshots.append(sorted(os.listdir(store.fd)))
                sync()

            with patch.object(store, "_sync_directory", observe):
                store.probe()
                store.put(1, b"first")
                with self.assertRaises(FileExistsError):
                    store.put(1, b"second")
            self.assertEqual(store.read(1), b"first")
            self.assertEqual((self.folder / store.filename(1)).stat().st_nlink, 1)
        self.assertEqual(snapshots, [[], [Folder.filename(1)], [Folder.filename(1)]])

    def test_failed_final_sync_is_reported_without_temp_names(self):
        with closing(Folder(self.folder)) as store:
            with patch.object(
                store, "_sync_directory", side_effect=OSError("failed sync")
            ):
                self.assertEqual(store.probe().remaining, 0)
                with self.assertRaises(OSError):
                    store.put(1, b"first")
            self.assertEqual(os.listdir(self.folder), [store.filename(1)])
            self.assertEqual(store.read(1), b"first")

    def test_quiet_close_is_not_cancellation(self):
        with closing(self.start()) as w:
            self.folder.rename(self.away)
            first = w.queue(b"alpha")
            self.assertIsNone(first.advance())
            with self.assertRaisesRegex(ValueError, "progress"):
                w.queue(b"beta")
            self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
            self.assertEqual((self.away / MARKER).stat().st_mode & 0o777, 0o600)
        with closing(self.start()) as w:
            self.assertEqual(w.restored, b"alpha")
            self.assertIsNone(w.deferred.advance())
            self.assertFalse(self.folder.exists())
            self.away.rename(self.folder)
            self.assertEqual(w.deferred.advance().data, b"alpha")
            self.assertIsNone(w.journal.current)
            with self.assertRaises(ValueError):
                w.detach("folder")

    def test_replacement_at_same_path_even_with_copied_marker(self):
        with closing(self.start()) as w:
            w.queue(b"alpha")
            self.folder.rename(self.away)
        self.folder.mkdir()
        (self.folder / MARKER).write_bytes((self.away / MARKER).read_bytes())
        with closing(self.start()) as w:
            self.assertIsNone(w.deferred.advance())
            self.assertEqual(os.listdir(self.folder), [MARKER])
            (self.folder / MARKER).unlink()
            self.folder.rmdir()
            self.away.rename(self.folder)
            marker = self.folder / MARKER
            original = marker.read_bytes()
            marker.write_bytes(b"y" * 16)
            self.assertIsNone(w.deferred.advance())
            marker.write_bytes(original)
            self.assertEqual(w.deferred.advance().revision, 1)

    def test_only_queued_copy_uses_journal(self):
        with closing(self.start()) as w:
            w.save(b"original")
            self.assertIsNone(w.journal.current)
            self.assertEqual(w.queue(b"original").advance().revision, 1)
            self.assertIsNone(w.journal.current)
            self.assertEqual(w.queue(b"later").advance().revision, 2)
            self.assertIsNone(w.journal.current)
        with closing(self.start()) as w:
            self.assertIsNone(w.restored)

    def test_check_save_survives_an_unreachable_or_replaced_folder(self):
        with closing(self.start()) as w:
            put = w.destination.put

            def lose_reply(number, data):
                put(number, data)
                raise TimeoutError("reply lost")

            with patch.object(w.destination, "put", side_effect=lose_reply) as calls:
                with self.assertRaisesRegex(RuntimeError, "unverified"):
                    w.save(b"sun")
                attempt = w.pending
                self.folder.rename(self.away)
                for replaced in (False, True):
                    if replaced:
                        self.folder.mkdir()
                    with self.assertRaisesRegex(ValueError, "original folder"):
                        w.reconcile()
                    self.assertIs(w.pending, attempt)
                    self.assertIsNone(w.offers["folder"].head)
                    with self.assertRaisesRegex(ValueError, "original folder"):
                        w.load("folder")
                    with self.assertRaisesRegex(ValueError, "Check folder revision 1"):
                        w.save(b"sunrise")
                self.folder.rmdir()
                self.away.rename(self.folder)
                self.assertIs(w.reconcile(), attempt)
                self.assertEqual(w.load("folder").data, b"sun")
                calls.assert_called_once_with(1, b"sun")
            self.assertIsNone(w.pending)
            self.assertIsNone(w.journal.current)

    def test_observed_empty_folder_still_settles_a_missing_save(self):
        with closing(self.start()) as w:
            with (
                patch.object(w.destination, "put", side_effect=TimeoutError),
                self.assertRaisesRegex(RuntimeError, "unverified"),
            ):
                w.save(b"sun")
            self.assertIsNone(w.reconcile())
            self.assertEqual(w.offers["folder"].head, 0)
            self.assertIsNone(w.pending)

    def test_window_rechecks_active_request_after_exception(self):
        from harness.worlds.native.window import Editor

        # Drive the actual Tk completion callbacks without needing a display.
        with closing(self.start()) as w:
            w.save(b"sun")
            request = w.queue(b"sun")
            editor = Editor.__new__(Editor)
            editor.workspace = w
            editor.busy, editor.recheck, editor.delay = False, None, 1000
            editor.root, editor.worker = Mock(), Mock()
            editor.render, editor.start_next = Mock(), Mock()
            editor.verified, editor.feedback = Mock(), Mock()
            editor.keep_buttons, editor.earlier_buttons, editor.rows = {}, {}, {}
            editor.publish = editor.refresh = editor.provider = Mock()
            editor.measure = editor.report_button = Mock()
            events = []
            editor.root.after.side_effect = lambda ms, cb: events.append((ms, cb)) or 1

            def immediate(fn):
                future = Future()
                try:
                    future.set_result(fn())
                except OSError as error:
                    future.set_exception(error)
                return future

            editor.worker.submit.side_effect = immediate
            with patch.object(w.journal, "set", side_effect=OSError("busy")):
                editor.check_copy()
                events.pop(0)[1]()
                self.assertTrue(request.active)
                self.assertEqual(events, [(1000, editor.check_copy)])
                self.assertEqual(
                    editor.feedback.configure.call_args.kwargs["text"], "busy"
                )
            events.pop(0)[1]()
            events.pop(0)[1]()
            editor.verified.assert_called_once_with(request.result)
            self.assertEqual(request.result.revision, 1)
            self.assertFalse(request.active)
            self.assertFalse(events)

    def test_issue_is_durable_before_put(self):
        with closing(self.start()) as w:
            request = w.queue(b"alpha")

            def put(number, data):
                self.assertEqual(w.journal.current.slot, number)
                self.assertEqual(w.journal.current.data, data)
                raise TimeoutError("unknown")

            with patch.object(w.destination, "put", put):
                self.assertIsNone(request.advance())
            self.assertEqual(w.pending.revision, 1)
        with closing(self.start()) as w:
            self.assertIsNone(w.deferred.advance())
            self.assertFalse(w.deferred)
            self.assertTrue(w.journal.current.stopped)
        with closing(self.start()) as w:
            self.assertEqual(w.restored, b"alpha")
            self.assertFalse(w.pending or w.deferred)
            self.assertEqual(os.listdir(self.folder), [MARKER])

    def test_dismiss_is_only_for_finished_checks(self):
        with closing(self.start()) as w:
            request = w.queue(b"A")
            with self.assertRaises(ValueError):
                w.journal.dismiss()
            with patch.object(w.destination, "put", side_effect=TimeoutError):
                request.advance()
            request.cancel()
            with self.assertRaises(ValueError):
                w.journal.dismiss()
            self.assertIsNone(w.reconcile())
            self.assertTrue(w.journal.review)
        result = self.cli("dismiss", "show", "quit!")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Draft unchanged.", result.stdout)
        self.assertIn("A", result.stdout.splitlines())
        with closing(self.start()) as w:
            self.assertIsNone(w.restored)

    def test_failed_clear_cannot_report_an_old_match(self):
        with closing(self.start()) as w:
            w.save(b"selected")
            request = w.queue(b"selected")
            with (
                patch.object(w.journal, "set", side_effect=OSError),
                self.assertRaises(OSError),
            ):
                request.advance()
            self.assertTrue(request.active)
            self.assertIsNone(request.result)
            self.assertEqual(request.advance().revision, 1)

    def test_stopped_check_is_manual_after_restart(self):
        with closing(self.start()) as w:
            request = w.queue(b"A")
            with patch.object(w.destination, "read", side_effect=OSError):
                request.advance()
            request.cancel()
        with closing(self.start()) as w:
            self.assertIsNone(w.deferred)
            self.assertEqual(w.pending.revision, 1)
            self.assertEqual(w.reconcile().data, b"A")
            self.assertIsNone(w.journal.current)

    def test_record_failure_blocks_writing(self):
        with closing(self.start()) as w:
            request = w.queue(b"alpha")
            with (
                patch.object(w.journal, "set", side_effect=OSError),
                patch.object(w.destination, "put") as put,
            ):
                self.assertIsNone(request.advance())
                put.assert_not_called()
                self.assertIsNone(w.pending)
            self.assertEqual(request.advance().revision, 1)

    def test_record_failure_at_readback_preserves_attempt(self):
        with closing(self.start()) as w:
            request = w.queue(b"alpha")
            request.apply(request.propose())
            with patch.object(w.journal, "set", side_effect=OSError):
                self.assertIsNone(request.advance())
                self.assertEqual(w.pending.revision, 1)
            with patch.object(w.destination, "put") as put:
                self.assertEqual(request.advance().revision, 1)
                put.assert_not_called()

    def test_busy_or_unrelated_database_never_changes_store(self):
        with closing(self.start()) as w:
            w.queue(b"text")
            with self.assertRaisesRegex(ValueError, "busy"):
                self.start()
        self.db.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            self.start()
        db = self.path / "unrelated"
        with closing(sqlite3.connect(db)) as other:
            other.execute("create table project (name text)")
            other.commit()
        db.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "dedicated"):
            RecoveringWorkspace(self.away, db)
        self.assertFalse(self.away.exists())
        with closing(sqlite3.connect(db)) as other:
            self.assertEqual(
                other.execute("select name from sqlite_master").fetchall(),
                [("project",)],
            )

    def cli(self, *cmd):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "harness.worlds.native",
                "--folder",
                self.folder,
                "--recovery",
                self.db,
                "--terminal",
            ],
            text=True,
            check=False,
            input="\n".join(cmd) + "\n",
            capture_output=True,
            cwd=ROOT,
        )

    def test_automatic_recheck_in_a_new_terminal(self):
        with closing(self.start()) as w:
            w.queue(b"original")
            self.folder.rename(self.away)
        first = self.cli("status")
        self.assertEqual(first.returncode, 1)
        self.assertFalse(self.folder.exists())
        self.away.rename(self.folder)
        last = self.cli("show")
        self.assertEqual(last.returncode, 0, last.stderr)
        self.assertIn("Verified folder revision 1", last.stdout)
        self.assertIn("original", last.stdout)
        self.assertEqual((self.folder / Folder.filename(1)).read_bytes(), b"original")
        self.assertEqual(self.cli("set second", "keep").returncode, 0)

    def test_process_loss(self):
        from bench.keep_restart import run

        evidence = json.loads(EXPECTED.read_bytes())
        self.assertEqual(run(gui=False)["cases"], evidence["cases"])
        self.assertTrue(all(evidence["window"].values()))
