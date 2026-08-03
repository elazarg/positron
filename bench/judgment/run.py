"""Run the judgment benchmark and write the report.

    ./positron bench judgment                       # the scripted control arm
    ./positron bench judgment --arm recorded:bench/judgment/arms/mind-opus5.json
    ./positron bench judgment --arm mind --mind-cmd 'claude -p --output-format json'
    ./positron bench judgment --all                 # every arm with a recorded plan

Results append to `bench/results/`, which is append-only by policy (PLAN.md §3
W4): every milestone's numbers land there with the transcript that produced
them, and nothing is ever quietly revised.

Each task runs on a **fresh machine**. The tasks mutate memory and freeze harts;
sharing a machine between them would make the second arm's numbers depend on the
first arm's mistakes.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from bench.judgment import tasks as T  # noqa: E402
from bench.judgment.arms import MindCmdArm, RecordedArm  # noqa: E402
from harness.planner0.keyword import KeywordArm  # noqa: E402
from harness.planner0.planner import Planner0  # noqa: E402

RESULTS = os.path.join(REPO, "bench", "results")
ARMS_DIR = os.path.join(REPO, "bench", "judgment", "arms")


def make_arm(spec: str, mind_cmd: str | None):
    if spec in ("planner0", "scripted", "control"):
        return Planner0()
    if spec.startswith("planner0:"):
        return Planner0(repair_policy=spec.split(":", 1)[1])
    if spec in ("keyword", "keyword-scanner"):
        return KeywordArm()
    if spec.startswith("recorded:"):
        return RecordedArm(_resolve(spec.split(":", 1)[1]))
    if spec == "mind":
        if not mind_cmd:
            raise SystemExit(
                "--arm mind needs --mind-cmd, e.g.\n"
                "  ./positron bench judgment --arm mind --mind-cmd 'claude -p --output-format json'\n"
                "It costs tokens, which is why there is no default."
            )
        return MindCmdArm(mind_cmd)
    raise SystemExit(f"unknown arm: {spec}")


def _resolve(path: str) -> str:
    if os.path.exists(path):
        return path
    alt = os.path.join(ARMS_DIR, path if path.endswith(".json") else path + ".json")
    if os.path.exists(alt):
        return alt
    raise SystemExit(f"no recorded arm at {path!r} or {alt!r}")


def run_arm(arm, which: tuple[str, ...], workdir: str, backend: str) -> list[T.TaskResult]:
    from harness.cli import Session

    out: list[T.TaskResult] = []
    for name in which:
        session = Session(backend, workdir=os.path.join(workdir, f"{arm.name}-{name}"))
        try:
            rig = session.rig
            rig.hello()
            session.transcript.note(f"judgment benchmark {name}, arm {arm.name}",
                                    arm=arm.name, arm_kind=arm.kind, task=name)
            if name == "T1":
                dtb = getattr(session.raw, "dtb", None)
                res = T.task_t1(arm, rig, dtb.summary() if dtb else {})
            elif name == "T2":
                res = T.task_t2(arm, rig)
            elif name == "T3":
                res = T.task_t3(arm, nharts=session.raw.hello().nharts)
            else:
                continue
            res.notes += f"  [transcript {os.path.relpath(session.path, REPO)}]"
            out.append(res)
            print(f"  {name:3s} {arm.name:<22s} {res.score:>5s}  "
                  f"{'OK ' if res.ok else 'no '} {res.wall_s:6.2f}s  {res.verbs:4d} verbs")
            for item, passed in res.rubric.items():
                print(f"        {'+' if passed else '-'} {item}")
        finally:
            session.close()
    return out


def environment() -> dict:
    def sh(cmd: str) -> str:
        try:
            return subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                  timeout=20).stdout.strip().splitlines()[0]
        except Exception:  # noqa: BLE001
            return "unknown"

    return {
        "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": platform.platform(),
        "python": platform.python_version(),
        "qemu": sh("qemu-system-riscv64 --version"),
        "git": sh("git -C %s rev-parse --short HEAD" % REPO),
        "dirty": bool(sh("git -C %s status --porcelain" % REPO)),
    }


def report(results: list[T.TaskResult], env: dict) -> str:
    lines = [
        "# Judgment benchmark v0 — M0",
        "",
        "DESIGN.md §13.4: *the architecture is substantially weakened if the operator's",
        "configurations are no better than static defaults; an LLM-grade mind adds nothing",
        "over a page of heuristics.* This is the first measurement against that criterion.",
        "",
        f"- when: {env['when']}",
        f"- git: {env['git']}{' (dirty tree)' if env['dirty'] else ''}",
        f"- qemu: {env['qemu']}",
        f"- host: {env['host']}, python {env['python']}",
        "",
        "Every plan below was executed against a real QEMU machine through the eight verbs.",
        "No arm is scored on what it said it would do.",
        "",
        "| task | arm | kind | score | ok | wall s | verbs | cost |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        cost = r.cost.get("usd", r.cost.get("tokens", "-"))
        lines.append(
            f"| {r.task} | {r.arm} | {r.arm_kind} | {r.score} | "
            f"{'yes' if r.ok else 'no'} | {r.wall_s:.2f} | {r.verbs} | {cost} |"
        )
    lines += ["", "## Rubrics", ""]
    for r in results:
        lines.append(f"### {r.task} — {r.arm}")
        lines.append("")
        for item, passed in r.rubric.items():
            lines.append(f"- [{'x' if passed else ' '}] {item}")
        if r.notes:
            lines.append("")
            lines.append(f"{r.notes}")
        if r.evidence:
            lines.append("")
            lines.append("```")
            lines.append(r.evidence[:2000])
            lines.append("```")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", action="append", default=[],
                    help="planner0 | planner0:skip | recorded:<file> | mind")
    ap.add_argument("--all", action="store_true",
                    help="planner0 plus every recorded arm in bench/judgment/arms/")
    ap.add_argument("--mind-cmd", default=None)
    ap.add_argument("--tasks", default="T1,T2,T3")
    ap.add_argument("--backend", default="puppet")
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--out", default=None, help="report path; default bench/results/")
    args = ap.parse_args(argv)

    specs = list(args.arm)
    if args.all or not specs:
        specs = ["planner0", "planner0:decode", "keyword"] + [
            "recorded:" + p for p in sorted(glob.glob(os.path.join(ARMS_DIR, "*.json")))
        ]
    which = tuple(t.strip().upper() for t in args.tasks.split(",") if t.strip())
    workdir = args.workdir or os.path.join(REPO, "run", "judgment-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(workdir, exist_ok=True)

    env = environment()
    results: list[T.TaskResult] = []
    for spec in specs:
        arm = make_arm(spec, args.mind_cmd)
        print(f"arm {arm.name} ({arm.kind})")
        results.extend(run_arm(arm, which, workdir, args.backend))

    os.makedirs(RESULTS, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    # "x", not "w": bench/results/ is append-only, and the stamp has only
    # second resolution, so two runs started in the same second would otherwise
    # silently overwrite each other's published numbers.  Every sibling bench
    # script refuses the same way.
    js = os.path.join(RESULTS, f"judgment-v0-{stamp}.json")
    with open(js, "x", encoding="utf-8") as f:
        json.dump({"environment": env, "results": [r.to_json() for r in results]},
                  f, indent=2, sort_keys=True)
        f.write("\n")
    md = args.out or os.path.join(RESULTS, f"judgment-v0-{stamp}.md")
    with open(md, "x", encoding="utf-8") as f:
        f.write(report(results, env) + "\n")

    print()
    print(f"wrote {os.path.relpath(js, REPO)}")
    print(f"wrote {os.path.relpath(md, REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
