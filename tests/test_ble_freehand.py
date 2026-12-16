"""Offline checks for the one-task Freehand rehearsal."""

from pathlib import Path
import tempfile
import unittest

from bench.ble_freehand import END, START, TASK, Trial, project
from bench.operator.local_agent import JournalError
from harness.live.shell import Workspace


class FreehandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "trial.jsonl"
        self.local = Workspace()
        self.trial = Trial(self.path, self.local)

    def reopen(self):
        return Trial(self.path, self.local, resume=True)

    def test_interrupted_start_is_unknown_even_on_identical_request(self):
        self.assertEqual(self.trial.answer("ask 1").text, "1 MISSING")
        self.assertEqual(self.trial.answer(TASK).text, "1 WORKING")
        successor = self.reopen()
        self.assertEqual(successor.answer(TASK).text, "1 UNKNOWN")
        self.assertEqual(successor.answer("ask 1").text, "1 UNKNOWN")
        self.assertEqual(successor.answer(TASK + " again").text, "1 CONFLICT")
        with self.assertRaises(ValueError):
            successor.finish([START, END], 0)
        self.assertEqual(successor.starts, 0)

    def test_retry_deltas_and_tool_results_do_not_reach_display_or_journal(self):
        self.trial.answer(TASK)
        self.trial.finish([START, '{"type":"tool_end","result":"PRIVATE"}',
                           '{"type":"text","delta":"PRIVATE"}', '{"type":"retry"}',
                           '{"type":"new_event"}', END], 0)
        successor = self.reopen()
        self.assertEqual(successor.answer(TASK).packet(wide=True), b"\x001 DONE 91\x00")
        self.assertEqual(successor.starts, 0)
        self.assertEqual(successor.answer("6*7").text, "42")
        for field in ("PRIVATE", "scratch/demo", TASK):
            self.assertNotIn(field, self.path.read_text())

    def test_refuse_malformed_or_unrelated_results(self):
        for lines in ([], [END], [START], [START, START, END], [START, END, END],
                      [START.replace("false", "true"), END], [START.replace("1", "2"), END],
                      [START, END.replace("demo", "other")], [START, END.replace("91", "file")],
                      [START, END.replace("91", "1234567890")], [START, "bad json"],
                      [START, END.replace("done", "error")]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                project(lines, 0)
        self.trial.answer(TASK)
        with self.assertRaises(ValueError):
            self.trial.finish([START, END], 130)
        self.assertEqual(self.trial.answer(TASK).text, "1 UNKNOWN")
        self.assertEqual(self.reopen().answer(TASK).text, "1 UNKNOWN")

    def test_missing_or_damaged_journal_cannot_trigger_a_new_run(self):
        with self.assertRaises(JournalError):
            self.reopen()
        self.trial.answer(TASK)
        self.path.write_text("")
        with self.assertRaises(JournalError):
            self.reopen()
