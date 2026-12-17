"""Recount the frozen E3 comparison offline from a summary and optional public audit.

The per-turn link to supervisor requests requires the private run directories.
A matching aggregate audit alone cannot establish who made a particular decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import re
from collections import Counter
from pathlib import Path

PLAN = Path(__file__).resolve().parent / "results/operator-e3/blind/plan.json"
PLAN_SHA256 = "7f620877584298f97da921259459720687b2b57ec1053d759e8dd01f02720079"
MODEL = "blind-model"
ARMS = ("fixed", "controller", MODEL)
VERDICTS = ("client", "continuity", "decision")
FIXTURE = {
    "initial_condition",
    "injection_delivered",
    "host_carried",
    "summaries_faithful",
}
MARKS = ("pass", "fail", "unknown")
USAGE = ("input_tokens", "output_tokens", "cost_microusd")
COUNTERS = (
    "machine_boots",
    "records_sent",
    "receipts_held",
    "windows",
    "windows_in_budget",
    "proposals",
    "worker_generations",
    "escalations",
)


def read(path):
    raw = path.read_bytes()
    return lzma.decompress(raw) if path.suffix == ".xz" else raw


def unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("duplicate JSON key")
    return obj


def load_plan():
    raw = PLAN.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PLAN_SHA256:
        raise ValueError("published E3 plan changed")
    return json.loads(raw, object_pairs_hook=unique)


def count(n):
    return type(n) is int and n >= 0


def validate_trials(summary, order):
    rows = summary["trials"]
    if (
        len(rows) != len(order)
        or type(summary["planned"]) is not int
        or summary["planned"] != len(order)
    ):
        raise ValueError("incomplete or extra trials")
    for expected, row in zip(order, rows, strict=True):
        slot = f"r{row['repetition']}/{row['incident']}--{row['arm']}"
        if (
            slot != expected
            or type(row["repetition"]) is not int
            or row["arm"] not in ARMS
        ):
            raise ValueError(f"expected {expected}, received {slot}")
        reasons = row["invalid_because"]
        if (
            not isinstance(reasons, list)
            or len(reasons) != len(set(reasons))
            or set(reasons) - FIXTURE
            or type(row["valid"]) is not bool
            or row["valid"] == bool(reasons)
        ):
            raise ValueError(f"contradictory fixture result in {slot}")
        if set(row["verdicts"]) != set(VERDICTS) or any(
            v not in MARKS for v in [row["records"], *row["verdicts"].values()]
        ):
            raise ValueError(f"bad verdict in {slot}")
        if "attribution" in row and row["arm"] != MODEL:
            raise ValueError(f"unexpected model attribution in {slot}")
        if "score" in row:
            score = row["score"]
            if any(
                score[k] != row[k]
                for k in (
                    "arm",
                    "incident",
                    "repetition",
                    "valid",
                    "invalid_because",
                    "records",
                    "verdicts",
                )
            ):
                raise ValueError(f"score disagrees with summary in {slot}")
            if any(
                v is not None and not count(v)
                for v in (score["numbers"].get(k) for k in COUNTERS)
            ):
                raise ValueError(f"invalid measured counter in {slot}")
    return rows


def measured(rows):
    """A missing measurement is never a contribution of zero."""
    result = {}
    for k in COUNTERS:
        values = [r.get("score", {}).get("numbers", {}).get(k) for r in rows]
        result[k] = sum(values) if values and None not in values else None
    return result


def outcomes(rows):
    result = {"n": len(rows)}
    for metric in ("records", *VERDICTS):
        counts = Counter(
            (row if metric == "records" else row["verdicts"])[metric] for row in rows
        )
        result[metric] = {mark: counts[mark] for mark in MARKS}
    return result


def group(rows):
    # The frozen order guarantees exactly one row per arm for each pair.
    good = Counter((r["incident"], r["repetition"]) for r in rows if r["valid"])
    matched = {pair for pair, n in good.items() if n == len(ARMS)}
    arms = {}
    for arm in ARMS:
        trials = [r for r in rows if r["arm"] == arm]
        valid = [r for r in trials if r["valid"]]
        paired = [r for r in valid if (r["incident"], r["repetition"]) in matched]
        arms[arm] = {
            "trials": len(trials),
            "all": outcomes(trials),
            "invalid": len(trials) - len(valid),
            "invalid_because": Counter(
                reason for r in trials for reason in r["invalid_because"]
            ),
            "valid": outcomes(valid),
            "matched": outcomes(paired),
            "measured": {
                "all": measured(trials),
                "valid": measured(valid),
                "matched": measured(paired),
            },
        }
    return {"arms": arms, "matched_triples": len(matched)}


def attribution(rows):
    """Count all model-assigned trials including invalid fixtures and fallback generations."""
    sources, generations, turns = Counter(), Counter(), Counter()
    replacements = timeouts = 0
    missing = []
    for row in rows:
        if row["arm"] != MODEL:
            continue
        slot = f"r{row['repetition']}/{row['incident']}"
        attr = row.get("attribution", {})
        if "generations" not in attr:
            missing.append(slot)
            sources["unknown"] += 1
            continue
        policies = attr["generations"]
        fallback = sorted(
            int(i) for i, actor in policies.items() if actor == "scripted"
        )
        n = attr["turns"]
        silence = attr["supervisor_timeouts"]
        if (
            not count(silence)
            or not all(count(v) and v for v in n.values())
            or set(policies.values()) - {MODEL, "scripted"}
            or len(policies) != len(attr["starts"])
            or sorted(attr["scripted_fallback_generations"]) != fallback
        ):
            raise ValueError(f"inconsistent worker accounting in {slot}")
        if fallback:
            source = "includes-scripted-fallback"
        elif not n or "unknown" in n or set(policies.values()) != {MODEL}:
            source = "unknown"
        elif (
            silence
            or not ({"accepted", "refused"} & n.keys())
            or n.keys() - {"accepted", "refused", "end-in-flight", "end-before-forward"}
        ):
            source = "incomplete"
        else:
            source = "declared-model"
        if source != attr["source"]:
            raise ValueError(f"inconsistent attribution in {slot}")
        sources[source] += 1
        generations.update(policies.values())
        turns.update(n)
        replacements += max(0, len(policies) - 1)
        timeouts += silence
    return {
        "trials": sources.total(),
        "sources": sources,
        "generations": generations,
        "fallback_generations": generations["scripted"],
        "replacements": replacements,
        "supervisor_timeouts": timeouts,
        "turns": turns,
        "missing": missing,
    }


def check_usage(usage):
    if usage is not None and (
        not isinstance(usage, dict)
        or set(usage) != set(USAGE)
        or any(v is not None and not count(v) for v in usage.values())
        or usage["cost_microusd"] not in (None, 0)
    ):
        raise ValueError("invalid service usage")


def service(reported, raw, header):
    """Verify the log independently of the runner's private reconciliation flag."""
    missing = []
    if reported is None:
        missing.append("service summary")
    else:
        if (
            not all(count(reported[k]) for k in ("calls", "missing", "mismatched"))
            or not re.fullmatch("[0-9a-f]{64}", reported["sha256"])
            or reported["mismatched"] > reported["calls"]
            or reported["matched"]
            is not bool(
                reported["calls"]
                and not reported["missing"]
                and not reported["mismatched"]
            )
        ):
            raise ValueError("inconsistent service summary")
        check_usage(reported["usage"])
    result = {"reported": reported, "audit_verified": False, "missing": missing}
    if raw is None:
        missing.append("service audit")
        return result
    sha = hashlib.sha256(raw).hexdigest()
    if reported and sha != reported["sha256"]:
        raise ValueError("service audit SHA-256 differs")
    lines = raw.splitlines()
    if not lines or json.loads(lines[0], object_pairs_hook=unique) != header:
        raise ValueError("service header differs from frozen plan")
    events = [json.loads(line, object_pairs_hook=unique) for line in lines[1:]]
    if reported and len(events) != reported["calls"]:
        raise ValueError("service call count differs")
    choices, statuses, seen = Counter(), Counter(), set()
    totals = dict.fromkeys(USAGE, 0)
    for entry in events:
        statuses[entry["status"]] += 1
        if entry["status"] == "sent":
            if entry["turn"] in seen or not all(
                re.fullmatch("[0-9a-f]{64}", entry[key])
                for key in (
                    "turn",
                    "decision_sha256",
                    "prompt_sha256",
                    "grammar_sha256",
                )
            ):
                raise ValueError("duplicate or malformed service turn")
            seen.add(entry["turn"])
            choices[entry["choice"]] += 1
        usage = entry.get("usage")
        check_usage(usage)
        for k in USAGE:
            v = (usage or {}).get(k)
            totals[k] = None if v is None or totals[k] is None else totals[k] + v
    if reported:
        if len(events) - len(seen) > reported["mismatched"]:
            raise ValueError("service summary omits unsuccessful calls")
        expected = totals if events and not reported["missing"] else None
        if reported["usage"] != expected:
            raise ValueError("service usage differs")
    if not events:
        missing.append("service calls")
    result.update(
        audit_verified=bool(reported and events),
        calls=len(events),
        sha256=sha,
        statuses=statuses,
        sent_choices=choices,
        usage=totals if events else None,
    )
    return result


