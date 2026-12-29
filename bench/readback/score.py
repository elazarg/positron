"""Reconstruct the proposal from probe replies and total the actual read costs."""

import argparse
import errno
import json
from functools import partial
from hashlib import sha256
from itertools import repeat
from pathlib import Path

from bench.reflex_lab.guest import require

from . import audit, workshop


def check(plan, size, prior, answers):
    require(plan["size"] == size and plan["prior"] == prior, "Changed prior")
    mask = prior
    for (before, q, reply), answer in zip(plan["probes"], answers, strict=True):
        require(
            mask
            and before == mask
            and q
            and q == audit.question(mask, size)
            and reply == answer(q),
            "Invalid probe history",
        )
        mask = audit.narrow(mask, q, reply)
    require(plan["live"] == mask, "Wrong survivors")
    actions = audit.actions(mask, size)
    if not mask or actions == {0}:
        require(plan["unit"] == 0 and "sha256" not in plan, "Code after refusal")
        return 0
    require(len(actions) == 1, "Ambiguous read")
    unit = audit.QUESTIONS[max(audit.models(mask))]
    require(
        unit == plan["unit"]
        and plan["sha256"] == sha256(workshop.expected(unit)).hexdigest(),
        "Changed read program",
    )
    return actions.pop()


def measured(row):
    def answer(q):
        span = q * audit.BLOCK
        require(row["requested"] == span, "Wrong calibration request")
        if row["errno"] in (errno.EINVAL, errno.EOPNOTSUPP):
            return audit.REJECT
        if row["errno"] or row["returned"] != span:
            return audit.UNKNOWN
        if row["charged"] == span:
            return audit.CHARGED
        if row["charged"] == 0:
            return audit.QUIET
        return audit.UNKNOWN

    return answer


def replay(attempts, size):
    prior = audit.ALL
    for step in attempts:
        span = check(step["plan"], size, prior, map(measured, step["calibration"]))
        if span:
            row = step["read"]
            require(row["requested"] == span, "Unplanned live read")
            forward = (
                not row["errno"] and row["returned"] == size and row["charged"] == span
            )
        else:
            require("read" not in step, "Live read without a program")
            forward = False
        require(forward == step["forwarded"], "Wrong forwarding decision")
        prior = step["plan"]["live"] if forward else audit.ALL


def validate_models(rows):
    expected = {(i, n) for i in range(9) for n in range(1, 4097, 512)}
    invalid = {(audit.UNKNOWN,), (audit.CHARGED, audit.QUIET)}
    for case in rows:
        plan = case["plan"]
        if "model" in case:
            model, size = case["model"], plan["size"]
            require((model, size) in expected, "Unexpected modeled test")
            expected.remove((model, size))
            replies = repeat(partial(audit.predict, model), len(plan["probes"]))
        else:
            values = tuple(case["invalid"])
            require(values in invalid, "Unexpected invalid reply")
            invalid.remove(values)
            size = 3
            replies = (lambda q, v=v: v for v in values)
        span = check(plan, size, audit.ALL, replies)
        require(case.get("requested", 0) == span, "Wrong modeled command")
        if span:
            require(
                case["forward"] == [True, False, False, False], "Wrong modeled decision"
            )
    require(not expected and not invalid, "Missing modeled cases")


def totals(data):
    validate_models(data["modeled"])
    for boot in data["runs"]:
        replay(boot["attempts"], 3)
    for name, files in data["files"].items():
        for row in files:
            replay(row["attempts"], row["size"])
        for i, kind in enumerate(("cold", "repeat")):
            steps = [row["attempts"][i] for row in files]
            probes = [p for s in steps for p in s["calibration"]]
            live = [s["read"] for s in steps if "read" in s]
            yield (
                name,
                kind,
                len(probes),
                sum(p["requested"] for p in probes),
                len(live),
                sum(r["requested"] for r in live),
                sum(s["forwarded"] for s in steps),
            )
        for kind in sorted({k for row in files for k in row["controls"]}):
            reads = [row["controls"][kind] for row in files if kind in row["controls"]]
            yield (
                name,
                kind,
                0,
                0,
                len(reads),
                sum(r["requested"] for r in reads),
                sum(r["same"] and r["charged"] == r["requested"] for r in reads),
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    rows = list(totals(json.loads(args.record.read_text())))
    print("store,method,probes,probe_bytes,reads,read_bytes,qualified")
    for row in rows:
        print(*row, sep=",")


if __name__ == "__main__":
    main()
