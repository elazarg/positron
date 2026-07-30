#!/usr/bin/env python3
"""Run M4 shift arms on fresh machines and publish one comparison."""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.m4_shift import _arm, run  # noqa: E402

CONTROL_ARMS = ("static", "keyword", "planner0", "hand")


def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", value).strip("-") or "arm"


def _git_revision() -> str:
    process = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return process.stdout.strip() or "unknown"


def _report(document: dict) -> str:
    lines = [
        "# M4 numeric workload-shift comparison",
        "",
        "Every arm received a fresh machine and an independently measured numeric",
        "context. Decisions were executed while exact HTTP requests continued.",
        "This is M4-v1 evidence, not yet the multi-task go/no-go verdict.",
        "",
        f"- source: `{document['source']}`",
        f"- generated: {document['generated']}",
        "",
        "| trial | arm | kind | action | score | decision ms | configure ms | arrival epochs | HTTP p99 ms | tokens |",
        "|---:|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for result in document["results"]:
        outcome = result["outcome"]
        decision = outcome["decision"]
        action = decision.get("action", "invalid")
        if action == "borrow":
            action += f" hart{decision.get('hart')}"
        score = outcome["score"]
        cost = result.get("arm_cost") or {}
        tokens = cost.get("total_tokens", cost.get("tokens"))
        if tokens is None:
            parts = [
                value
                for key, value in cost.items()
                if key.endswith("_tokens")
                and key != "total_tokens"
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ]
            if parts:
                tokens = sum(int(value) for value in parts)
        if tokens is None:
            tokens = "—"
        lines.append(
            f"| {result.get('trial', 1)} | {result['arm']} | "
            f"{result['arm_kind']} | {action} | "
            f"{score['passed']}/{score['total']} | "
            f"{outcome['decision_ns'] / 1e6:.3f} | "
            f"{outcome['configuration_ns'] / 1e6:.3f} | "
            f"{outcome['arrival_epochs']} | "
            f"{outcome['http_p99_ns'] / 1e6:.3f} | {tokens} |"
        )

    by_name: dict[str, list[dict]] = {}
    for result in document["results"]:
        by_name.setdefault(result["arm"], []).append(result)
    static = by_name.get("static-default", [])
    planner = by_name.get("planner0:slack", [])
    hand = by_name.get("tuned-by-hand", [])

    def fractions(group: list[dict]) -> list[float]:
        return [item["outcome"]["score"]["fraction"] for item in group]

    lines += ["", "## Mechanical comparisons", ""]
    if static and planner:
        ss, ps = fractions(static), fractions(planner)
        lines.append(
            f"- planner0 {'beats' if min(ps) > max(ss) else 'does not beat'} "
            f"the static world in every trial (mean {statistics.mean(ps):.3f} "
            f"vs {statistics.mean(ss):.3f})."
        )
    if planner and hand:
        ps, hs = fractions(planner), fractions(hand)
        lines.append(
            f"- planner0 {'matches' if ps == hs else 'does not match'} the "
            f"disclosed hand-tuned control ({statistics.mean(ps):.3f} vs "
            f"{statistics.mean(hs):.3f} mean)."
        )
    minds = [
        result for result in document["results"] if result["arm_kind"] == "mind"
    ]
    if planner and minds:
        ps = fractions(planner)
        for name in sorted({mind["arm"] for mind in minds}):
            ms = fractions([mind for mind in minds if mind["arm"] == name])
            lines.append(
                f"- {name} "
                f"{'beats' if min(ms) > max(ps) else 'does not beat'} planner0 "
                f"(mean {statistics.mean(ms):.3f} vs "
                f"{statistics.mean(ps):.3f})."
            )
    if not minds:
        lines.append(
            "- No live mind arm is in this control run; no claim about judgment "
            "paying is available from it."
        )
    return "\n".join(lines) + "\n"


def compare(
    workdir: Path,
    arm_specs: list[str],
    *,
    mind_command: str | None = None,
    trials: int = 1,
) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    json_path = workdir / "comparison.json"
    report_path = workdir / "comparison.md"
    if json_path.exists() or report_path.exists():
        raise FileExistsError(f"{workdir} already contains an M4 comparison")
    if trials <= 0:
        raise ValueError("trials must be positive")

    results = []
    for trial in range(1, trials + 1):
        for index, spec in enumerate(arm_specs):
            arm = _arm(spec, mind_command)
            arm_workdir = (
                workdir / f"t{trial:02d}-{index:02d}-{_slug(arm.name)}"
            )
            print(
                f"trial {trial}/{trials}: running {arm.name} ({arm.kind})",
                flush=True,
            )
            result = run(arm, arm_workdir)
            result["trial"] = trial
            results.append(result)
            score = result["outcome"]["score"]
            print(
                f"  {score['passed']}/{score['total']} "
                f"{result['outcome']['decision']}",
                flush=True,
            )

    document = {
        "source": _git_revision(),
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "trials": trials,
        "results": results,
    }
    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    report_path.write_text(_report(document), encoding="utf-8")
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--arm", action="append", default=[])
    parser.add_argument("--mind-command")
    parser.add_argument("--trials", type=int, default=1)
    args = parser.parse_args(argv)
    specs = args.arm or list(CONTROL_ARMS)
    document = compare(
        args.workdir,
        specs,
        mind_command=args.mind_command,
        trials=args.trials,
    )
    print()
    print(f"wrote {os.path.relpath(args.workdir / 'comparison.json', REPO)}")
    print(f"wrote {os.path.relpath(args.workdir / 'comparison.md', REPO)}")
    return 0 if document["results"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
