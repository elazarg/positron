"""Which observations suffice to answer one question about a hosted copy?"""

import argparse
import json
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from itertools import combinations, product
from pathlib import Path

from harness.autonomy import Operator, View
from harness.history import equal, parse
from harness.workspace import Workspace
from harness.workspace_worker import Local

from .cases import Slot

CONTENTS = {"empty": None, "other": b"sin", "match": b"sun"}
CHECKS = ("unchecked", "unavailable", "in progress", "settled")
DECISIONS = ("step", "copy", "restart")
QUESTIONS = (*DECISIONS, "together", "explanation", "contents")


class Folder(Slot):
    observation = "unchecked"
    remaining = 1

    def probe(self):
        if self.observation == "unavailable":
            raise OSError("No connection")
        offer = replace(super().probe(), remaining=self.remaining)
        if self.observation == "in progress":
            return replace(offer, settled=False, head=None)
        return offer


def sample(
    outcome, receipt, check, cancel, edit, reattach, replace_worker, *, remaining=1
):
    """Simulate one history. Only the evaluator sees the actual folder contents."""
    with closing(Workspace()) as workspace:
        lost = {"empty": "missing", "other": "conflict", "match": "verified"}
        folder = Folder(lose=None if receipt else lost.get(outcome))
        folder.remaining = remaining
        workspace.attach("folder", folder)
        owner = Operator(workspace, "synthetic")
        view = View(7, b"sun", "draft", False)
        question = owner.request("Keep this", view, "folder")
        job = owner.confirm(question["request"], "draft", view)
        if outcome is not None:
            # Stop exactly between dispatch and the check. Either side of
            # a lost reply permits later independent changes to the slot.
            job.apply(job.propose())
            if not workspace.pending or folder.writes != 1:
                raise ValueError("Missing attempt")
            if receipt:
                # A separate actor may remove or replace the returned copy.
                folder.data = CONTENTS[outcome]
        issued = workspace.pending is not None
        if check != "unchecked":
            folder.observation = check
            owner.wake(view.draft)
        if cancel:
            if not job.active:
                return None
            owner.cancel()
        if reattach:
            if workspace.pending:
                return None  # This owner forbids detaching an outstanding slot.
            workspace.detach("folder")
            workspace.attach("folder", Slot(folder.data))
        if replace_worker:
            owner.replace(Local())
        draft = b"sunrise" if edit else view.draft
        facts = {
            "issued": issued,
            "returned": workspace.readback.returned,
            "observation": workspace.readback.observation,
            "cancelled": job.status == "cancelled",
            "same_draft": draft == job.data,
            "same_store": owner.store is workspace.stores["folder"],
            "worker": owner.generation,
        }
        copy = owner.copy()
        restart = owner.restart(draft).state
        proposal = job.propose()
        step = (
            proposal.action.operation if proposal else "wait" if job.active else "stop"
        )
        if folder.writes != int(issued):
            raise ValueError("Unexpected publication")
        actual = next(key for key, value in CONTENTS.items() if value == folder.data)
        return {
            "facts": facts,
            "step": step,
            "copy": copy.state,
            "restart": restart,
            "explanation": [copy.now, copy.evidence],
            "contents": actual,
        }


def histories():
    bits = (False, True)
    before = [(None, False, "unchecked")]
    dispatched = product(CONTENTS, bits, CHECKS)
    for attempt in (*before, *dispatched):
        for changes in product(bits, repeat=4):
            row = sample(*attempt, *changes)
            if row:
                yield row


def capacity_change():
    """Challenge the description outside the fixed one-slot experiment."""
    before = (None, False, "unchecked", False, False, False, False)
    ready, full = (sample(*before, remaining=n) for n in (1, 0))
    if ready["facts"] != full["facts"] or ready["step"] == full["step"]:
        raise ValueError("Expected a decision that needs the latest offer")
    return {"facts": ready["facts"], "one_slot": ready["step"], "full": full["step"]}


def groups(rows, fields, question, terms=None):
    table = defaultdict(set)
    for row in rows:
        facts = row["facts"]
        key = tuple(
            terms[facts[f]] if f == "observation" and terms else facts[f]
            for f in fields
        )
        if question == "together":
            answer = tuple(row[q] for q in DECISIONS)
        elif question == "explanation":
            answer = tuple(row[question])
        else:
            answer = row[question]
        table[key].add(answer)
    return table


def shortest(rows, question):
    """Exhaust field subsets in order of size. Count fields, not bits or tokens."""
    fields = tuple(rows[0]["facts"])
    full = groups(rows, fields, question)
    if any(len(outcomes) > 1 for outcomes in full.values()):
        return []
    for n in range(len(fields) + 1):
        sufficient = [
            list(keys)
            for keys in combinations(fields, n)
            if all(len(s) == 1 for s in groups(rows, keys, question).values())
        ]
        if sufficient:
            return sufficient


def partitions(values):
    """Every way of sharing a word between observations, once up to renaming."""
    if not values:
        yield ()
        return
    head, rest = values[0], values[1:]
    for parts in partitions(rest):
        yield ((head,), *parts)
        for i, part in enumerate(parts):
            yield (*parts[:i], (head, *part), *parts[i + 1 :])


def vocabulary(rows, question, keys):
    """Which distinctions within the check result still affect this decision?"""
    values = sorted({r["facts"]["observation"] for r in rows})
    for words in sorted(partitions(values), key=len):
        terms = {value: i for i, word in enumerate(words) for value in word}
        table = groups(rows, keys, question, terms)
        if all(len(s) == 1 for s in table.values()):
            return {"terms": words, "records": len(table)}
    raise ValueError("No sufficient vocabulary")


def summarize(rows):
    keys = tuple(rows[0]["facts"])
    by_evidence = groups(rows, keys, "contents")
    fields = {q: shortest(rows, q) for q in QUESTIONS}
    return {
        "histories": len(rows),
        "visible": len(by_evidence),
        "shortest": fields,
        "vocabulary": {
            q: vocabulary(rows, q, choices[0])
            for q, choices in fields.items()
            if choices
        },
        "unresolved_contents": sum(len(s) > 1 for s in by_evidence.values()),
        "outside_scope": capacity_change(),
    }


def ask(rows, given):
    """Keep every answer compatible with the supplied observations."""
    if not isinstance(given, dict) or given.keys() - rows[0]["facts"].keys():
        raise ValueError("Supply only visible fields from the hosted copy")
    live = [
        row
        for row in rows
        if all(equal(row["facts"][key], value) for key, value in given.items())
    ]
    if not live:
        raise ValueError("No such history in this experiment")
    answers = {}
    for question in (*DECISIONS, "explanation", "contents"):
        possible = sorted(groups(live, (), question)[()])
        answer = {"possible": possible}
        if len(possible) > 1:
            answer["sufficient_additions"] = shortest(live, question)
        answers[question] = answer
    return {"histories": len(live), "answers": answers}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--record", type=Path, metavar="NEW_FILE")
    action.add_argument("--given", metavar="JSON", help="Filter by visible facts only")
    args = parser.parse_args()
    rows = list(histories())
    if args.record:
        with args.record.open("x") as stream:
            for row in rows:
                print(json.dumps(row, separators=(",", ":")), file=stream)
    try:
        result = summarize(rows) if args.given is None else ask(rows, parse(args.given))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