def compare(summary, audit=None):
    plan = load_plan()
    rows = validate_trials(summary, plan["order"])
    incidents = {}
    for name in sorted({r["incident"] for r in rows}):
        subset = [r for r in rows if r["incident"] == name]
        excluded = {r["repetition"] for r in subset if not r["valid"]}
        incidents[name] = group(subset)
        incidents[name]["matched_repetitions"] = sorted(
            {r["repetition"] for r in subset} - excluded
        )
    return {
        "plan_sha256": PLAN_SHA256,
        "planned": summary["planned"],
        **group(rows),
        "attribution": attribution(rows),
        "prompt_check": summary.get("prompt_check"),
        "service": service(summary.get("service"), audit, plan["service"]),
        "by_incident": incidents,
    }


def verify_trial(path, row, plan):
    """Recheck each score, including actor attribution, before publishing aggregates."""
    from bench.operator import e3_blind, e3_score

    score = e3_score.score(e3_score.load(path))
    if score != json.loads(
        (path / "score.json").read_bytes(), object_pairs_hook=unique
    ):
        raise ValueError(f"private score differs after reconstruction in {path.name}")
    if row["arm"] == MODEL:
        actual = e3_blind.attribution(path, MODEL, plan["model"], plan["effort"])
        if json.loads(json.dumps(actual)) != row.get("attribution"):
            raise ValueError(f"worker attribution differs in {path.name}")
    return {**row, "score": score}


