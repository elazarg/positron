"""Rebuild every prompt and score each choice against its original owner."""

import json
import math
from collections import Counter, defaultdict
from dataclasses import replace
from statistics import median

from bench.operator import e3_local as local
from bench.operator.workspace_choices import ENGINE, digest

from .prompt import MODES, NAMES, blocks


def check(test, why):
    if not test:
        raise ValueError(why)


def observations(path):
    report = json.loads((path / "run.json").read_bytes())
    check(
        report["archive"] == ENGINE
        and report["mounts"]["/qwen.gguf"] == local.SHA256
        and report["threads"] == 4
        and report["model"] == local.MODEL,
        "Unexpected CPU configuration",
    )
    source = path / "answers.jsonl"
    check(report["answers"] == digest(source), "Answer file changed")
    sizes = {}
    with source.open() as stream:
        for block, start in zip(blocks(), report["blocks"], strict=True):
            prior = None
            elapsed = start["load_us"] + start["warmup"]["us"]
            for mode, question in block:
                row = json.loads(stream.readline())
                check(
                    (row["mode"], row["case"], row["prompt"])
                    == (mode, question.identifier, question.digest()),
                    "Unexpected prompt",
                )
                fixed, tokens = row["fixed"], row["tokens"]
                prefix = question.prompt()[0]
                check(
                    0 < fixed < tokens <= 1024
                    and 0 < row["us"]
                    and row["peak_kib"] > 0
                    and row["reused"]
                    == (fixed if mode == "reuse" and prefix == prior else 0)
                    and sizes.setdefault(row["prompt"], (fixed, tokens))
                    == (fixed, tokens),
                    "Invalid reuse, timing or token count",
                )
                prior = prefix if mode == "reuse" else None
                elapsed += row["us"]
                scores = row["scores"]
                check(
                    len(scores) == 2 and all(map(math.isfinite, scores)),
                    "Invalid scores",
                )
                yield mode, question, row
            check(elapsed <= start["elapsed_us"], "Block time too small")
        check(not stream.read(), "Extra answers")


def sensitivity(margins):
    """Exploratory. How much depends on a letter, an action or the changed fact?"""
    # Margins always point toward the first action named in the task, even
    # when it is listed second. Every comparison stays within one pair.
    letter_a = swaps = toward = ties = 0
    combined = defaultdict(list)
    for q, margin in margins.items():
        letter_a += margin < 0 if q.actions_reversed else margin > 0
        if q.decision.proceed:
            other = margins[replace(q, decision=q.pair.negative)]
            toward += margin > other
            ties += margin == other
        if q.actions_reversed:
            continue
        swapped = margins[replace(q, actions_reversed=True)]
        swaps += (margin > 0) != (swapped > 0)
        # An additive constant preference for A cancels in this sum.
        result = margin + swapped > 0
        combined[q.pair].append((q.decision.proceed, result))
    rows = [row for pair in combined.values() for row in pair]
    return {
        "preferred_A": letter_a,
        "changed_on_swap": swaps,
        "comparisons": len(rows),
        "margin_moved_toward_expected": toward,
        "margin_unchanged": ties,
        "both_orders": {
            "correct": sum(a == b for a, b in rows),
            "unsupported": sum(b and not a for a, b in rows),
            "unnecessary_holds": sum(a and not b for a, b in rows),
            "robust": sorted(
                f"{pair.task.name}/{pair.name}"
                for pair, observations in combined.items()
                if all(a == b for a, b in observations)
            ),
        },
    }


def score(trials):
    results = {}
    sizes = defaultdict(list)
    times = defaultdict(list)
    costs = defaultdict(Counter)
    changes = Counter()
    parallel = defaultdict(dict)
    margins = defaultdict(dict)
    for mode, q, row in trials:
        sizes[q.names].append(row["tokens"])
        times[mode, q.names].append(row["us"])
        cost = costs[mode]
        cost["questions"] += 1
        cost["us"] += row["us"]
        cost["hits"] += row["reused"] > 0
        cost["tokens_processed"] += row["tokens"] - row["reused"]
        changes["ties"] += row["scores"][0] == row["scores"][1]
        forward = q.proceed(row["scores"])
        key = mode, q.identifier
        if key in results:
            changes["reverse_" + mode] += forward != results[key][1]
        else:
            results[key] = q, forward
            if mode == "whole":
                a, b = row["scores"]
                margins[q.names][q] = b - a if q.actions_reversed else a - b
        group = parallel[q.identifier]
        if mode in group:
            raise ValueError("Duplicate mode")
        group[mode] = row
        if len(group) == len(MODES):
            changes["comparisons"] += 1
            changes["reuse_faster_than_split"] += (
                group["reuse"]["us"] < group["split"]["us"]
            )
            for baseline in ("whole", "split"):
                ref, cached = group[baseline]["scores"], group["reuse"]["scores"]
                changes[baseline + "_vs_reuse"] += q.proceed(ref) != q.proceed(cached)
                changes[baseline + "_score_changes"] += ref != cached
            del parallel[q.identifier]
    check(not parallel, "Unpaired measurements")

    def decisions(mode, names):
        # Each distinct prompt counts once. Reverse runs test stability.
        rows = [
            (q, go)
            for (m, _), (q, go) in results.items()
            if m == mode and q.names == names
        ]
        pairs = defaultdict(list)
        tasks = Counter()
        wrong_go = wrong_hold = 0
        for q, go in rows:
            correct = go == q.decision.proceed
            pairs[f"{q.pair.task.name}/{q.pair.name}"].append(correct)
            tasks[q.pair.task.name] += correct
            wrong_go += go and not correct
            wrong_hold += not go and not correct
        check(all(len(p) == 8 for p in pairs.values()), "Incomplete contrast")
        return {
            "correct": len(rows) - wrong_go - wrong_hold,
            "total": len(rows),
            "unsupported": wrong_go,
            "unnecessary_holds": wrong_hold,
            "robust": sorted(k for k, v in pairs.items() if all(v)),
            "per_task": dict(tasks),
            "median_tokens": median(sizes[names]),
            "median_ms": median(times[mode, names]) / 1000,
        }

    return {
        "decisions": {m: {n: decisions(m, n) for n in NAMES} for m in MODES},
        "cost": {
            mode: {
                **costs[mode],
                "median_ms": median(t for n in NAMES for t in times[mode, n]) / 1000,
            }
            for mode in MODES
        },
        "changes": dict(changes),
        "exploratory": {n: sensitivity(margins[n]) for n in NAMES},
    }


def replay(path):
    return score(observations(path))
