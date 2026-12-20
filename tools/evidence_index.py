#!/usr/bin/env python3
"""Check that the experiment index accounts for every report and raw run.

`bench/results/EXPERIMENTS.md` is the index.  Every other Markdown file directly
under `bench/results/` is a *report*; every subdirectory, and every other loose
file, is *raw data*.  The index carries one table row per report:

    | Report | Claim | Reproduce | Raw data | Sample | Status |

This tool fails (exit status 1, one line per problem on stderr) when

* a report has no row in the index;
* a row names a report, or links raw data, that does not exist;
* a raw-data directory is referenced by no report;
* a raw-data directory or file appears in no row;
* a row leaves a cell empty or uses a status outside `STATUSES`;
* with --check-immutable BASE, a raw path was edited, removed or renamed
  in the local history since BASE or in the working tree.

It reads names and Markdown only.  It does not open a recording, judge a claim
or check that a status is deserved: that is the reviewer's job.  What it stops
is a report or a run directory being published without anyone having to say
what it supports.

    python3 tools/evidence_index.py            # check bench/results
    python3 tools/evidence_index.py --list     # also print the inventory
    python3 tools/evidence_index.py --check-immutable HEAD~1
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = REPO / "bench" / "results"
INDEX_NAME = "EXPERIMENTS.md"

#: The fixed status vocabulary.  A row may carry several.  The meanings are
#: stated once, in the index itself; a new status belongs in both places.
STATUSES = {
    "measured-in-emulation": "recorded by the harness from QEMU or another emulator",
    "physical": "includes an observation of a physical computer",
    "single-run": "one run; no repeat and no spread",
    "small-sample": "repeated, with fewer than 30 samples per condition",
    "manual-observation": "a person or assistant read a screen; not machine-recorded",
    "scripted-controller": "decisions came from host code written with the scenario",
    "model-in-loop": "a language model made at least one decision",
    "self-authored-rubric": "tasks and scoring share an author with the system",
    "dirty-tree": "recorded from uncommitted changes; the named commit is a base",
    "verdict-only": "a summary is archived without the transcript behind it",
    "test-only": "the evidence is a test that passes; no run is archived",
    "no-raw-data": "nothing but the report is archived",
    "rewritten": "a raw artifact was overwritten in git history",
    "superseded": "a later report replaces this one",
    "reference": "an explanatory document; it reports no measurement",
}

COLUMNS = ("report", "claim", "reproduce", "raw data", "sample", "status")
NO_RAW = "none"

_LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?\s*\)")
_CODE = re.compile(r"`([^`]+)`")
_SEPARATOR = re.compile(r"^:?-{3,}:?$")


@dataclass
class Row:
    line: int
    report: str | None
    raw: list[str]
    statuses: list[str]
    empty: list[str] = field(default_factory=list)


@dataclass
class Inventory:
    reports: list[str]
    raw_dirs: list[str]
    raw_files: list[str]
    rows: list[Row]
    problems: list[str]


def _cells(line: str) -> list[str] | None:
    """Split one Markdown table line, or return None if it is not one."""
    text = line.strip()
    if not text.startswith("|"):
        return None
    return [part.strip() for part in re.split(r"(?<!\\)\|", text)[1:-1]]


def _target(link: str) -> str:
    """A link target as a path relative to the results root, without anchor."""
    return link.split("#", 1)[0]


def parse_index(text: str) -> tuple[list[Row], list[str]]:
    """Return the rows of every index table in `text`, plus format problems."""
    rows: list[Row] = []
    problems: list[str] = []
    header: list[str] | None = None
    for number, line in enumerate(text.splitlines(), 1):
        cells = _cells(line)
        if cells is None:
            header = None
            continue
        lowered = [cell.lower() for cell in cells]
        if header is None:
            # Only a table with exactly the index columns is an index table;
            # the document may hold other tables for readers.
            header = lowered if tuple(lowered) == COLUMNS else []
            continue
        if not header or all(_SEPARATOR.match(cell) for cell in cells):
            continue
        if len(cells) != len(COLUMNS):
            problems.append(
                f"{INDEX_NAME}:{number}: row has {len(cells)} cells, "
                f"expected {len(COLUMNS)}"
            )
            continue
        named = dict(zip(COLUMNS, cells))
        links = _LINK.findall(named["report"])
        report = _target(links[0]) if links else None
        if report is None:
            problems.append(f"{INDEX_NAME}:{number}: first cell links no report")
        raw_cell = named["raw data"]
        raw = [_target(link) for link in _LINK.findall(raw_cell)]
        if not raw and raw_cell.strip("` ").lower() != NO_RAW:
            problems.append(
                f"{INDEX_NAME}:{number}: raw-data cell links nothing; "
                f"write `{NO_RAW}` when nothing is archived"
            )
        statuses = [s.strip() for s in _CODE.findall(named["status"])]
        empty = [name for name in COLUMNS if not named[name]]
        rows.append(Row(number, report, raw, statuses, empty))
    return rows, problems


def _mentions(text: str, name: str, *, directory: bool) -> bool:
    """Whether `text` names the raw entry as a path, not as an ordinary word."""
    suffix = "/" if directory else r"(?![\w.-])"
    return re.search(r"(?<![\w-])" + re.escape(name) + suffix, text) is not None


def inventory(root: Path) -> Inventory:
    """List reports and raw data under `root` and collect every problem."""
    root = Path(root)
    index_path = root / INDEX_NAME
    entries = sorted(p for p in root.iterdir() if not p.name.startswith("."))
    reports = [p.name for p in entries if p.is_file() and p.suffix == ".md"
               and p.name != INDEX_NAME]
    raw_dirs = [p.name for p in entries if p.is_dir()]
    raw_files = [p.name for p in entries if p.is_file() and p.suffix != ".md"]
    if not index_path.is_file():
        return Inventory(reports, raw_dirs, raw_files, [],
                         [f"{index_path}: the index does not exist"])

    rows, problems = parse_index(index_path.read_text(encoding="utf-8"))
    if not rows:
        problems.append(
            f"{INDEX_NAME}: no table with the columns "
            + " | ".join(COLUMNS)
        )

    indexed_reports: set[str] = set()
    indexed_raw: set[str] = set()
    for row in rows:
        where = f"{INDEX_NAME}:{row.line}"
        if row.report is not None:
            if row.report in reports:
                indexed_reports.add(row.report)
            else:
                problems.append(
                    f"{where}: row names report {row.report!r}, which is not "
                    f"a Markdown file in {root.name}/"
                )
        for target in row.raw:
            if not (root / target).exists():
                problems.append(
                    f"{where}: row points at raw data {target!r}, "
                    f"which does not exist"
                )
            indexed_raw.add(target.rstrip("/").split("/", 1)[0])
        for name in row.empty:
            problems.append(f"{where}: the {name!r} cell is empty")
        if not row.statuses:
            problems.append(f"{where}: no status; use one of the fixed vocabulary")
        for status in row.statuses:
            if status not in STATUSES:
                problems.append(
                    f"{where}: unknown status {status!r}; "
                    f"the vocabulary is {', '.join(sorted(STATUSES))}"
                )

    for report in reports:
        if report not in indexed_reports:
            problems.append(f"report {report} is missing from {INDEX_NAME}")

    texts = {
        name: (root / name).read_text(encoding="utf-8", errors="replace")
        for name in reports
    }
    for name in raw_dirs:
        if not any(_mentions(text, name, directory=True) for text in texts.values()):
            problems.append(
                f"raw-data directory {name}/ is referenced by no report"
            )
        if name not in indexed_raw:
            problems.append(
                f"raw-data directory {name}/ is in no row of {INDEX_NAME}"
            )
    for name in raw_files:
        # A generated pair, `x.json` beside `x.md`, is a report and its data.
        paired = Path(name).with_suffix(".md").name in reports
        if not paired and not any(
            _mentions(text, name, directory=False) for text in texts.values()
        ):
            problems.append(f"raw-data file {name} is referenced by no report")
        if name not in indexed_raw:
            problems.append(f"raw-data file {name} is in no row of {INDEX_NAME}")

    return Inventory(reports, raw_dirs, raw_files, rows, problems)


def immutable_problems(root: Path, base: str) -> list[str]:
    """Check tracked raw paths using a local ancestor of HEAD as the baseline.

    Include intervening commits, even when a later commit undid the edit.
    A rename removes the original recording. Nested Markdown files belong
    to their runs, while top-level reports may receive corrections.
    """
    def git(*args: str) -> bytes:
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout

    names = ("--name-only", "-z", "--relative", "--no-renames", "--diff-filter=a",
             "--no-ext-diff", "--no-textconv")
    try:
        commit = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
        git("merge-base", "--is-ancestor", commit, "HEAD")
        changes = [
            git("log", "--pretty=format:", "--full-history", "--diff-merges=first-parent",
                *names, f"{commit}..HEAD", "--", "."),
            git("diff", *names, commit, "--", "."),
            git("diff", *names, "HEAD", "--", "."),
            git("diff", "--cached", *names, "HEAD", "--", "."),
        ]
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"cannot verify raw data against local ancestor {base!r} ({exc})"]

    paths = {os.fsdecode(name) for output in changes for name in output.split(b"\0") if name}
    return [f"raw data {path!r} changed since {base!r}. Keep the original and use a new run directory"
            for path in sorted(paths) if "/" in path or Path(path).suffix != ".md"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT,
                        help="results directory (default: bench/results)")
    parser.add_argument("--list", action="store_true",
                        help="print every report and raw-data entry")
    parser.add_argument("--check-immutable", metavar="BASE",
                        help="also reject changes to tracked raw data since this local Git ancestor")
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        print(f"{args.root}: not a directory", file=sys.stderr)
        return 2

    found = inventory(args.root)
    if args.check_immutable is not None:
        found.problems.extend(immutable_problems(args.root, args.check_immutable))
    if args.list:
        for name in found.reports:
            print(f"report  {name}")
        for name in found.raw_dirs:
            print(f"raw     {name}/")
        for name in found.raw_files:
            print(f"raw     {name}")
    for problem in found.problems:
        print(problem, file=sys.stderr)
    summary = (
        f"{len(found.reports)} reports, {len(found.raw_dirs)} raw-data "
        f"directories, {len(found.raw_files)} loose raw files, "
        f"{len(found.rows)} index rows"
    )
    if found.problems:
        print(f"{summary}: {len(found.problems)} problem(s)", file=sys.stderr)
        return 1
    print(f"{summary}: index is complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