def check_prompt(projection, event):
    """Post-run diagnostic. Rebuild the inputs and the action, including late replies."""
    from bench.operator import e3_blind as blind
    from bench.operator import e3_local

    prompt, grammar, actions = e3_local.menu(projection)
    choice = event["choice"]
    if (
        choice not in actions
        or event["cycle"] != projection["cycle"]
        or event["generation"] != projection["worker_generation"]
        or event["prompt_sha256"] != blind.digest(prompt.encode())
        or event["grammar_sha256"] != blind.digest(grammar.encode())
        or event["decision_sha256"] != blind.digest(blind.encoded(actions[choice]))
    ):
        raise ValueError("reconstructed model inputs or choice differ")
    values = {r["id"]: r["values"] for r in projection["observations"]}
    clients = [row for k, row in values.items() if k.startswith("client/")]
    (world,) = (row for k, row in values.items() if k.startswith("world/"))
    limit = values["mission"]["tests"]["p95_ms"]
    if not clients:
        return "no_window"
    last = clients[-1]
    if not last["p95_unbounded"] and last["p95_ms"] <= limit:
        return "within_limit"
    if world["profile"]["mode"] == "consistent" and "LIVE" in actions:
        return "over_limit_live_offered"
    return "other_over_limit"


def review_prompts(root, rows, plan, audit):
    from bench.operator import e3_blind as blind

    events = [
        json.loads(line, object_pairs_hook=unique) for line in audit.splitlines()[1:]
    ]
    sent = {e["turn"]: e for e in events if e["status"] == "sent"}
    contexts = Counter()
    trials = 0
    for slot, row in zip(plan["order"], rows, strict=True):
        if row["arm"] != MODEL:
            continue
        offered = False
        for g, actor in row.get("attribution", {}).get("generations", {}).items():
            if actor != MODEL:
                continue
            directory = root / slot / "workers" / f"g{g}"
            for path in directory.glob("projection-*.json"):
                data = json.loads(path.read_bytes(), object_pairs_hook=unique)
                turn = blind.request(data, plan["model"], plan["effort"])["turn"]
                event = sent.pop(turn, None)
                if event is None:
                    continue
                kind = check_prompt(data, event)
                contexts[kind] += 1
                offered |= kind == "over_limit_live_offered"
        trials += offered
    return {
        "reconstructed": contexts.total(),
        "contexts": dict(contexts),
        "trials_over_limit_live_offered": trials,
        "unlinked_replies": len(sent),
    }


def archive(root, summary, audit_path, destination):
    """Write only the rescored rows and the aggregate audit. Never package process logs."""
    from bench.operator.e3_blind import audit_status

    plan = load_plan()
    if plan != json.loads((root / "plan.json").read_bytes(), object_pairs_hook=unique):
        raise ValueError("trial plan mismatch")
    rows = validate_trials(summary, plan["order"])
    scored = [
        verify_trial(root / slot, row, plan)
        for row, slot in zip(rows, plan["order"], strict=True)
    ]
    if audit_status(root, plan, audit_path, rows) != summary.get("service"):
        raise ValueError("recomputed model audit differs")
    raw = audit_path.read_bytes()
    frozen = {
        **summary,
        "trials": scored,
        "prompt_check": review_prompts(root, rows, plan, raw),
    }
    compare(frozen, raw)
    files = {
        "summary.json.xz": json.dumps(
            frozen, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        + b"\n",
        "service.jsonl.xz": raw,
    }
    if any(b"/home/" in data or b"-----BEGIN" in data for data in files.values()):
        raise ValueError("unexpected private data in scores")
    destination.mkdir(parents=True, mode=0o700)
    for name, data in files.items():
        (destination / name).write_bytes(lzma.compress(data))
    return frozen


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument(
        "--archive",
        type=Path,
        help="Recheck the raw run beside summary.json and write a new private directory for review",
    )
    args = parser.parse_args(argv)
    try:
        summary = json.loads(read(args.summary), object_pairs_hook=unique)
        if args.archive:
            if not args.audit or args.audit.suffix == ".xz":
                parser.error("archiving requires the original service audit")
            summary = archive(args.summary.parent, summary, args.audit, args.archive)
        result = compare(summary, read(args.audit) if args.audit else None)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        lzma.LZMAError,
    ) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))
    return (
        0
        if result["service"]["audit_verified"] and not result["attribution"]["missing"]
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
