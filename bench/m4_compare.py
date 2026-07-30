#!/usr/bin/env python3
"""Run M4 shift arms on fresh machines and publish one comparison."""

from __future__ import annotations

import argparse
import json
import os
import re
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
        "This is control data, not yet the M4 go/no-go verdict.",
        "",
        f"- source: `{document['source']}`",
        f"- generated: {document['generated']}",
        "",
        "| arm | kind | action | score | decision ms | configure ms | arrival epochs | HTTP p99 ms | tokens |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for result in document["results"]:
        outcome = result["outcome"]
        decision = outcome["decision"]
        action = decision.get("action", "invalid")
        if action == "borrow":
            action += f" hart{decision.get('hart')}"
        score = outcome["score"]
        cost = result.get("arm_cost") or {}
        tokens = cost.get("total_tokens", cost.get("tokens", "—"))
        lines.append(
            f"| {result['arm']} | {result['arm_kind']} | {action} | "
            f"{score['passed']}/{score['total']} | "
            f"{outcome['decision_ns'] / 1e6:.3f} | "
            f"{outcome['configuration_ns'] / 1e6:.3f} | "
            f"{outcome['arrival_epochs']} | "
            f"{outcome['http_p99_ns'] / 1e6:.3f} | {tokens} |"
        )

    by_name = {result["arm"]: result for result in document["results"]}
    static = by_name.get("static-default")
    planner = by_name.get("planner0:slack")
    hand = by_name.get("tuned-by-hand")
    lines += ["", "## Mechanical comparisons", ""]
    if static and planner:
        s = static["outcome"]["score"]["fraction"]
        p = planner["outcome"]["score"]["fraction"]
        lines.append(
            f"- planner0 {'beats' if p > s else 'does not beat'} the static world "
            f"({p:.3f} vs {s:.3f})."
        )
    if planner and hand:
        p = planner["outcome"]["score"]["fraction"]
        h = hand["outcome"]["score"]["fraction"]
        lines.append(
            f"- planner0 {'matches' if p == h else 'does not match'} the disclosed "
            f"hand-tuned control ({p:.3f} vs {h:.3f})."
        )
    minds = [
        result for result in document["results"] if result["arm_kind"] == "mind"
    ]
    if planner and minds:
        p = planner["outcome"]["score"]["fraction"]
        for mind in minds:
            m = mind["outcome"]["score"]["fraction"]
            lines.append(
                f"- {mind['arm']} {'beats' if m > p else 'does not beat'} planner0 "
                f"({m:.3f} vs {p:.3f})."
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
) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    json_path = workdir / "comparison.json"
    report_path = workdir / "comparison.md"
    if json_path.exists() or report_path.exists():
        raise FileExistsError(f"{workdir} already contains an M4 comparison")

    results = []
    for index, spec in enumerate(arm_specs):
        arm = _arm(spec, mind_command)
        arm_workdir = workdir / f"{index:02d}-{_slug(arm.name)}"
        print(f"running {arm.name} ({arm.kind})", flush=True)
        result = run(arm, arm_workdir)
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
    args = parser.parse_args(argv)
    specs = args.arm or list(CONTROL_ARMS)
    document = compare(
        args.workdir,
        specs,
        mind_command=args.mind_command,
    )
    print()
    print(f"wrote {os.path.relpath(args.workdir / 'comparison.json', REPO)}")
    print(f"wrote {os.path.relpath(args.workdir / 'comparison.md', REPO)}")
    return 0 if document["results"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
