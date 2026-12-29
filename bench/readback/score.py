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


def current_reads(reads, size, prior, model=None):
    """Check the live commands in order, including every refusal."""
    require(1 <= len(reads) <= 4, "Missing or excessive attempts")
    for i, r in enumerate(reads):
        require(prior & 15 and r["prior"] == prior, "Wrong live prior")
        span = min(audit.actions(prior, size) - {0})
        groups = [audit.narrow(prior, span // audit.BLOCK, n) for n in range(3)]
        unit = audit.QUESTIONS[max(audit.models(groups[2]))]
        require(
            r["requested"] == span
            and r["groups"] == groups
            and r["unit"] == unit
            and r["sha256"] == sha256(workshop.expected(unit)).hexdigest(),
            "Wrong live proposal",
        )
        if r["errno"] == errno.EINVAL:
            outcome = audit.REJECT
        elif r["errno"] is None and r["returned"] == size and r["charged"] in (0, span):
            outcome = audit.CHARGED if r["charged"] else audit.QUIET
        else:
            outcome = audit.UNKNOWN
        if model is not None:
            require(
                outcome == audit.predict(model, span // audit.BLOCK),
                "Bad modeled reply",
            )
        if outcome == audit.REJECT:
            prior = groups[0]
            continue
        require(i + 1 == len(reads), "Repeated a completed or unknown operation")
        return groups[2] if outcome == audit.CHARGED else None
    require(not prior & 15, "Stopped before trying an available method")
    return None


def validate_live_models(rows):
    expected = {(i, n) for i in range(9) for n in range(1, 4097, 512)}
    for row in rows:
        model, size = row["model"], row["size"]
        require((model, size) in expected, "Unexpected model")
        expected.remove((model, size))
        require(len(row["attempts"]) == 1 + (model < 4), "Missing attempts")
        prior = audit.ALL
        for step in row["attempts"]:
            require(step["prior"] == prior, "Wrong prior")
            prior = current_reads(step["reads"], size, prior, model)
            require(
                step["live"] == prior and bool(prior) == (model < 4), "Bad survivors"
            )
    require(not expected, "Missing models")


def replay_live(attempts, size):
    prior = None
    for step in attempts:
        if prior is not None:
            require(
                step["source"] == "retained" and "alignment" not in step,
                "Lost a supported method",
            )
        else:
            memory, length = step["alignment"]
            if length:
                require(
                    memory > 0 and step["source"] == "declared", "Missing alignment"
                )
                prior = sum(1 << i for i in range(8) if 512 * (1 << (i % 4)) == length)
            else:
                require(
                    memory == 0 and step["source"] == "unknown", "Invented declaration"
                )
                prior = audit.ALL
        prior = current_reads(step["reads"], size, prior)
        if "worker_error" in step:
            require(
                step["worker_error"] == "RigClosed" and prior,
                "Expected worker loss after transfer",
            )
            prior = None
        require(bool(prior) == step["forwarded"], "Bad live decision")


def totals(data):
    if data.get("revision_only"):
        validate_live_models(data["modeled"])
        check_reads = replay_live
    else:
        validate_models(data["modeled"])
        check_reads = replay
    for boot in data["runs"]:
        check_reads(boot["attempts"], 3)
        if boot["case"] in ("between", "inflight"):
            generations = boot["generations"]
            g = generations[0]
            interrupted = boot["case"] == "inflight"
            require(
                generations == ([g, g, g + 1] if interrupted else [g, g + 1]),
                "Wrong handoff",
            )
            require(
                ("worker_error" in boot["attempts"][1]) == interrupted,
                "Wrong failure point",
            )
    for name, files in data["files"].items():
        for row in files:
            check_reads(row["attempts"], row["size"])
        for i, kind in enumerate(("cold", "repeat")):
            steps = [row["attempts"][i] for row in files]
            if data.get("revision_only"):
                probes = []
                live = [r for s in steps for r in s["reads"]]
            else:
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
