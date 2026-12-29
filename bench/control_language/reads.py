"""How much of a read belief must survive a change of reader?"""

import argparse
import csv
import json
from itertools import product
from pathlib import Path
from typing import NamedTuple

from bench.readback import audit

SIZES = range(1, 4097, audit.BLOCK)
PRIORS = range(1, audit.ALL + 1)
# Undeclared or one declared alignment with both charge outcomes.
INITIAL = {audit.ALL, *(unit | unit << 4 for unit in audit.QUESTIONS)}


class Read(NamedTuple):
    span: int
    reject: int
    quiet: int
    charged: int


def reference(size, prior):
    spans = audit.actions(prior, size) - {0}
    if not spans:
        return (0, 0, 0, 0)
    blocks = min(spans) // audit.BLOCK
    groups = [audit.narrow(prior, blocks, reply) for reply in range(3)]
    unit = audit.QUESTIONS[max(audit.models(groups[audit.CHARGED]))]
    return (unit, *groups)


def checked(lines):
    """Verify each Rust decision by enumerating the nine machines in Python."""
    records = csv.reader(lines)
    if next(records, None) != ["size", "prior", "unit", "reject", "quiet", "charged"]:
        raise ValueError("Missing read decisions header")
    tables = {size: {} for size in SIZES}
    for (size, prior), row in zip(product(SIZES, PRIORS), records, strict=True):
        if tuple(map(int, row)) != (size, prior, *reference(size, prior)):
            raise ValueError(f"Unexpected decision for size {size} and prior {prior}")
        unit, reject, quiet, charged = map(int, row[2:])
        span = audit.rounded(size, unit) if unit else 0
        tables[size][prior] = Read(span, reject, quiet, charged)
    return tables


def reachable(table):
    """Masks the revision adapter can present for this same revision size."""
    seen = set()
    todo = INITIAL.copy()
    while todo:
        prior = todo.pop()
        seen.add(prior)
        step = table[prior]
        # Rejection may justify another attempt. After success only the
        # method survives for a later check. Quiet and failure discard it.
        for successor in (step.reject, step.charged):
            if successor & 15 and successor not in seen:
                todo.add(successor)
    return seen


def describe(table, prior):
    """Only a refusal continues the same check. Every read might be charged."""
    trace = []
    while prior and (read := table[prior]).span:
        trace.append((read.span, bool(read.reject), bool(read.quiet)))
        prior = read.reject
    spans = tuple(span for span, _, _ in trace)
    return (spans[0] if spans else 0, spans, tuple(trace))


def distinct(descriptions):
    first, spans, replies = zip(*descriptions, strict=True)
    return {
        "priors": len(first),
        "first": len(set(first)),
        "fallbacks": len(set(spans)),
        "predictions": len(set(replies)),
    }


def summarize(tables):
    views = {}
    bands = []
    for size, table in tables.items():
        descriptions = {p: describe(table, p) for p in PRIORS}
        views[size] = descriptions
        live = reachable(table)
        bands.append(
            {
                "through_bytes": size + audit.BLOCK - 1,
                "all": distinct(descriptions.values()),
                "adapter": distinct(descriptions[p] for p in live),
            }
        )
    # Ask about each size independently with the same initial belief.
    # This does not transfer a live read grant to another revision.
    across = distinct(
        tuple(zip(*(band[p] for band in views.values()), strict=True)) for p in PRIORS
    )
    return {"bands": bands, "all_sizes": across}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decisions", type=Path, help="Host readback --decisions CSV")
    args = parser.parse_args()
    with args.decisions.open(newline="") as stream:
        print(json.dumps(summarize(checked(stream)), indent=2))
