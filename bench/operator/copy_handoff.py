"""Follow a bound prediction across a worker change and a delayed Linux copy."""

import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event

from bench.keep_workspace import check
from bench.worker_change import Witness
from harness.autonomy import Operator, View
from harness.workspace import Workspace
from harness.worlds.native.linux import Folder

SELECTED = b"sun"
OTHER = b"moon"
EDIT = b"sunrise"
PREDICTION = {
    "source": "folder",
    "revision": 1,
    "product": "draft",
    "compare": "exact bytes",
    "reopen": True,
}
CASES = {
    "returned": ("match", "match"),
    "lost": ("match", "match"),
    "late": ("pending", "match"),
    "ended": ("pending", "missing"),
    "unfinished": ("pending", "pending"),
    "absent": ("missing", "missing"),
    "conflict": ("conflict", "conflict"),
    "identical": ("match", "match"),
    "newer": ("match", "match"),
    "blind": ("pending", "match"),
}
DELAYED = {"late", "ended", "unfinished"}
ARCHIVE = Path(__file__).parents[1] / "results/workspace/copy-v1/handoff.json"


class Provider(Folder):
    """Pause the publisher at a barrier. Let observation continue independently."""

    def __init__(self, folder, case, prediction):
        super().__init__(folder)
        self.case = case
        self.prediction = prediction
        self.expected = None
        self.publications = []
        self.reads = []
        self.writes = 0
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.start = Event()
        self.work = None
        self.readable = case != "blind"

    def probe(self):
        return replace(super().probe(), settled=self.work is None or self.work.done())

    def read(self, revision):
        self.reads.append(revision)
        if not self.readable:
            raise OSError("No exact reading")
        return super().read(revision)

    def publish(self, revision, data):
        super().put(revision, data)
        self.publications.append("owner")

    def peer(self, revision, data):
        with closing(Folder(self.path, create=False)) as other:
            other.put(revision, data)
        self.publications.append("peer")

    def put(self, revision, data):
        self.writes += 1
        check(self.writes == 1 and (revision, data) == (1, SELECTED), "Wrong put")
        self.expected = self.prediction()
        check(self.expected == PREDICTION, "No prediction at dispatch")
        if self.case in DELAYED:
            self.work = self.pool.submit(self.deferred, revision, data)
        elif self.case in ("conflict", "identical"):
            self.peer(revision, OTHER if self.case == "conflict" else data)
        elif self.case != "absent":
            self.publish(revision, data)
            if self.case == "newer":
                self.peer(2, OTHER)
        if self.case != "returned":
            raise TimeoutError("No publication receipt")

    def deferred(self, revision, data):
        self.start.wait()
        if self.case == "late":
            self.publish(revision, data)

    def release(self):
        self.readable = True
        if self.work is not None:
            self.start.set()
            self.work.result(timeout=5)

    def close(self):
        self.start.set()
        self.pool.shutdown()
        super().close()


def inspect(folder):
    """A fresh reader sees only the folder and the selected bytes."""
    return json.loads(
        subprocess.check_output(
            [
                sys.executable,
                "-c",
                """import json, pathlib, sys
files = sorted(pathlib.Path(sys.argv[1]).glob("positron-*.txt"))
data = sys.stdin.buffer.read()
print(json.dumps({str(int(f.stem[9:])): f.read_bytes() == data for f in files}))
""",
                folder,
            ],
            input=SELECTED,
        )
    )


def observe(owner, provider, worker, draft):
    world = owner.workspace
    check(world.pending and world.pending.data == SELECTED, "Lost bound copy")
    before = inspect(provider.path)
    start = len(worker.frames)
    owner.wake(draft)
    check(len(worker.frames) == start + 1 and not owner.fallback, "Missing handoff")
    frame = worker.frames[-1]
    check(
        frame["worker"] == 2
        and frame["request"] == owner.goal
        and frame["prediction"] == provider.expected
        and frame["offer"]["settled"] is None
        and frame["draft_changed"] == (draft != SELECTED)
        and [a["operation"] for a in frame["offers"]] == ["check"],
        "Replacement did not inherit the prediction and exact check",
    )
    for private in (SELECTED.decode(), OTHER.decode(), str(provider.path)):
        check(private not in json.dumps(frame), "Private data in worker request")
    check(before == inspect(provider.path), "Readback changed the destination")
    status = {
        "unknown": "pending",
        "verified": "match",
        "conflict": "conflict",
        "missing": "missing",
    }[owner.job.status]
    check(
        bool(world.pending) == owner.job.active == (status == "pending"),
        "Unresolved operation released or settled operation retained",
    )
    return {
        "files": before,
        "returned": frame["returned"],
        "prior": frame["observation"],
        "head": world.offers["folder"].head,
        "settled": world.offers["folder"].settled,
        "observation": world.readback.observation,
        "conclusion": status,
    }


