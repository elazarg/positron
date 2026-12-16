#!/usr/bin/env python3
"""Run, score and tabulate the specialization benchmark.

    ./positron bench specialization calibrate --out run/cal --arm linux-tuned \\
        --label spin --command-line "..." --boots 3
    ./positron bench specialization scored --out run/specialization-v1
    ./positron bench specialization simplicity --out run/specialization-v1
    ./positron bench specialization score --out run/specialization-v1

`scored` executes the predeclared schedule: 30 blocks, each one fresh boot
of every arm in the block's drawn order. A trial that the predeclared rule
finds invalid is repeated at the end of its block, at most twice per arm.
Nothing else is repeated and nothing is deleted: every attempt keeps its
directory and its line in `manifest.json`. `score` reads those directories
and applies `score.py`; it runs no emulator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.specialization import arms as ARMS  # noqa: E402
from bench.specialization import score as S  # noqa: E402

HERE = Path(__file__).resolve().parent
TRIAL_TIMEOUT_S = 420.0


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, check=False
    ).stdout.strip()


def provenance() -> dict:
    return {
        "commit": _git("rev-parse", "HEAD"),
        "dirty": _git("status", "--porcelain", "--", "bench", "harness", "gate",
                      "recipes", "workloads", "tools").splitlines(),
        "predeclaration_sha256": "sha256:"
        + hashlib.sha256((HERE / "PREDECLARATION.md").read_bytes()).hexdigest(),
        "qemu_cpus": ARMS.QEMU_CPUS,
        "client_cpus": ARMS.CLIENT_CPUS,
        "command_lines": ARMS.LINUX_COMMAND_LINES,
    }


def launch(arm: str, workdir: Path, *, block: int, attempt: int, phase: str,
           label: str = "", command_line: str | None = None,
           extra: list[str] | None = None) -> dict:
    """Run one trial in its own process on the client CPU and return its record."""
    argv = [
        "taskset", "-c", ARMS.CLIENT_CPUS, sys.executable, "-m",
        "bench.specialization.trial", "--arm", arm, "--workdir", str(workdir),
        "--block", str(block), "--attempt", str(attempt), "--phase", phase,
        "--label", label,
    ]
    if command_line:
        argv += ["--command-line", command_line]
    argv += extra or []
    workdir.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        argv, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, start_new_session=True,
    )
    timed_out = False
    try:
        output, _ = process.communicate(timeout=TRIAL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        timed_out = True
        # Only this trial's own process group: the emulator it started.
        os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
    path = workdir / "trial.json"
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        if timed_out:
            record["status"] = "failed"
            record["failure"] = "the trial process exceeded its time limit"
    else:
        workdir.mkdir(parents=True, exist_ok=True)
        record = {
            "schema": "specialization-trial-v1", "arm": arm, "block": block,
            "attempt": attempt, "phase": phase, "label": label, "status": "failed",
            "failure": ("the trial process exceeded its time limit" if timed_out
                        else f"the trial process wrote no record: {output[-1500:]}"),
            "host": {}, "windows": {}, "workloads": {}, "memory": {},
        }
        path.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n",
                        encoding="utf-8")
    return record


def _line(record: dict) -> str:
    state, reasons = S.trial_state(record)
    values = S.trial_metrics(record)

    def ms(key: str) -> str:
        return f"{values[key] / 1e6:.3f}" if key in values else "-"

    return (
        f"b{record['block']:>3} a{record['attempt']} {record['arm']:<12} {state:<8}"
        f" seq p50 {ms('sequential/p50_ns')} p99 {ms('sequential/p99_ns')}"
        f" cpu {ms('sequential/cpu_ns_per_request')} | paced p50"
        f" {ms('paced/p50_ns')} p99 {ms('paced/p99_ns')}"
        f" cpu {ms('paced/cpu_ns_per_request')} ms"
        + (f"  [{'; '.join(reasons)[:160]}]" if reasons else "")
    )


def load_trials(directory: Path) -> list[dict]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(directory.glob("*/trial.json"))
    ]


# -- subcommands ------------------------------------------------------------


def cmd_calibrate(args) -> int:
    out = args.out.resolve()
    for boot in range(args.boots):
        attempt = 0
        while True:
            name = f"{args.label or args.arm}-{boot:02d}-a{attempt}"
            if (out / name / "trial.json").exists():
                record = json.loads((out / name / "trial.json").read_text())
            else:
                record = launch(args.arm, out / name, block=boot, attempt=attempt,
                                phase="calibration", label=args.label,
                                command_line=args.command_line)
            print(_line(record), flush=True)
            if S.trial_state(record)[0] != S.INVALID or attempt >= args.repeats:
                break
            attempt += 1
    return 0


def cmd_scored(args) -> int:
    out = args.out.resolve()
    trials_dir = out / "trials"
    manifest_path = out / "manifest.json"
    if ARMS.LINUX_TUNED is None:
        print("the tuned arm has no command line; amend the predeclaration first",
              file=sys.stderr)
        return 2
    here = provenance()
    if here["dirty"] and not args.allow_dirty:
        print("uncommitted changes under the measured tree:", *here["dirty"],
              sep="\n  ", file=sys.stderr)
        return 2
    order = S.schedule()
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest["schedule"] != order or manifest["provenance"]["commit"] != here["commit"]:
            print("an existing manifest belongs to a different run", file=sys.stderr)
            return 2
        manifest.setdefault("resumed_utc", []).append(
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        )
    else:
        out.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema": "specialization-manifest-v1",
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "provenance": here,
            "schedule": order,
            "schedule_seed": S.SCHEDULE_SEED,
            "max_repeats": S.MAX_REPEATS,
            "executed": [],
        }
    done = {(item["block"], item["arm"], item["attempt"]) for item in manifest["executed"]}

    def save() -> None:
        temporary = manifest_path.with_suffix(".json.partial")
        temporary.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        os.replace(temporary, manifest_path)

    for block, arms in enumerate(order):
        queue = [(arm, 0) for arm in arms]
        while queue:
            arm, attempt = queue.pop(0)
            name = f"b{block:02d}-{arm}-a{attempt}"
            if (block, arm, attempt) in done:
                record = json.loads((trials_dir / name / "trial.json").read_text())
            else:
                record = launch(arm, trials_dir / name, block=block, attempt=attempt,
                                phase="scored")
                state, reasons = S.trial_state(record)
                manifest["executed"].append({
                    "block": block, "arm": arm, "attempt": attempt, "directory": name,
                    "state": state, "reasons": reasons,
                    "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                })
                save()
                print(_line(record), flush=True)
            if S.trial_state(record)[0] == S.INVALID and attempt < S.MAX_REPEATS:
                queue.append((arm, attempt + 1))
    manifest["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save()
    complete = S.complete_blocks(load_trials(trials_dir))
    print(f"{len(complete)} of {len(order)} blocks complete")
    return 0


def cmd_simplicity(args) -> int:
    from bench.specialization import simplicity

    out = args.out.resolve()
    result = simplicity.measure(out / "instrumented")
    (out / "simplicity.json").write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    for arm, counts in result["counts"].items():
        print(arm, counts)
    return 0


def cmd_score(args) -> int:
    out = args.out.resolve()
    trials = load_trials(out / "trials")
    simplicity_path = out / "simplicity.json"
    counts = None
    if simplicity_path.exists():
        counts = json.loads(simplicity_path.read_text(encoding="utf-8"))["counts"]
    result = S.score(trials, counts)
    (out / "score.json").write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "tables.md").write_text(tables(result), encoding="utf-8")
    print(tables(result))
    return 0


# -- tables for the report --------------------------------------------------

_UNITS = {
    "p50_ns": ("ms", 1e6), "p99_ns": ("ms", 1e6), "p95_ns": ("ms", 1e6),
    "max_ns": ("ms", 1e6), "mean_ns": ("ms", 1e6),
    "cpu_ns_per_request": ("ms", 1e6),
    "wire_bytes_per_request": ("bytes", 1), "wire_frames_per_request": ("frames", 1),
    "boot_to_first_reply_ns": ("s", 1e9), "guest_ram_bytes": ("MiB", 1 << 20),
    "qemu_peak_rss_bytes": ("MiB", 1 << 20),
}


def _unit(key: str) -> tuple[str, float]:
    return _UNITS[key.split("/")[-1]]


def tables(result: dict) -> str:
    lines: list[str] = []
    lines.append("### Trials\n")
    lines.append("| Arm | valid | invalid | failed | unknown |")
    lines.append("|---|---:|---:|---:|---:|")
    for arm in S.ARMS:
        row = result["census"][arm]
        lines.append(f"| `{arm}` | {row[S.VALID]} | {row[S.INVALID]} | "
                     f"{row[S.FAILED]} | {row[S.UNKNOWN]} |")
    lines.append(f"\nComplete blocks: {len(result['complete_blocks'])}.\n")

    lines.append("### Per-arm distributions across boots\n")
    lines.append("Median of the per-boot values, with [minimum, lower quartile, "
                 "upper quartile, maximum] across boots.\n")
    lines.append("| Metric | unit | " + " | ".join(f"`{arm}`" for arm in S.ARMS) + " |")
    lines.append("|---|---|" + "---|" * len(S.ARMS))
    for key in S.metric_keys():
        unit, scale = _unit(key)
        cells = []
        for arm in S.ARMS:
            spread = result["distributions"].get(arm, {}).get(key)
            if spread is None:
                cells.append("no data")
                continue
            cells.append(
                f"{spread['median'] / scale:.3f} [{spread['min'] / scale:.3f}, "
                f"{spread['q1'] / scale:.3f}, {spread['q3'] / scale:.3f}, "
                f"{spread['max'] / scale:.3f}]"
            )
        lines.append(f"| {key} | {unit} | " + " | ".join(cells) + " |")

    lines.append("\n### POSITRON over each Linux arm\n")
    lines.append("Geometric mean of the per-block ratios with its 95% bootstrap "
                 "interval. Below 1 means POSITRON's value is smaller.\n")
    lines.append("| Metric | role | " + " | ".join(
        f"over `{arm}`" for arm in S.LINUX_ARMS) + " |")
    lines.append("|---|---|" + "---|" * len(S.LINUX_ARMS))
    primary = set(S.primary_keys())
    by = {(item["key"], item["linux_arm"]): item for item in result["comparisons"]}
    for key in S.metric_keys():
        cells = []
        for arm in S.LINUX_ARMS:
            item = by[(key, arm)]
            if item["ratio"] is None:
                cells.append("no data")
                continue
            flags = ""
            if item["outcome"] == "unresolved":
                notes = [text for flag, text in (
                    (item["excludes_benefit"], "excludes a benefit"),
                    (item["excludes_cost"], "excludes a cost")) if flag]
                flags = f" ({', '.join(notes)})" if notes else ""
            cells.append(
                f"{item['ratio']:.3f} [{item['low']:.3f}, {item['high']:.3f}] "
                f"{item['outcome']}{flags}"
            )
        lines.append(f"| {key} | {'primary' if key in primary else 'reported'} | "
                     + " | ".join(cells) + " |")

    lines.append("\n### Decision\n")
    for name in ("overhead", "simplicity"):
        decision = result[name]
        lines.append(f"- {name}: **{decision['verdict']}** ({decision['label']})")
        for reason in decision["reasons"]:
            lines.append(f"  - {reason}")
    lines.append(f"- criterion 3 as written: **{result['criterion_3']}**")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    cal = sub.add_parser("calibrate", help="unscored boots of one arm")
    cal.add_argument("--out", required=True, type=Path)
    cal.add_argument("--arm", required=True, choices=list(S.ARMS))
    cal.add_argument("--label", default="")
    cal.add_argument("--command-line")
    cal.add_argument("--boots", type=int, default=3)
    cal.add_argument("--repeats", type=int, default=S.MAX_REPEATS)
    cal.set_defaults(func=cmd_calibrate)

    scored = sub.add_parser("scored", help="the predeclared schedule")
    scored.add_argument("--out", required=True, type=Path)
    scored.add_argument("--allow-dirty", action="store_true",
                        help="rehearsal only: run with uncommitted changes")
    scored.set_defaults(func=cmd_scored)

    simp = sub.add_parser("simplicity", help="count loaded and executed bytes")
    simp.add_argument("--out", required=True, type=Path)
    simp.set_defaults(func=cmd_simplicity)

    score = sub.add_parser("score", help="apply the decision rule to recorded trials")
    score.add_argument("--out", required=True, type=Path)
    score.set_defaults(func=cmd_score)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
