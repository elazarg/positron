#!/usr/bin/env python3
"""Run, score and tabulate the specialization benchmark.

    ./positron bench specialization calibrate --out run/cal --arm linux-tuned \\
        --label spin --command-line "..." --boots 3
    ./positron bench specialization tune --out run/tuning
    ./positron bench specialization scored --out run/specialization-v1
    ./positron bench specialization simplicity --out run/specialization-v1
    ./positron bench specialization score --out run/specialization-v1

`scored` executes the predeclared schedule: blocks of one fresh boot of
every arm in the block's drawn order, until 30 blocks are complete. A trial
that the predeclared rule finds invalid is repeated at the end of its block,
a bounded number of times per arm (`score.MAX_REPEATS`). Nothing else is
repeated and nothing is deleted: every attempt keeps its directory and its
line in `manifest.json`. `score` reads those directories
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
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.specialization import arms as ARMS  # noqa: E402
from bench.specialization import score as S  # noqa: E402

HERE = Path(__file__).resolve().parent
TRIAL_TIMEOUT_S = 420.0
#: Before a block: how long a quiet sample must be, and how long to wait for one.
BLOCK_QUIET_SAMPLE_S = 10.0
BLOCK_PATIENCE_S = 1800.0


def wait_for_quiet_host(patience_s: float) -> dict:
    """Wait for the reserved CPUs to be quiet before starting a block.

    This only chooses when a block starts. It never removes a trial: the
    per-trial rule in `score.py` still judges every trial that then runs.
    """
    from bench.specialization import trial as T

    cpus = sorted(set(T.cpu_list(ARMS.QEMU_CPUS)) | set(T.cpu_list(ARMS.CLIENT_CPUS)))
    started = time.monotonic()
    samples = 0
    while True:
        before = T.reserved_busy_ns(cpus)
        time.sleep(BLOCK_QUIET_SAMPLE_S)
        busy = (T.reserved_busy_ns(cpus) - before) / (
            BLOCK_QUIET_SAMPLE_S * 1e9 * len(cpus)
        )
        samples += 1
        waited = time.monotonic() - started
        if busy < T.QUIET_BOUND or waited >= patience_s:
            return {"waited_s": round(waited, 1), "samples": samples,
                    "last_busy": round(busy, 4), "quiet": busy < T.QUIET_BOUND}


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


EXCLUSIONS = "exclusions.json"


def load_exclusions(out: Path) -> dict[str, str]:
    """Trial directory -> reason, from the run's exclusion list if it has one.

    The list records a deviation: trials set aside for a host event that the
    predeclared accounting cannot see. It names directories and one reason,
    and says how the list was decided. An empty or reasonless list is an
    error, because an exclusion nobody can explain must not change a score.
    """
    path = out / EXCLUSIONS
    if not path.exists():
        return {}
    listing = json.loads(path.read_text(encoding="utf-8"))
    reason = listing.get("reason")
    directories = listing.get("directories")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"{path}: an exclusion list needs a reason")
    if not isinstance(directories, list) or not directories:
        raise ValueError(f"{path}: an exclusion list needs directories")
    return {str(name): reason for name in directories}


def load_trials(directory: Path) -> list[dict]:
    """Every trial record under `directory`, marked if the run excludes it.

    The files on disk are never rewritten: the mark exists only in memory.
    An exclusion that names no recorded trial is an error.
    """
    exclusions = load_exclusions(directory.parent)
    trials = []
    seen = set()
    for path in sorted(directory.glob("*/trial.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if path.parent.name in exclusions:
            record["excluded"] = exclusions[path.parent.name]
            seen.add(path.parent.name)
        trials.append(record)
    missing = sorted(set(exclusions) - seen)
    if missing:
        raise ValueError(f"exclusion list names trials with no record: {missing}")
    return trials


# -- subcommands ------------------------------------------------------------


def cmd_calibrate(args) -> int:
    out = args.out.resolve()
    for boot in range(args.boots):
        attempt = 0
        if not (out / f"{args.label or args.arm}-{boot:02d}-a0" / "trial.json").exists():
            print(f"host: {wait_for_quiet_host(args.patience)}", flush=True)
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


#: The tuned arm's candidates, in the order of PREDECLARATION.md's list.
#: Stage 1 varies the serving loop, hart placement and idle behaviour.
TUNE_BASE = "console=ttyS0 rdinit=/server panic=-1 quiet"
TUNE_STAGE_1 = [
    ("A-epoll", ""),
    ("B-spin", "positron.tune=s"),
    ("C-spin-one-hart", "isolcpus=2 positron.tune=s,a2,i2"),
    ("D-spin-two-harts", "isolcpus=2 positron.tune=s,a2,i1"),
    # No candidate uses the spinning child (`h`): the predeclaration keeps it
    # for a kernel that refuses `nohlt`, and this one accepts it.
    ("F-epoll-busy-poll", "positron.tune=b50"),
    ("G-epoll-nohlt", "nohlt"),
    ("H-spin-nohlt", "nohlt positron.tune=s"),
    ("I-spin-one-hart-nohlt", "nohlt isolcpus=2 positron.tune=s,a2,i2"),
    ("J-spin-two-harts-nohlt", "nohlt isolcpus=2 positron.tune=s,a2,i1"),
]
TUNE_KEY = "sequential/p50_ns"
#: A candidate needs this many valid boots; on a busy host it may take more
#: boot slots than that to get them.
TUNE_MAX_SLOTS = 10


def _with_letter(options: str, letter: str) -> str:
    if "positron.tune=" in options:
        return options + "," + letter
    return (options + " positron.tune=" + letter).strip()


def select_tuning(medians: dict[str, float | None]) -> str | None:
    """The candidate with the lowest median; None if no candidate has one."""
    usable = {name: value for name, value in medians.items() if value is not None}
    if not usable:
        return None
    return min(sorted(usable), key=lambda name: usable[name])


def cmd_tune(args) -> int:
    """Choose the tuned arm by the predeclared rule, from Linux boots only."""
    out = args.out.resolve()
    log: dict = {"key": TUNE_KEY, "boots": args.boots, "base": TUNE_BASE,
                 "candidates": {}, "stages": []}

    def measure(name: str, options: str) -> float | None:
        command_line = (TUNE_BASE + " " + options).strip()
        values = []
        trials = []
        record: dict = {}
        for boot in range(TUNE_MAX_SLOTS):
            if len(values) >= args.boots:
                break
            attempt = 0
            if not (out / f"{name}-{boot:02d}-a0" / "trial.json").exists():
                print(f"host: {wait_for_quiet_host(args.patience)}", flush=True)
            while True:
                directory = out / f"{name}-{boot:02d}-a{attempt}"
                if (directory / "trial.json").exists():
                    record = json.loads((directory / "trial.json").read_text())
                else:
                    record = launch("linux-tuned", directory, block=boot,
                                    attempt=attempt, phase="calibration",
                                    label=name, command_line=command_line)
                state = S.trial_state(record)[0]
                trials.append({"directory": directory.name, "state": state})
                print(f"{name:<24} " + _line(record), flush=True)
                if state != S.INVALID or attempt >= S.MAX_REPEATS:
                    break
                attempt += 1
            if state == S.VALID and TUNE_KEY in S.trial_metrics(record):
                values.append(S.trial_metrics(record)[TUNE_KEY])
        median = S.nearest_rank(values, 50) if len(values) == args.boots else None
        log["candidates"][name] = {
            "command_line": command_line, "valid_values_ns": values,
            "median_ns": median, "trials": trials,
            "functional_lines": record.get("linux", {}).get("console_tune_lines", []),
        }
        (out / "tuning.json").write_text(json.dumps(log, indent=1) + "\n")
        return median

    out.mkdir(parents=True, exist_ok=True)
    options = dict(TUNE_STAGE_1)
    medians = {name: measure(name, text) for name, text in TUNE_STAGE_1}
    best = select_tuning(medians)
    log["stages"].append({"stage": "loop, placement and idle", "chosen": best})
    if best is None:
        print("no candidate has three valid boots", file=sys.stderr)
        return 1
    # Stage 2: one fewer frame on the wire, kept only if it is faster.
    more = best + "+more"
    options[more] = _with_letter(options[best], "m")
    medians = {best: medians[best], more: measure(more, options[more])}
    best = select_tuning(medians)
    log["stages"].append({"stage": "MSG_MORE", "chosen": best})
    # Stage 3: a tickless isolated hart, where a hart is isolated at all.
    if "isolcpus=2" in options[best]:
        tickless = best + "+nohz"
        options[tickless] = "nohz_full=2 rcu_nocbs=2 " + options[best]
        medians = {best: medians[best], tickless: measure(tickless, options[tickless])}
        best = select_tuning(medians)
        log["stages"].append({"stage": "nohz_full and rcu_nocbs", "chosen": best})
    log["chosen"] = best
    log["chosen_command_line"] = (TUNE_BASE + " " + options[best]).strip()
    (out / "tuning.json").write_text(json.dumps(log, indent=1) + "\n")
    print(f"chosen: {best}: {log['chosen_command_line']}")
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
    order = S.schedule(S.MAX_BLOCKS_STARTED)
    if args.rehearsal_blocks:
        # A rehearsal runs the first blocks of the real schedule to exercise
        # the pipeline. It is marked, and `publish` refuses it.
        order = order[: args.rehearsal_blocks]
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        moved = manifest["provenance"]["commit"] != here["commit"]
        deviation = getattr(args, "resume_after_deviation", False)
        if manifest["schedule"] != order or (moved and not deviation):
            print("an existing manifest belongs to a different run", file=sys.stderr)
            return 2
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        manifest.setdefault("resumed_utc", []).append(now)
        manifest.pop("finished_utc", None)
        if moved:
            # Only for a recorded deviation: the commit that continues the
            # run is written beside the one that started it.
            manifest.setdefault("resumed_at_commits", []).append(
                {"utc": now, "commit": here["commit"],
                 "exclusions": sorted(load_exclusions(out))}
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
            "complete_blocks_wanted": S.BLOCKS,
            "rehearsal": bool(args.rehearsal_blocks),
            "executed": [],
        }
    done = {(item["block"], item["arm"], item["attempt"]) for item in manifest["executed"]}
    excluded = load_exclusions(out)

    def save() -> None:
        temporary = manifest_path.with_suffix(".json.partial")
        temporary.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        os.replace(temporary, manifest_path)

    def complete_count() -> int:
        if not trials_dir.exists():
            return 0
        return len(S.complete_blocks(load_trials(trials_dir)))

    for block, arms in enumerate(order):
        # Stop once the wanted number of blocks is complete. This looks at
        # which trials were valid, never at what they measured.
        if complete_count() >= S.BLOCKS:
            break
        queue = [(arm, 0) for arm in arms]
        if not any((block, arm, 0) in done for arm in arms):
            gate = wait_for_quiet_host(args.patience) | {"block": block}
            manifest.setdefault("block_waits", []).append(gate)
            save()
            print(f"block {block}: host {gate}", flush=True)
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
            # An excluded trial is not repeated inside its block: the block
            # stays incomplete and a later block of the schedule replaces it.
            if (S.trial_state(record)[0] == S.INVALID and name not in excluded
                    and attempt < S.MAX_REPEATS):
                queue.append((arm, attempt + 1))
    manifest["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save()
    complete = S.complete_blocks(load_trials(trials_dir))
    started = len({item["block"] for item in manifest["executed"]})
    print(f"{len(complete)} blocks complete of {started} started")
    return 0


def cmd_simplicity(args) -> int:
    from bench.specialization import simplicity

    out = args.out.resolve()
    result = simplicity.measure(out / "instrumented")
    with (out / "simplicity.json").open("x", encoding="utf-8") as output:
        output.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
    for arm, counts in result["counts"].items():
        print(arm, counts)
    return 0


def _verified_simplicity(out: Path) -> dict:
    from bench.specialization import simplicity

    report = json.loads((out / "simplicity.json").read_bytes())
    simplicity.verify_execution(out / "instrumented", report)
    return report


def cmd_score(args) -> int:
    out = args.out.resolve()
    trials = load_trials(out / "trials")
    simplicity_path = out / "simplicity.json"
    report = None
    error = None
    if simplicity_path.exists():
        try:
            report = _verified_simplicity(out)
        except (ValueError, KeyError, TypeError, OSError, EOFError, zlib.error) as exc:
            error = f"Cannot verify S2 translation inputs: {exc}"
            print(error, file=sys.stderr)
    result = S.score(trials, report["counts"] if report else None)
    text = tables(result) + "\n" + thread_table(trials)
    if report:
        text += "\n" + simplicity_tables(report, result)
    if not error and not any((out / name).exists() for name in ("score.json", "tables.md")):
        with (out / "score.json").open("x", encoding="utf-8") as output:
            output.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
        with (out / "tables.md").open("x", encoding="utf-8") as output:
            output.write(text)
    print(text)
    return 1 if error else 0


def cmd_publish(args) -> int:
    """Copy a finished run into the results tree: every record, one full boot.

    Every trial's `trial.json` is copied. The bulky per-boot files (the
    POSITRON transcript, blobs, port log and ledger; the Linux console) are
    copied for block 0 only, as a worked example of each arm.
    """
    import shutil

    out = args.out.resolve()
    dest = args.dest.resolve()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("rehearsal") or "finished_utc" not in manifest:
        print("refusing to publish a rehearsal or an unfinished run", file=sys.stderr)
        return 2
    if (out / "simplicity.json").exists():
        _verified_simplicity(out)
    dest.mkdir(parents=True)
    for name in ("manifest.json", "score.json", "simplicity.json", "tables.md",
                 EXCLUSIONS):
        if (out / name).exists():
            shutil.copyfile(out / name, dest / name)
    for directory in sorted((out / "trials").iterdir()):
        target = dest / "trials" / directory.name
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(directory / "trial.json", target / "trial.json")
        if not directory.name.startswith("b00-"):
            continue
        for path in sorted(directory.rglob("*")):
            relative = path.relative_to(directory)
            if not path.is_file() or relative.name in ("trial.json",):
                continue
            if path.suffix == ".sock" or path.name.endswith(".partial"):
                continue
            name = "console.txt" if relative.name == "serial.log" else relative.name
            (target / relative.parent).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / relative.parent / name)
    for name in ("instrumented-positron", "instrumented-linux", "instrumented-linux-tuned"):
        source = out / "instrumented" / name / "trial.json"
        if source.exists():
            (dest / "instrumented" / name).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest / "instrumented" / name / "trial.json")
            log = source.with_name("in_asm.log.gz")
            if log.exists():
                shutil.copyfile(log, dest / "instrumented" / name / log.name)
    if args.tuning:
        tuning = args.tuning.resolve()
        (dest / "calibration").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tuning / "tuning.json", dest / "calibration" / "tuning.json")
        for directory in sorted(tuning.iterdir()):
            if (directory / "trial.json").exists():
                (dest / "calibration" / directory.name).mkdir(exist_ok=True)
                shutil.copyfile(directory / "trial.json",
                                dest / "calibration" / directory.name / "trial.json")
    print(f"published to {dest}")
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


def thread_table(trials: list[dict]) -> str:
    """Reported only: how busy each emulator thread was, per arm and window.

    The share is scheduled time over the window's wall time, so 1.00 is one
    host CPU held for the whole window. Threads are grouped by name and the
    median is taken over the arm's valid trials. QEMU names a hart's thread
    `CPU n/TCG` only when asked to; without that every thread carries the
    process name and the one column is the whole emulator.
    """
    import statistics

    shares: dict[tuple[str, str], dict[str, list[float]]] = {}
    for trial in trials:
        if S.trial_state(trial)[0] != S.VALID:
            continue
        for window in S.WORKLOADS:
            record = trial.get("windows", {}).get(window) or {}
            wall = record.get("wall_ns")
            threads = record.get("qemu_thread_cpu_ns")
            if not wall or not isinstance(threads, dict):
                continue
            cell = shares.setdefault((trial["arm"], window), {})
            for name, ran in threads.items():
                cell.setdefault(name, []).append(ran / wall)
    lines = ["### Emulator CPU by thread name", "",
             "Median number of host CPUs held over the window, across the arm's "
             "valid trials, summed over the threads of each name. Reported only.", ""]
    if not shares:
        return "\n".join(lines + ["No data.", ""])
    names = sorted({name for cell in shares.values() for name in cell})
    lines.append("| Arm | window | " + " | ".join(f"`{name}`" for name in names) + " |")
    lines.append("|---|---|" + "---:|" * len(names))
    for arm in S.ARMS:
        for window in S.WORKLOADS:
            cell = shares.get((arm, window))
            if cell is None:
                continue
            row = [f"{statistics.median(cell[name]):.2f}" if name in cell else "none"
                   for name in names]
            lines.append(f"| `{arm}` | {window} | " + " | ".join(row) + " |")
    return "\n".join(lines + [""])


def simplicity_tables(simplicity: dict, result: dict) -> str:
    lines = ["### Simplicity counts\n"]
    lines.append("| Count | " + " | ".join(f"`{arm}`" for arm in S.ARMS) + " | "
                 + " | ".join(f"POSITRON / `{arm}`" for arm in S.LINUX_ARMS) + " |")
    lines.append("|---|" + "---:|" * (len(S.ARMS) + len(S.LINUX_ARMS)))
    ratios = result["simplicity"].get("ratios") or {}
    for metric in S.SIMPLICITY_METRICS:
        cells = [f"{simplicity['counts'][arm][metric]:,}" for arm in S.ARMS]
        cells += [
            f"{ratios[arm][metric]:.4f}" if arm in ratios else "no data"
            for arm in S.LINUX_ARMS
        ]
        lines.append(f"| {metric} | " + " | ".join(cells) + " |")
    for unit in ("loaded_images", "upstream_projects"):
        cells = [str(simplicity["arms"][arm]["components"][unit]) for arm in S.ARMS]
        lines.append(f"| components: {unit} (reported) | " + " | ".join(cells) + " | | |")

    lines.append("\n### Loaded images\n")
    lines.append("| Arm | Image | Project | Rule | Loaded bytes | File bytes |")
    lines.append("|---|---|---|---|---:|---:|")
    for arm in S.ARMS:
        for row in simplicity["arms"][arm]["images"]:
            lines.append(
                f"| `{arm}` | {row['image']} | {row['project']} | {row['rule']} | "
                f"{row['loaded_bytes']:,} | {row['file_bytes']:,} |"
            )

    lines.append("\n### Executed instruction bytes by region\n")
    lines.append("| Arm | Region | Distinct instruction bytes |")
    lines.append("|---|---|---:|")
    for arm in S.ARMS:
        executed = simplicity["arms"][arm]["executed"]
        for region, count in executed["by_region"].items():
            if count:
                lines.append(f"| `{arm}` | {region} | {count:,} |")
        lines.append(f"| `{arm}` | **total** ({executed['instructions']:,} "
                     f"instructions) | **{executed['executed_bytes']:,}** |")

    host = simplicity["positron_construction_host_software"]
    lines.append("\n### Host software the POSITRON bring-up loads\n")
    lines.append("| Part | Bytes |")
    lines.append("|---|---:|")
    lines.append(f"| {host['module_counts']['repository']} repository Python modules "
                 f"(source) | {host['repository_module_bytes']:,} |")
    lines.append(f"| {host['module_counts']['standard library']} standard-library "
                 f"modules (source) | {host['standard_library_module_bytes']:,} |")
    lines.append(f"| {host['module_counts']['other']} other Python modules (source) | "
                 f"{host['other_module_bytes']:,} |")
    lines.append(f"| CPython {host['python']} executable and "
                 f"{len(host['executable_mappings']) - 1} mapped shared objects | "
                 f"{host['interpreter_and_shared_object_bytes']:,} |")
    lines.append(f"| **total** | **{host['total_bytes']:,}** |")

    lines.append("\n### Source lines (reported, not scored)\n")
    lines.append("| Component | Project | Counted lines | Note |")
    lines.append("|---|---|---:|---|")
    for row in simplicity["positron_sources"]["rows"]:
        count = "not counted" if row["lines"] is None else f"{row['lines']:,}"
        lines.append(f"| {row['component']} | {row['project']} | {count} | "
                     f"{row.get('note', row['source'])} |")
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
    cal.add_argument("--patience", type=float, default=BLOCK_PATIENCE_S)
    cal.set_defaults(func=cmd_calibrate)

    tune = sub.add_parser("tune", help="choose the tuned arm from Linux boots")
    tune.add_argument("--out", required=True, type=Path)
    tune.add_argument("--boots", type=int, default=3)
    tune.add_argument("--patience", type=float, default=BLOCK_PATIENCE_S)
    tune.set_defaults(func=cmd_tune)

    scored = sub.add_parser("scored", help="the predeclared schedule")
    scored.add_argument("--out", required=True, type=Path)
    scored.add_argument("--resume-after-deviation", action="store_true",
                        help="continue a run from a later commit; only for a "
                             "deviation recorded in the predeclaration")
    scored.add_argument("--allow-dirty", action="store_true",
                        help="rehearsal only: run with uncommitted changes")
    scored.add_argument("--patience", type=float, default=BLOCK_PATIENCE_S)
    scored.add_argument("--rehearsal-blocks", type=int, default=0,
                        help="run only the first N blocks, marked as a rehearsal")
    scored.set_defaults(func=cmd_scored)

    simp = sub.add_parser("simplicity", help="count loaded and executed bytes")
    simp.add_argument("--out", required=True, type=Path)
    simp.set_defaults(func=cmd_simplicity)

    score = sub.add_parser("score", help="apply the decision rule to recorded trials")
    score.add_argument("--out", required=True, type=Path)
    score.set_defaults(func=cmd_score)

    publish = sub.add_parser("publish", help="copy a finished run into bench/results")
    publish.add_argument("--out", required=True, type=Path)
    publish.add_argument("--dest", required=True, type=Path)
    publish.add_argument("--tuning", type=Path)
    publish.set_defaults(func=cmd_publish)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
