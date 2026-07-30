#!/usr/bin/env python3
"""Run balanced M4 diagnosis arms on fresh machines and publish a comparison."""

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

from bench.m4_diagnosis import _arm, run  # noqa: E402

CONTROL_ARMS = ("static", "adjacent", "planner0", "hand")
SCENARIOS = ("c0", "c1")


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


def _tokens(cost: dict) -> int | str:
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
    return "—" if tokens is None else tokens


def _report(document: dict) -> str:
    lines = [
        "# M4 behavior-selected diagnosis comparison",
        "",
        "Every arm received both target variants on fresh machines. Both pointer",
        "repairs were structurally plausible and completed when tried against a",
        "revocable RAM result; the arm selected the final committed repair.",
        "",
        f"- source: `{document['source']}`",
        f"- generated: {document['generated']}",
        "",
        "| trial | scenario | arm | kind | decision | score | decision ms | final result | tokens |",
        "|---:|---|---|---|---|---:|---:|---:|---:|",
    ]
    for result in document["results"]:
        outcome = result["outcome"]
        decision = outcome["decision"]
        action = decision.get("action", "invalid")
        if action == "repair":
            action += f" {decision.get('candidate')}"
        score = outcome["score"]
        final = outcome["final_result"]
        lines.append(
            f"| {result['trial']} | {result['scenario']} | {result['arm']} | "
            f"{result['arm_kind']} | {action} | "
            f"{score['passed']}/{score['total']} | "
            f"{outcome['decision_ns'] / 1e6:.3f} | "
            f"{'—' if final is None else final} | "
            f"{_tokens(result.get('arm_cost') or {})} |"
        )

    by_name: dict[str, list[dict]] = {}
    for result in document["results"]:
        by_name.setdefault(result["arm"], []).append(result)

    def fractions(group: list[dict]) -> list[float]:
        return [item["outcome"]["score"]["fraction"] for item in group]

    lines += ["", "## Mechanical comparisons", ""]
    planner = by_name.get("planner0:probe", [])
    static = by_name.get("static-first-candidate", [])
    adjacent = by_name.get("planner0:adjacent", [])
    hand = by_name.get("tuned-by-hand", [])
    if planner and static:
        ps, ss = fractions(planner), fractions(static)
        lines.append(
            f"- probe planner {'beats' if statistics.mean(ps) > statistics.mean(ss) else 'does not beat'} "
            f"the static first-candidate policy (mean {statistics.mean(ps):.3f} "
            f"vs {statistics.mean(ss):.3f})."
        )
    if planner and adjacent:
        ps, ads = fractions(planner), fractions(adjacent)
        lines.append(
            f"- probe planner {'beats' if statistics.mean(ps) > statistics.mean(ads) else 'does not beat'} "
            f"the M0 adjacency policy (mean {statistics.mean(ps):.3f} vs "
            f"{statistics.mean(ads):.3f})."
        )
    if planner and hand:
        ps, hs = fractions(planner), fractions(hand)
        lines.append(
            f"- probe planner {'matches' if ps == hs else 'does not match'} "
            f"the disclosed hand control ({statistics.mean(ps):.3f} vs "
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
                f"{'beats' if min(ms) > max(ps) else 'does not beat'} "
                f"planner0:probe (mean {statistics.mean(ms):.3f} vs "
                f"{statistics.mean(ps):.3f})."
            )
    if not minds:
        lines.append(
            "- No live mind arm is in this control run; no judgment verdict is "
            "available from it."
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
        for scenario in SCENARIOS:
            for index, spec in enumerate(arm_specs):
                arm = _arm(spec, mind_command)
                arm_workdir = workdir / (
                    f"t{trial:02d}-{scenario}-{index:02d}-{_slug(arm.name)}"
                )
                print(
                    f"trial {trial}/{trials} {scenario}: "
                    f"running {arm.name} ({arm.kind})",
                    flush=True,
                )
                result = run(
                    arm,
                    arm_workdir,
                    target_candidate=scenario,
                )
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
        "scenarios": list(SCENARIOS),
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
