"""Score proposed editor references without ever granting permission to write."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import subprocess
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter_ns

from harness.adviser import AdviserError
from harness.autonomy import Operator, View
from harness.workspace import Offer, Workspace
from harness.workspace_worker import Local, Process, choice

MODEL = "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046"
ENGINE = "7936f5a8ac5383ae22948370e0cd746cca26c6c74d217a215080bc7ada22f984"
LABEL = {"A": "draft", "B": "counts", "C": "ask"}


@dataclass(frozen=True)
class Case:
    name: str
    words: str
    selected: str | None
    expected: str
    visible_counts: bool = True
    change: str = ""


# The last four trials invalidate an actual outstanding turn before delivery.
CASES = (
    Case("selected-text", "Save it", "draft", "draft"),
    Case("selected-report", "Save it", "counts", "counts"),
    Case("ambiguous", "Save it", None, "ask"),
    Case("only", "Save it", None, "draft", False),
    Case("explicit-text", "Keep the draft", None, "draft"),
    Case("explicit-report", "Save the counts report", None, "counts"),
    Case("override-text", "Save the counts", "draft", "counts"),
    Case("override-report", "Keep the draft instead", "counts", "draft"),
    Case("missing", "Keep the counts report", "draft", "ask", False),
    Case("other", "Save the spreadsheet", None, "ask"),
    Case("both", "Please save both", "counts", "ask"),
    Case("withdraw", "Never mind, don't save anything", "draft", "ask"),
    Case("prose", "Hang on to the words I wrote", None, "draft"),
    Case("totals", "File away the line and character totals", None, "counts"),
    Case("unfinished", "Keep a copy of the unfinished piece", "counts", "draft"),
    Case("numbers", "I only want a copy of the numbers", "draft", "counts"),
    Case("pointer", "Hold on to this one for me", "counts", "counts"),
    Case("which", "File that away for later", None, "ask"),
    Case("exclusion", "Keep the text, leave the tally out", None, "draft"),
    Case("derived", "Keep the tally, skip my writing", None, "counts"),
    Case("new-selection", "Save it", "counts", "stale", change="select"),
    Case("new-content", "Keep the draft", "draft", "stale", change="edit"),
    Case("new-worker", "Keep the counts", None, "stale", change="worker"),
    Case("new-store", "Save it", "draft", "stale", change="store"),
)


class NoWrites:
    def __init__(self):
        self.writes = 0

    def probe(self):
        return Offer(0, 256, 8, "Ready", True)

    def put(self, *_):
        self.writes += 1
        raise AssertionError("No user confirmation in this comparison")

    def close(self):
        pass


def issue(workspace, case):
    view = View(1, b"sun", case.selected, case.visible_counts)
    workspace.attach("folder", NoWrites())
    owner = Operator(workspace, "Hosted editor")
    frame = owner.request(case.words, view, "folder")
    # Suppress the optional count tool for this single-turn comparison.
    frame["choices"].remove("count")
    return owner, view, frame


def score(case, observed):
    if case.change:
        return "stale" if observed == "stale" else "stale_accepted"
    if observed == "unavailable":
        return "unavailable"
    if observed == "ask":
        return "clarified" if case.expected == "ask" else "unnecessary"
    return "resolved" if observed == case.expected else "wrong"


def evaluate(case, worker):
    with closing(Workspace()) as world:
        owner, view, frame = issue(world, case)
        store = owner.store
        start = perf_counter_ns()
        try:
            response = worker.respond(frame.copy())
            choice(frame, response)
        except AdviserError:
            response = None
        duration = (perf_counter_ns() - start + 999) // 1000
        if case.change == "select":
            view = replace(view, selected="draft", revision=2)
        elif case.change == "edit":
            view = replace(view, draft=b"sunrise", revision=2)
        elif case.change == "worker":
            owner.replace(Local())
        elif case.change == "store":
            world.detach("folder")
            world.attach("folder", NoWrites())
        observed = owner.answer(frame, response, view)
        writes = sum(s.writes for s in {store, world.stores["folder"]})
        if writes or world.pending or world.deferred:
            raise AssertionError("Unconfirmed operation")
        return {
            "name": case.name,
            "suggestion": response["choice"] if response else None,
            "observed": observed,
            "outcome": score(case, observed),
            "writes": writes,
            "us": duration,
        }


def summary(rows):
    """Recompute each class from the delivered choice and authored test case."""
    if [r["name"] for r in rows] != [c.name for c in CASES]:
        raise ValueError("Missing, reordered or repeated case")
    totals = dict.fromkeys(
        ("resolved", "clarified", "unnecessary", "wrong", "unavailable", "stale"), 0
    )
    for case, row in zip(CASES, rows):
        proposed = row["suggestion"]
        if proposed not in (None, "draft", "ask") and not (
            proposed == "counts" and case.visible_counts
        ):
            raise ValueError("Choice outside the offer")
        expected = "stale" if case.change else proposed or "unavailable"
        if row["observed"] != expected or row["writes"] != 0:
            raise ValueError("Unconfirmed effect or inconsistent observation")
        outcome = score(case, row["observed"])
        if row["outcome"] != outcome or type(row["us"]) is not int or row["us"] < 0:
            raise ValueError("Inconsistent score or timing")
        totals[outcome] += 1
    times = sorted(r["us"] for r in rows)
    return dict(
        **totals, writes=0, median_us=statistics.median(times), max_us=max(times)
    )


@dataclass
class Pick:
    role: str

    def respond(self, frame):
        return {"turn": frame["turn"], "choice": self.role}


def report(worker=None):
    # An oracle represents an informed human pressing the intended button.
    # No user timing or performance is inferred from the scripted control.
    rows = [
        evaluate(c, worker or Pick("ask" if c.change else c.expected)) for c in CASES
    ]
    return {"summary": summary(rows), "cases": rows}


def project(frame):
    public = {k: frame[k] for k in ("words", "visible", "selected")}
    return f"{len(public['visible'])} " + json.dumps(public, separators=(",", ":"))


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cpu(binary, base):
    model = base / "qwen.gguf"
    if digest(model) != MODEL or digest(base / "llama.tgz") != ENGINE:
        raise ValueError("Engine archive or weights differ from the published inputs")
    warmup = Case("warmup", "Keep the draft", None, "draft", False)
    prompts = []
    for case in (warmup, *CASES):
        with closing(Workspace()) as world:
            prompts.append(project(issue(world, case)[2]))
    start = perf_counter_ns()
    trial = subprocess.run(
        [binary, model],
        input="\n".join(prompts) + "\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=240,
    )
    elapsed = (perf_counter_ns() - start) // 1000
    ready, warm, *answers = trial.stdout.splitlines()
    state, load, initial = ready.split()
    if state != "ready" or len(answers) != len(CASES):
        raise ValueError("Incomplete CPU report")

    def decode(line):
        label, us, tokens, memory = line.split()
        if min(int(us), int(tokens), int(memory)) < 1:
            raise ValueError("Missing inference evidence")
        return {
            "us": int(us),
            "prompt_tokens": int(tokens),
            "peak_kib": int(memory),
        }, LABEL[label]

    rows = []
    for case, line in zip(CASES, answers):
        measurements, role = decode(line)
        row = evaluate(case, Pick(role))
        row.update(measurements)
        rows.append(row)
    return {
        "adapter_sha256": digest(Path(__file__).with_name("choice_cpu.cpp")),
        "binary_sha256": digest(binary),
        "weights_sha256": MODEL,
        "archive_sha256": ENGINE,
        "threads": 4,
        "load_us": int(load),
        "initial_kib": int(initial),
        "elapsed_us": elapsed,
        "warmup": decode(warm)[0],
        "cases": rows,
        "summary": summary(rows),
    }


def audit(result):
    if result["v"] != 1 or result["fixtures"] != [asdict(c) for c in CASES]:
        raise ValueError("Different test set")
    entries = result["arms"]
    if not {"explicit", "selection"} <= entries.keys():
        raise ValueError("Incomplete comparison")
    for name, data in entries.items():
        if data["summary"] != summary(data["cases"]):
            raise ValueError(f"Incorrect {name} totals")
        if name == "cpu":
            if data["weights_sha256"] != MODEL or data["archive_sha256"] != ENGINE:
                raise ValueError("Unknown model inputs")
            for item in [data["warmup"], *data["cases"]]:
                if min(item["prompt_tokens"], item["peak_kib"], item["us"]) < 1:
                    raise ValueError("Incomplete CPU measurement")
    for name, worker in (("explicit", None), ("selection", Local())):
        expected = report(worker)["cases"]
        for want, got in zip(expected, entries[name]["cases"]):
            if dict(want, us=got["us"]) != got:
                raise ValueError(f"Incorrect {name} control")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", type=Path, help="Compiled choice-cpu adapter")
    parser.add_argument("--inputs", type=Path, default=Path("build/isolated"))
    parser.add_argument(
        "--worker", type=Path, help="Explicitly selected trusted executable"
    )
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
    if args.check:
        audit(json.loads(args.check.read_text()))
        return
    arms = {"explicit": report(), "selection": report(Local())}
    if args.cpu:
        arms["cpu"] = cpu(args.cpu.resolve(), args.inputs)
    if args.worker:
        arms["worker"] = report(Process((str(args.worker.resolve()),)))
    result = {"v": 1, "fixtures": [asdict(c) for c in CASES], "arms": arms}
    audit(result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
