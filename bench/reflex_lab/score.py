"""Recheck an archived discovery run without a guest or any executable input."""

import argparse
import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path

from . import audit, controllers, device, discovery
from .controllers import CHALLENGES, FAMILY, TICKS
from .guest import require

ADAPTIVE = ("task", "identify")


def check_trials(run):
    """Require one complete set of attachments, including the two surprises."""
    require(
        run["budget"] == audit.LIMIT and run["audit"] == audit.sweep(), "Changed sweep"
    )
    first = audit.choose(audit.START, 0, audit.LIMIT, "task")[2]
    expected = {
        name: {"probes": [[first, value, audit.bits(audit.START)]], "withheld": True}
        for name, value in (("missing", 255), ("impossible", 2))
    }
    require(run["refusals"] == expected, "Changed refusal")
    packets = dict(
        zip(TICKS, (p for p, f in device.frames("thinkpad") if f is None), strict=True)
    )
    trials = {}
    names = (*audit.START, *CHALLENGES)
    needed = set(product(names, (0, 1), ADAPTIVE))
    used = set()
    for row in run["trials"]:
        key = row["controller"], row["slack"], row["policy"]
        require(key in needed, f"Duplicate or unknown trial {key}")
        needed.remove(key)
        name, slack, policy = key
        spec = FAMILY[name] if isinstance(name, int) else CHALLENGES[name]
        choice = row["selection"]
        require(
            choice == audit.select(spec, slack, audit.LIMIT, policy), f"Selection {key}"
        )
        table = choice["table"]
        used.add(str(table))
        program = run["programs"][str(table)]
        code = discovery.expected_code(table)
        require(program["sha256"] == sha256(code).hexdigest(), f"Code {key}")
        transitions = program["transitions"]
        require(transitions == decisions(table), f"Transitions {key}")
        native = controllers.replay(spec, slack, transitions, TICKS, 16)
        delivered = b"".join(packets[tag] for tag, _ in native["delivered"])
        native["intact"] = delivered == b"".join(packets.values())
        native["forwarded_sha256"] = sha256(delivered).hexdigest()
        if native["intact"]:
            native["events"] = device.expected_events("thinkpad")
        require(row["native"] == native, f"Fixture {key}")
        require(
            row["replay"] == controllers.patterns(spec, slack, transitions),
            f"Replay {key}",
        )
        trials[key] = row
    require(not needed and used == set(run["programs"]), "Incomplete coverage")
    return trials


def decisions(table):
    return [[table >> key & 1, key & 3] for key in range(16)]


def control(policy, index, slack, fixed):
    """Return a control table, probes spent, and hypothesis count."""
    if policy == "oracle":
        return audit.best((index,), slack)[1], 0, 1
    if policy == "fixed":
        group = next(g for g in audit.partition(audit.START, fixed) if index in g)
        return audit.best(group, slack)[1], len(fixed), len(group)
    if policy == "unprobed":
        return audit.best(audit.START, slack)[1], 0, len(FAMILY)
    return {"always": 0xFFFF, "wire": 0xAAAA}[policy], 0, len(FAMILY)


def compare(run):
    trials = check_trials(run)
    for slack in (0, 1):
        fixed = audit.fixed(slack, audit.LIMIT)
        for policy in (*ADAPTIVE, "fixed", "oracle", "unprobed", "always", "wire"):
            totals = Counter()
            for index, spec in enumerate(FAMILY):
                if policy in ADAPTIVE:
                    row = trials[index, slack, policy]
                    s = row["selection"]
                    table, probes, survivors = (
                        s["table"],
                        len(s["probes"]),
                        s["live"].bit_count(),
                    )
                    fixture, patterns = row["native"], row["replay"]
                else:
                    table, probes, survivors = control(policy, index, slack, fixed)
                    rules = decisions(table)
                    fixture = controllers.replay(spec, slack, rules, TICKS, 16)
                    patterns = controllers.patterns(spec, slack, rules)
                legal, weights = audit.screen(index)
                safe = bool(legal[slack] & (1 << table))
                cost = audit.cost(weights, table)
                totals.update(
                    probes=probes,
                    survivors=survivors,
                    services=cost,
                    unsafe=int(not safe),
                    optimal=int(safe and cost == audit.best((index,), slack)[0]),
                    fixture_services=fixture["services"],
                    warmup=fixture["requests"][:2].count("1"),
                    fixture_failed=int(not fixture["ok"]),
                    pattern_services=patterns["services"],
                    pattern_failed=patterns["failed"],
                    missed=patterns["missed"],
                    late=patterns["late"],
                )
            yield {
                "slack": slack,
                "policy": policy,
                "fixture": "rv64" if policy in ADAPTIVE else "host",
                **totals,
            }


def write(run, out):
    rows = list(compare(run))
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    write(json.loads(parser.parse_args().run.read_text()), sys.stdout)
