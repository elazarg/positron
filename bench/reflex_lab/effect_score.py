"""Reconstruct a read-effects run from its summary, without executing guest code."""

import argparse
import csv
import json
import sys
from hashlib import sha256
from itertools import product
from pathlib import Path

from . import device, effects, feedback
from . import effect_audit as audit
from .controllers import TICKS
from .guest import CELL, LAB, TRIAL, require


def fixture():
    return dict(
        zip(TICKS, (p for p, f in device.frames("thinkpad") if f is None), strict=True)
    )


def check_stream(run, row, key, packets, slack, ack, factory):
    table = row["selection"]["table"]
    program = run["programs"][str(table)]
    code = effects.expected_code(table)
    require(program["sha256"] == sha256(code).hexdigest(), f"Code {key}")
    transitions = program["transitions"]
    require(
        transitions == [[table >> k & 1] * 2 for k in range(12)],
        f"Transitions {key}",
    )
    native = feedback.replay(
        row["model"], slack, ack, transitions, TICKS, 16, factory=factory
    )
    delivered = b"".join(packets[tag] for tag, _ in native["delivered"])
    native["intact"] = delivered == b"".join(packets.values())
    native["forwarded_sha256"] = sha256(delivered).hexdigest()
    if native["intact"]:
        native["events"] = device.expected_events("thinkpad")
    require(row["native"] == native, f"Fixture {key}")
    replay = feedback.patterns(row["model"], slack, ack, transitions, factory=factory)
    require(row["replay"] == replay, f"Replay {key}")
    return replay


def check_trials(run, *, pair=False):
    require(
        run["budget"] == audit.BUDGET and run["audit"] == audit.sweep(), "Changed sweep"
    )
    require(0 < run["checker"]["bytes"] <= TRIAL - LAB, "Planner size")
    require(0 < run["stack_changed_bytes_from_top"] < CELL // 2, "Stack range")
    first = audit.choose(feedback.FAMILY, 0, 0, 1, audit.BUDGET)[3]
    expected = {
        name: {"probes": [[first, value, 0, 0]], "withheld": True}
        for name, value in (("missing", 255), ("impossible", 2))
    }
    require(run["refusals"] == expected, "Changed refusal")
    packets = fixture()
    names = feedback.PAIR if pair else (*feedback.FAMILY, *feedback.EXTRAS)
    needed = set(product(names, range(2), range(2), range(2)))
    used = set()
    for row in run["trials"]:
        key = row["model"], row["slack"], row["feedback"], row["intervene"]
        require(key in needed, f"Duplicate or unknown trial {key}")
        needed.remove(key)
        model, slack, ack, _ = key
        choice = row["selection"]
        require(choice == audit.select(*key), f"Selection {key}")
        if choice.get("withheld"):
            require(
                model in feedback.EXTRAS
                and not {"native", "replay", "observed"}.intersection(row),
                f"Withheld {key}",
            )
            continue
        if choice["witness"] is None:
            require("observed" not in row, f"Unexpected pair {key}")
        else:
            q = choice["witness"][0]
            actual = [feedback.probe(model, v) for v in (q, q | 32)]
            require(row.get("observed") == actual, f"Observation {key}")
        table = choice["table"]
        used.add(str(table))
        replay = check_stream(run, row, key, packets, slack, ack, feedback.Peer)
        if model in feedback.FAMILY:
            require(model & choice["known"] == choice["value"], f"Lost model {key}")
            require(
                audit.legal(model, slack, ack).get(table) == replay["services"]
                and not replay["failed"],
                f"Safety or cost {key}",
            )
    require(not needed and used == set(run["programs"]), "Incomplete coverage")
    if not pair:
        for group in effects.compare(run):
            args = (group["slack"], group["feedback"], group["intervene"])
            cost, count, reads, _ = audit.choose(feedback.FAMILY, *args, audit.BUDGET)
            require(
                (group["services"], group["observations"], group["calibration_reads"])
                == (cost, count, reads),
                f"Tree totals {args}",
            )


def write(run, out):
    check_trials(run)
    rows = list(effects.compare(run))
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    write(json.loads(parser.parse_args().run.read_text()), sys.stdout)
