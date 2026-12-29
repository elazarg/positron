"""Replay the longer-history archive and recompute all service totals."""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from . import effect_score, memory
from . import memory_audit as audit
from .guest import CELL, LAB, TRIAL, require
from .memory_model import EXTRA, MAPS, Slot


def check_trials(run, *, pair=False):
    require(run["audit"] == audit.sweep(), "Changed controls")
    require(0 < run["checker"]["bytes"] <= TRIAL - LAB, "Planner size")
    require(0 < run["stack_changed_bytes_from_top"] < CELL // 2, "Stack range")
    prefix = audit.select(511, 1, 9)["probes"][:4]
    require(
        run["refusals"]
        == {
            name: {
                "probes": prefix[:3] + [[prefix[3][0], reply, *prefix[3][2:]]],
                "withheld": True,
            }
            for name, reply in (("missing", 255), ("impossible", 2))
        },
        "Expected withdrawal after three valid answers",
    )
    packets = effect_score.fixture()
    names = memory.PAIR if pair else (*MAPS, EXTRA)
    needed = {(m, *mode) for m in names for mode in memory.MODES}
    used = set()
    costs = Counter()
    for row in run["trials"]:
        key = row["model"], row["revise"], row["budget"]
        require(key in needed, f"Duplicate or unknown trial {key}")
        needed.remove(key)
        model, revise, budget = key
        s = row["selection"]
        require(s == audit.select(*key), f"Selection {key}")
        used.add(str(s["table"]))
        replay = effect_score.check_stream(run, row, key, packets, 0, 1, Slot)
        if model != EXTRA:
            require(model & s["known"] == s["value"], f"Lost model {key}")
            require(
                audit.COVER[s["table"]] & (1 << model) and not replay["failed"],
                f"Uncovered arrival {key}",
            )
            costs[revise, budget] += audit.cost(s["table"])
        if revise:
            require(
                row["legacy"] == memory.control(model, s["original"]),
                f"Changed control {key}",
            )
        else:
            require("legacy" not in row, f"Unexpected control {key}")
    require(not needed and used == set(run["programs"]), "Incomplete coverage")
    if not pair:
        for group in memory.compare(run):
            revise, budget = group["revise"], group["budget"]
            cost, probes, reads, _ = audit.choose(
                audit.START, budget, audit.SEED if revise else ()
            )
            require(
                (costs[revise, budget], group["observations"], group["reads"])
                == (cost, probes, reads),
                "Wrong search totals",
            )


def compare(run):
    for group in memory.compare(run):
        yield {
            "strategy": "revise" if group["revise"] else "plan",
            "fixture": "rv64",
            **group,
        }
    for strategy in ("legacy", "always"):
        rows = [r for r in run["trials"] if r["revise"] and r["model"] != EXTRA]
        legacy = strategy == "legacy"
        totals = Counter()
        for r in rows:
            result = r["legacy"] if legacy else memory.control(r["model"], 4095)
            n = result["fixture"]
            totals.update(
                trials=1,
                observations=3 if legacy else 0,
                reads=2 if legacy else 0,
                contradictions=0,
                polling=int(not legacy),
                fixture_services=n["services"],
                fixture_failed=int(not n["ok"]),
            )
            totals.update(
                {
                    k: result["replay"][k]
                    for k in ("streams", "services", "failed", "missed", "late")
                }
            )
        yield {
            "strategy": strategy,
            "fixture": "host",
            "revise": 0,
            "budget": 3 if legacy else 0,
            **totals,
        }


def write(run, out):
    check_trials(run)
    rows = list(compare(run))
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    write(json.loads(parser.parse_args().run.read_text()), sys.stdout)
