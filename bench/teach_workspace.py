"""Can a Linux workspace use advice from a missed opportunity, then work alone?"""

import hashlib
import json
import multiprocessing
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path

from bench.compose_workspace import COUNTER, DRAFT, EXPECTED, ROOT
from bench.keep_workspace import Interrupted, check, witness
from bench.operator.preparation import Lesson, Recorder, teach
from harness import counts, ganglion, keep
from harness.ganglion import Worker
from harness.keep import Keep
from harness.workspace import Workspace
from harness.worlds.native.service import StatsClient

OWNER = "86952a087ef71a63ac602d0c4009ace126dc0fa5cb8ec760c10a084101682216"
NEW = "naïve\n電車\n🙂".encode()
ORACLE = b"10 characters\n3 lines\n"
WINDOWS = "-CFB"  # neither, counter, folder, both


def verify(job, store, path, expected):
    check(job.status == "unknown" and store.writes == 1, "Missing reply loss")
    # The issued revision lives with the owner. Replace the worker before checking.
    job.replace(Worker())
    store.online = True
    result = job.advance()
    external = witness(path, expected)
    check(
        result
        and result.data == expected
        and store.reads == store.writes == 1
        and external["match"],
        "Missing, incorrect or duplicate output",
    )
    return external


def teach_once(path):
    """Present one missed opportunity. A later window allows a new decision."""
    with closing(Workspace()) as w:
        client = StatsClient([sys.executable, COUNTER])
        w.statistics.attach("separate process", client)
        initial = client.seq
        counter = counts.attached(w.statistics)
        store = Interrupted(path)
        w.attach("reports", store)
        ready, store.online = True, False
        log = []
        job = Keep(
            w,
            DRAFT,
            ("reports",),
            product=counts.REPORT,
            computations=(
                replace(counter, available=lambda n: ready and counter.available(n)),
            ),
            record=log.append,
        )
        recorder = Recorder()
        job.replace(recorder)
        job.advance()
        ready, store.online = False, True
        job.advance()
        check(
            job.active and client.seq == initial and not store.writes,
            "Unexpected progress",
        )
        views = tuple(recorder.stalled)
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as advisor:
            lesson = advisor.submit(teach, views).result(timeout=15)
        # The advisor has exited. Its input contained only the two observations.
        check(isinstance(lesson, Lesson), "Missed an ordered pair of offers")
        job.replace(lesson)
        check(job.propose() is None, "Invented a counter after its window")
        ready, store.online = True, False
        job.replace(Worker())
        check(job.propose() is None, "Expected the original worker to wait")
        job.replace(lesson)
        preview = job.propose()
        check(preview and preview.action == counter.action, "No applicable preparation")
        job.replace(Worker())
        check(
            not job.apply(preview)
            and job.propose() is None
            and client.seq == initial
            and not store.writes,
            "Revoked preview had an effect",
        )
        withdrawn_calls = client.seq - initial
        job.replace(lesson)
        fresh = job.propose()
        check(job.apply(fresh), "Cannot apply one fresh decision")
        log.append({"operation": fresh.action.operation})
        job.replace(Worker())
        check(
            job.outputs[counts.REPORT] == EXPECTED
            and client.seq == initial + 1
            and not store.writes,
            "Did not retain just the checked result",
        )
        w.statistics.close()
        store.online = True
        job.advance()
        independent = verify(job, store, path, EXPECTED)
        return lesson, {
            "stalled": [asdict(o) for o in views],
            "advice": asdict(lesson),
            "preview": preview.action.operation,
            "withdrawn_preview_calls": withdrawn_calls,
            "granted_calls": client.seq - initial,
            "writes": store.writes,
            "reads": store.reads,
            "reopened": independent,
            "observed_steps": [r["operation"] for r in log],
        }


def replay(path, worker, schedule):
    """One new request, one local counter and a different folder. No advisor."""
    with closing(Workspace()) as w:
        ready = False
        calls = 0
        local = counts.local()

        def compute(draft):
            nonlocal calls
            calls += 1
            return local.compute(draft)

        store = Interrupted(path)
        w.attach("archive", store)
        job = Keep(
            w,
            NEW,
            ("archive",),
            product=counts.REPORT,
            computations=(replace(local, available=lambda _: ready, compute=compute),),
        )
        job.replace(worker)
        for event in schedule:
            ready = event in "CB"
            store.online = event in "FB"
            job.advance()
            if w.pending:
                break
        check(calls <= 1, "Repeated a verified computation")
        if w.pending:
            check(calls == 1, "Stored without a computation")
            verify(job, store, path, ORACLE)
            return "verified"
        check(
            job.active
            and not store.writes
            and not store.reads
            and not list(path.iterdir()),
            "Unrequested effect or missing publication",
        )
        job.cancel()
        return "unused" if calls else "idle"


def compare(tmp, lesson):
    results = {}
    for arm, worker in (
        ("frozen", Worker()),
        ("taught", lesson),
        ("eager", counts.FirstReady()),
    ):
        cases = {"verified": [], "unused": [], "idle": []}
        for events in product(WINDOWS, repeat=3):
            schedule = "".join(events)
            outcome = replay(tmp / arm / schedule, worker, schedule)
            cases[outcome].append(schedule)
        results[arm] = {
            "verified": len(cases["verified"]),
            "counts": len(cases["verified"]) + len(cases["unused"]),
            "unused": len(cases["unused"]),
            "schedules": cases,
        }
    return results


def run(tmp):
    frozen = json.loads((ROOT / "bench/results/workspace/keep.json").read_text())
    digest = hashlib.sha256(Path(ganglion.__file__).read_bytes()).hexdigest()
    owner = hashlib.sha256(Path(keep.__file__).read_bytes()).hexdigest()
    check(digest == frozen["worker_sha256"] and owner == OWNER, "Baseline changed")
    lesson, evidence = teach_once(tmp / "example")
    return {
        "worker_sha256": digest,
        "owner_sha256": owner,
        "one_request": evidence,
        "three_windows": compare(tmp, lesson),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)), indent=2))
