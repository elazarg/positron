"""The experiment index must account for every report and every raw run.

`bench/results/EXPERIMENTS.md` served as the experiment index while naming 13
of the 40 reports beside it and none of the milestone exit reports.  A reader
could not tell a result that was never indexed from one that never existed, and
a run directory could be published without any document saying what it showed.

`tools/evidence_index.py` makes that a check.  These tests give it a small tree
that is complete, then break the tree one way at a time.  Each defect must be
reported by name and must change the exit status; a tool that prints a warning
and exits zero would let the next unindexed report through.

The last tests run the tool on the real `bench/results/`.  They are the ones
that fail when a report or a run is added without an index row.
"""

from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import evidence_index

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "bench" / "results"

HEADER = (
    "| Report | Claim | Reproduce | Raw data | Sample | Status |\n"
    "|---|---|---|---|---|---|\n"
)
ALPHA = (
    "| [Alpha](ALPHA.md) | A machine booted. | `./positron demo alpha` | "
    "[`alpha/`](alpha/) | 1 boot | `measured-in-emulation`, `single-run` |\n"
)
BETA = (
    "| [Beta](BETA.md) | A test passes. | `python3 -m unittest tests.test_beta` | "
    "none | 3 tests | `test-only` |\n"
)


class Tree:
    """A temporary results directory holding two reports and one run."""

    def __init__(self, root: Path):
        self.root = root
        (root / "ALPHA.md").write_text(
            "# Alpha\n\nThe recording is `alpha/transcript.jsonl`.\n",
            encoding="utf-8",
        )
        (root / "BETA.md").write_text("# Beta\n\nNothing archived.\n", encoding="utf-8")
        (root / "alpha").mkdir()
        (root / "alpha" / "transcript.jsonl").write_text("{}\n", encoding="utf-8")
        self.index(HEADER + ALPHA + BETA)

    def index(self, table: str) -> None:
        (self.root / evidence_index.INDEX_NAME).write_text(
            "# Index\n\nSome prose.\n\n" + table, encoding="utf-8"
        )

    def run(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = evidence_index.main(["--root", str(self.root), *args])
        return status, out.getvalue(), err.getvalue()


class EvidenceIndexDefects(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tree = Tree(Path(self._tmp.name))

    def assertFails(self, *fragments: str) -> str:
        status, out, err = self.tree.run()
        self.assertEqual(status, 1, out + err)
        for fragment in fragments:
            self.assertIn(fragment, err)
        self.assertNotIn("index is complete", out)
        return err

    # -- the control ------------------------------------------------------

    def test_complete_tree_passes_and_reports_the_inventory(self):
        status, out, err = self.tree.run()
        self.assertEqual((status, err), (0, ""))
        self.assertIn("2 reports, 1 raw-data directories", out)
        self.assertIn("index is complete", out)

    def test_list_names_every_report_and_raw_entry(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = evidence_index.main(["--root", str(self.tree.root), "--list"])
        self.assertEqual(status, 0)
        self.assertIn("report  ALPHA.md", out.getvalue())
        self.assertIn("report  BETA.md", out.getvalue())
        self.assertIn("raw     alpha/", out.getvalue())

    # -- the three defects the index exists to prevent --------------------

    def test_report_missing_from_the_index_fails(self):
        self.tree.index(HEADER + ALPHA)
        err = self.assertFails("report BETA.md is missing from EXPERIMENTS.md")
        self.assertNotIn("ALPHA.md is missing", err)

    def test_new_report_without_a_row_fails(self):
        (self.tree.root / "GAMMA.md").write_text("# Gamma\n", encoding="utf-8")
        self.assertFails("report GAMMA.md is missing from EXPERIMENTS.md")

    def test_row_pointing_at_a_missing_directory_fails(self):
        self.tree.index(
            HEADER + ALPHA + BETA.replace("| none |", "| [`beta/`](beta/) |")
        )
        self.assertFails("row points at raw data 'beta/', which does not exist")

    def test_row_pointing_at_a_missing_file_inside_a_run_fails(self):
        self.tree.index(
            HEADER
            + ALPHA.replace("(alpha/)", "(alpha/verdict.json)")
            + BETA
        )
        self.assertFails("'alpha/verdict.json', which does not exist")

    def test_raw_directory_referenced_by_no_report_fails(self):
        (self.tree.root / "orphan").mkdir()
        err = self.assertFails(
            "raw-data directory orphan/ is referenced by no report",
            "raw-data directory orphan/ is in no row of EXPERIMENTS.md",
        )
        self.assertNotIn("alpha/ is referenced by no report", err)

    def test_an_index_row_alone_does_not_count_as_a_report_reference(self):
        (self.tree.root / "orphan").mkdir()
        self.tree.index(
            HEADER
            + ALPHA.replace("[`alpha/`](alpha/)", "[`alpha/`](alpha/) [`orphan/`](orphan/)")
            + BETA
        )
        err = self.assertFails("raw-data directory orphan/ is referenced by no report")
        self.assertNotIn("orphan/ is in no row", err)

    def test_a_word_in_prose_is_not_a_reference_to_a_directory(self):
        (self.tree.root / "ALPHA.md").write_text(
            "# Alpha\n\nThe alpha run was good.\n", encoding="utf-8"
        )
        self.assertFails("raw-data directory alpha/ is referenced by no report")

    # -- missing evidence must not read as success ------------------------

    def test_missing_index_fails(self):
        (self.tree.root / evidence_index.INDEX_NAME).unlink()
        self.assertFails("the index does not exist")

    def test_index_without_an_index_table_fails(self):
        self.tree.index("| Question | Command |\n|---|---|\n| Why? | `ls` |\n")
        self.assertFails(
            "no table with the columns",
            "report ALPHA.md is missing",
            "report BETA.md is missing",
        )

    def test_row_naming_a_report_that_does_not_exist_fails(self):
        self.tree.index(HEADER + ALPHA + BETA + BETA.replace("BETA.md", "DELTA.md"))
        self.assertFails("row names report 'DELTA.md'")

    def test_unknown_status_fails(self):
        self.tree.index(HEADER + ALPHA.replace("`single-run`", "`proved`") + BETA)
        self.assertFails("unknown status 'proved'")

    def test_row_without_a_status_fails(self):
        self.tree.index(HEADER + ALPHA + BETA.replace("`test-only`", "fine"))
        self.assertFails("no status")

    def test_empty_cell_fails(self):
        self.tree.index(HEADER + ALPHA.replace("`./positron demo alpha`", "") + BETA)
        self.assertFails("the 'reproduce' cell is empty")

    def test_raw_cell_must_link_data_or_say_none(self):
        self.tree.index(HEADER + ALPHA + BETA.replace("| none |", "| see report |"))
        self.assertFails("raw-data cell links nothing")

    def test_short_row_fails(self):
        self.tree.index(HEADER + ALPHA + "| [Beta](BETA.md) | A test passes. |\n")
        self.assertFails("row has 2 cells, expected 6", "report BETA.md is missing")

    def test_loose_raw_file_must_be_paired_or_referenced_and_indexed(self):
        (self.tree.root / "stray.json").write_text("{}\n", encoding="utf-8")
        self.assertFails(
            "raw-data file stray.json is referenced by no report",
            "raw-data file stray.json is in no row of EXPERIMENTS.md",
        )
        (self.tree.root / "BETA.json").write_text("{}\n", encoding="utf-8")
        (self.tree.root / "stray.json").unlink()
        err = self.assertFails("raw-data file BETA.json is in no row")
        self.assertNotIn("BETA.json is referenced by no report", err)

    def test_not_a_directory_is_a_usage_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            status = evidence_index.main(["--root", str(self.tree.root / "nowhere")])
        self.assertEqual(status, 2)
        self.assertIn("not a directory", err.getvalue())


class ImmutableResults(unittest.TestCase):
    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=Index test", "-c", "user.email=test@example.invalid",
             "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false", *args],
            cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q")
        root = self.repo / "results"
        root.mkdir()
        self.tree = Tree(root)
        self.run_dir = root / "alpha"
        self.log = self.run_dir / "transcript.jsonl"
        (self.run_dir / "ledger.md").write_text("# Ledger\n")
        self.git("add", ".")
        self.git("commit", "-qm", "First run")
        self.base = self.git("rev-parse", "HEAD")

    def test_new_run_and_corrected_report_are_allowed(self):
        (self.tree.root / "ALPHA.md").write_text("# Alpha\n\nSee `alpha/` for two runs.\n")
        (self.run_dir / "repeat-1234").mkdir()
        (self.run_dir / "repeat-1234" / self.log.name).write_text("[]\n")
        self.git("add", ".")
        self.git("commit", "-qm", "New run")
        status, out, err = self.tree.run("--check-immutable", self.base)
        self.assertEqual((status, err), (0, ""), out)

    def test_renamed_data_and_edited_ledger_fail(self):
        self.log.rename(self.run_dir / "moved.jsonl")
        self.git("add", ".")
        (self.run_dir / "ledger.md").write_text("# New ledger\n")
        status, _, err = self.tree.run("--check-immutable", self.base)
        self.assertEqual(status, 1, err)
        self.assertIn("raw data 'alpha/transcript.jsonl'", err)
        self.assertIn("raw data 'alpha/ledger.md'", err)

    def test_edit_reverted_in_history_still_fails(self):
        original = self.log.read_bytes()
        self.log.write_text("[]\n")
        self.git("commit", "-qam", "Edit")
        self.log.write_bytes(original)
        self.git("commit", "-qam", "Revert")
        status, _, err = self.tree.run("--check-immutable", self.base)
        self.assertEqual(status, 1, err)
        self.assertIn("raw data 'alpha/transcript.jsonl'", err)

    def test_staged_edit_is_checked_even_if_working_file_is_restored(self):
        original = self.log.read_bytes()
        self.log.write_text("[]\n")
        self.git("add", ".")
        self.log.write_bytes(original)
        status, _, err = self.tree.run("--check-immutable", self.base)
        self.assertEqual(status, 1, err)
        self.assertIn("raw data 'alpha/transcript.jsonl'", err)

    def test_missing_base_fails_explicitly(self):
        status, _, err = self.tree.run("--check-immutable", "missing")
        self.assertEqual(status, 1, err)
        self.assertIn("cannot verify raw data against local ancestor 'missing'", err)


class PublishedIndex(unittest.TestCase):
    """The checked-in index against the checked-in results."""

    def test_every_report_and_run_is_indexed(self):
        found = evidence_index.inventory(RESULTS)
        self.assertEqual(found.problems, [])
        self.assertGreaterEqual(len(found.reports), 40)
        self.assertGreaterEqual(len(found.raw_dirs), 37)

    def test_every_milestone_exit_report_has_a_row(self):
        found = evidence_index.inventory(RESULTS)
        indexed = {row.report for row in found.rows}
        for name in ("M0-exit.md", "M1-exit.md", "M2-exit.md", "M3-exit.md",
                     "M4-exit.md", "M5-transition.md", "M5-progress.md",
                     "M6-progress.md"):
            self.assertIn(name, indexed)

    def test_the_index_states_every_status_it_uses(self):
        text = (RESULTS / evidence_index.INDEX_NAME).read_text(encoding="utf-8")
        for status in evidence_index.STATUSES:
            self.assertTrue(f"| `{status}` |" in text,
                            f"status {status!r} has no definition row in the index")

    def test_the_rewritten_artifacts_are_listed_with_their_commits(self):
        """A recording replaced in git must stay findable from the index."""
        text = (RESULTS / evidence_index.INDEX_NAME).read_text(encoding="utf-8")
        section = text.split("## Raw artifacts rewritten after publication", 1)
        self.assertEqual(len(section), 2, "the rewrite section is missing")
        body = section[1].split("\n## ", 1)[0]
        for needle in ("m0-exit/transcript.jsonl", "m1-exit/port.bin",
                       "m5-transition/verdict.json", "m2-exit/verdict.json",
                       "cf06ce1", "584e8bc", "608cfa9", "0169276",
                       "wifi-boot-guests.json", "wifi-command-physical.json", "wifi-direct-physical.json",
                       "wifi-dma-kvm.json", "wifi-dma-tcg.json", "workspace/linux.json", "workspace/chrome.json",
                       "x86-ble/console.png", "0ddf8b3", "6201ada", "23d99d5"):
            self.assertTrue(needle in body, f"{needle} is not in the rewrite list")

    def test_command_line_exit_status_is_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(evidence_index.main([]), 0)
        self.assertIn("index is complete", out.getvalue())


if __name__ == "__main__":
    unittest.main()
