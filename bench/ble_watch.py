"""Replace a read-only observer of the live BLE controller and rescore its journal."""

import argparse
import json
import multiprocessing
from pathlib import Path
import signal
import time

from bench.operator import e0_score
from bench.operator.e0_records import Budgets
from bench.operator.local_agent import Journal, inspect_journal

# The original controller published about every five seconds after a successful
# authenticated poll. Keep that comparison alongside E0's one-second budget.
INTERVAL = 7
SECOND = 1_000_000_000
DURATION = 3 * INTERVAL * SECOND


def snapshot(path):
    """Read public counters only. Accept the original second-resolution clock."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("phase") != "ready":
        return None
    fields = {name: data.get(name) for name in ("updated", "next", "transport_retries")}
    if any(type(v) is not int or v < 0 for v in fields.values()) or not fields["next"]:
        return None
    if "updated_ns" in data:
        ns = data["updated_ns"]
        if type(ns) is not int or ns // SECOND != fields["updated"]:
            return None
        fields["updated_ns"] = ns
    return fields


def timestamp(report):
    return report.get("updated_ns", report["updated"] * SECOND)


def fresh(report, previous, now):
    return (report is not None and previous < timestamp(report) <= now
            and now - timestamp(report) <= 2 * SECOND)


def observe(source, path, first):
    journal = Journal(path, mode="create" if first else "resume")
    if first:
        baseline = snapshot(source)
        if baseline is None:
            raise ValueError("Expected a ready controller")
        journal.append("baseline", t_ns=time.monotonic_ns(), **baseline)
    else:
        journal.append("resume", t_ns=time.monotonic_ns(), prior_count=len(journal.records))
    previous = max(timestamp(row) for row in journal.records if "updated" in row)
    end = journal.records[0]["t_ns"] + DURATION
    while time.monotonic_ns() < end:
        report = snapshot(source)
        stamp = time.monotonic_ns()
        if fresh(report, previous, time.time_ns()):
            previous = timestamp(report)
            journal.append("sample", t_ns=stamp, **report)
            if first:
                # The parent cuts only this observer, after the head is durable.
                signal.pause()
        time.sleep(0.05)
    journal.append("end", t_ns=time.monotonic_ns())


def run(source, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    path = directory / "watch.jsonl"
    context = multiprocessing.get_context("spawn")
    for first in (True, False):
        child = context.Process(target=observe, args=(source, path, first))
        child.start()
        try:
            if first:
                deadline = time.monotonic() + 10
                while child.is_alive() and time.monotonic() < deadline:
                    check = inspect_journal(path)
                    if check.status == "verified" and check.records[-1]["kind"] == "sample":
                        child.kill()
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError("No fresh controller report to interrupt")
            child.join(26)
            if child.exitcode != (-signal.SIGKILL if first else 0):
                raise RuntimeError("Unexpected observer exit")
            if first:
                Journal(path, mode="resume").append(
                    "cut", t_ns=time.monotonic_ns(), exitcode=child.exitcode)
        finally:
            if child.is_alive():
                child.kill()
                child.join()
            child.close()
    return score(directory)


def score(directory):
    check = inspect_journal(directory / "watch.jsonl")
    # Report integrity separately. Neither a journal nor a controller
    # counter establishes whether a user saw a correct, timely answer.
    verdict = dict(journal=e0_score.journal_integrity({"status": check.status}),
                   client=e0_score.client_window(None, Budgets()))
    rows = check.records
    kinds = [row["kind"] for row in rows]
    complete = (check.status == "verified" and len(rows) >= 5
                and kinds[:4] == ["baseline", "sample", "cut", "resume"]
                and rows[2]["exitcode"] == -signal.SIGKILL and rows[3]["prior_count"] == 3
                and kinds[-1] == "end" and all(k == "sample" for k in kinds[4:-1]))
    sampler, start = None, 0
    if complete:
        start = rows[0]["t_ns"]
        previous = timestamp(rows[0])
        sampler = []
        for row in rows:
            t = row["t_ns"]
            point = dict(t_ns=t, kind=row["kind"])
            if row["kind"] == "sample":
                ok = fresh(row, previous, row["time_ns"])
                # NEXT advances on accepted actions including the initial upload.
                point.update(end_ns=t, ok=ok, commands=row["next"] - 1)
                previous = max(previous, timestamp(row))
            sampler.append(point)
    for name, seconds in (("controller_publication", INTERVAL), ("one_second", 1)):
        verdict[name] = e0_score.monitoring_window(
            sampler, start, start + DURATION, Budgets(progress_interval_s=seconds))
    return verdict


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--status-file", type=Path, help="run a new observation, omit to rescore")
    args = parser.parse_args()
    result = run(args.status_file, args.directory) if args.status_file else score(args.directory)
    print(json.dumps(result, indent=2))