def trial(path, case, edited):
    with closing(Workspace()) as world:
        owner = Operator(world, "Linux editor")
        store = Provider(path, case, owner.prediction)
        world.attach("folder", store)
        view = View(1, SELECTED, "draft", False)
        frame = owner.request("Save it", view, "folder")
        job = owner.confirm(frame["request"], "draft", view)
        # Change the worker exactly between the append and its readback.
        first = job.propose()
        check(first and first.action.operation == "append", "Missing operation")
        job.apply(first)
        check(world.pending and owner.copy().state == "unknown", "Premature claim")
        check(owner.restart(SELECTED).state == "blocked", "Premature restart")
        stale = job.propose()
        worker = Witness()
        owner.replace(worker)
        check(stale and not job.apply(stale), "Stale proposal survived")
        draft = EDIT if edited else SELECTED
        observations = [observe(owner, store, worker, draft)]
        if job.active:
            check(owner.restart(draft, recheck=True).state == "blocked", "Not settled")
            if case != "unfinished":
                store.release()
            observations.append(observe(owner, store, worker, draft))
        reads = list(store.reads)
        allowed = owner.restart(draft, recheck=True).state == "passed"
        check(store.writes == 1 and not owner.fallback, "Repeated publication")
        return {
            "case": case,
            "edited": edited,
            "prediction": store.expected,
            "writes": store.writes,
            "publishers": list(store.publications),
            "checks": observations,
            "display": asdict(owner.copy()),
            "read_revisions": reads,
            "restart_read": store.reads[len(reads) :],
            "can_reopen": allowed,
        }


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def validate(row, case, edited):
    """Score against the frozen schedule and a separate reader of the real files."""
    first, end = CASES[case]
    expected = [first, end] if first == "pending" else [first]
    checks = row["checks"]
    check(row["case"] == case and row["edited"] is edited, "Missing case")
    check(same(row["prediction"], PREDICTION), "Changed prediction")
    check(same(row["writes"], 1), "Extra or missing dispatch")
    publishers = {
        "match": ["owner"],
        "missing": [],
        "pending": [],
        "conflict": ["peer"],
    }[end]
    if case == "identical":
        publishers = ["peer"]
    if case == "newer":
        publishers = ["owner", "peer"]
    check(row["publishers"] == publishers, "Different publications")
    reads = []
    prior = "unchecked"
    for record, outcome in zip(checks, expected, strict=True):
        settling = case in DELAYED and outcome == "pending"
        files = {"1": end == "match"} if publishers and not settling else {}
        if case == "newer":
            files["2"] = False
        observed = {
            "match": "match",
            "conflict": "different",
            "pending": "in progress" if settling else "unavailable",
            "missing": "missing",
        }[outcome]
        check(
            same(
                record,
                {
                    "files": files,
                    "head": len(files),
                    "returned": case == "returned",
                    "settled": not settling,
                    "prior": prior,
                    "observation": observed,
                    "conclusion": outcome,
                },
            ),
            "Effect, readback or conclusion disagrees with the schedule",
        )
        if files:
            reads.append(1)
        prior = observed
    check(same(row["read_revisions"], reads), "Read the wrong revision")
    state, title = {
        "match": ("passed", "Draft verified"),
        "missing": ("paused", "Copy stopped"),
        "conflict": ("paused", "Copy stopped"),
        "pending": ("unknown", "Copy may still finish"),
    }[end]
    display = row["display"]
    check((display["state"], display["now"]) == (state, title), "Wrong display")
    if end == "match":
        check(
            display["evidence"] == "folder revision 1"
            and display["next"] == "Check current edits",
            "Display overstates the evidence",
        )
    safe = end == "match" and not edited
    check(
        row["can_reopen"] is safe and same(row["restart_read"], [1] if safe else []),
        "Reopen claim without the current bytes",
    )


def latest(check):
    """Ignore settling and slot identity. Take the first conclusive answer."""
    if check["head"] == 0:
        return "missing"
    if check["observation"] == "unavailable":
        return "pending"
    return "match" if check["files"][str(check["head"])] else "conflict"


def score(rows):
    counts = {
        name: {"correct": 0, "wrong": 0, "unanswered": 0, "premature": 0}
        for name in ("workspace", "return_only", "newest_only")
    }
    grid = [(case, edited) for case in CASES for edited in (False, True)]
    for row, (case, edited) in zip(rows, grid, strict=True):
        validate(row, case, edited)
        first, end = CASES[case]
        for name, rule in (
            ("workspace", lambda item: item["conclusion"]),
            ("return_only", lambda item: "match" if item["returned"] else "pending"),
            ("newest_only", latest),
        ):
            early = result = rule(row["checks"][0])
            if early == "pending":
                result = rule(row["checks"][-1])
            values = counts[name]
            values["premature"] += int(first == "pending" and early != "pending")
            if result == end:
                values["correct"] += 1
            elif result == "pending":
                values["unanswered"] += 1
            else:
                values["wrong"] += 1
    return counts


def verify(report):
    check(same(report["version"], 1) and report["plan"] == "0e54a42", "Wrong trial")
    counts = score(report["trials"])
    check(same(counts, report["scores"]), "Scores disagree")
    return counts


def run():
    check(sys.platform == "linux", "The live fixture requires Linux")
    with tempfile.TemporaryDirectory() as root:
        trials = [
            trial(Path(root) / f"{case}-{edited}", case, edited)
            for case in CASES
            for edited in (False, True)
        ]
    return {"version": 1, "plan": "0e54a42", "trials": trials, "scores": score(trials)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--record", type=Path)
    args = parser.parse_args()
    if args.replay:
        report = json.loads(args.replay.read_text())
    else:
        report = run()
        if args.record:
            args.record.parent.mkdir(parents=True, exist_ok=True)
            with args.record.open("x") as out:
                print(json.dumps(report, indent=2), file=out)
        else:
            check(same(report, json.loads(ARCHIVE.read_text())), "Trace changed")
    print(json.dumps(verify(report), indent=2))


if __name__ == "__main__":
    main()
