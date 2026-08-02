#!/usr/bin/env python3
"""Run and judge the controlled POSITRON-versus-Linux M2 comparison."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.linux.run import run as run_linux  # noqa: E402
from bench.m2_service import run as run_positron  # noqa: E402
from bench.perf import nearest_rank  # noqa: E402

SHARED_MACHINE_FIELDS = (
    "qemu",
    "type",
    "memory_mb",
    "harts",
    "cpu",
    "nic",
    "mac",
    "guest_ip",
)


def _guest_summary(result: dict) -> dict:
    requests = result["requests"]
    return {
        "requests": requests,
        "warmups": result["warmups"],
        "p50_ns": nearest_rank(result["latency_ns"], 50),
        "p99_ns": nearest_rank(result["latency_ns"], 99),
        "elapsed_ns": result["elapsed_ns"],
        "qemu_cpu_ns": result["qemu_cpu_ns"],
        "qemu_cpu_ns_per_request": result["qemu_cpu_ns"] / requests,
        "response_sha256": result["response_sha256"],
    }


def _qemu_version(command: str) -> str:
    executable = shutil.which(command) or command
    completed = subprocess.run(
        [executable, "--version"],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.splitlines()[0]


def run(
    workdir: Path,
    ledger_path: Path,
    *,
    requests: int,
    warmups: int,
    download: bool = True,
) -> dict:
    if requests < 100:
        raise ValueError("at least 100 measured requests are required for p99")
    if warmups < 1:
        raise ValueError("at least one warmup is required")
    workdir = workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    verdict_path = workdir / "verdict.json"
    if verdict_path.exists():
        raise FileExistsError(f"{verdict_path} already exists")

    positron = run_positron(
        workdir / "positron",
        ledger_path,
        requests=requests,
        warmups=warmups,
    )
    linux = run_linux(
        workdir / "linux",
        requests=requests,
        warmups=warmups,
        download=download,
    )

    positron_summary = _guest_summary(positron)
    linux_summary = _guest_summary(linux)
    ratios = {
        "p50": positron_summary["p50_ns"] / linux_summary["p50_ns"],
        "p99": positron_summary["p99_ns"] / linux_summary["p99_ns"],
        "qemu_cpu_per_request": (
            positron_summary["qemu_cpu_ns_per_request"]
            / linux_summary["qemu_cpu_ns_per_request"]
        ),
    }
    shared_machine = {
        field: {
            "positron": positron["machine"][field],
            "linux": linux["machine"][field],
        }
        for field in SHARED_MACHINE_FIELDS
    }
    machine_matches = all(
        pair["positron"] == pair["linux"] for pair in shared_machine.values()
    )

    checks = {
        "POSITRON deployment and evidence pass": positron["ok"],
        "Linux baseline serves exact responses": linux["ok"],
        "shared QEMU machine and network configuration": machine_matches,
        "response bytes are identical": (
            positron["response_sha256"] == linux["response_sha256"]
        ),
        "POSITRON p50 is within 2x Linux": ratios["p50"] <= 2.0,
        "POSITRON p99 is within 2x Linux": ratios["p99"] <= 2.0,
        "zero steady-state operator commands": (
            positron["operator_commands_during_window"] == 0
        ),
        "zero steady-state mind invocations": (
            positron["mind_invocations_during_window"] == 0
        ),
        "zero steady-state mind tokens": (
            positron["mind_tokens_during_window"] == 0
        ),
    }
    result = {
        "requests": requests,
        "warmups": warmups,
        "percentile_method": "nearest-rank observed sample",
        "qemu_version": _qemu_version(positron["machine"]["qemu"]),
        "shared_machine": shared_machine,
        "necessary_boot_difference": {
            "positron": positron["machine"]["bios"],
            "linux": linux["machine"]["bios"],
        },
        "positron": positron_summary,
        "linux": linux_summary,
        "ratios": ratios,
        "positron_evidence": {
            "transcript": positron["transcript"],
            "ledger": positron["ledger"],
            "inventory": positron["inventory_measured"],
            "operator_commands_during_window": positron[
                "operator_commands_during_window"
            ],
            "mind_invocations_during_window": positron[
                "mind_invocations_during_window"
            ],
            "mind_tokens_during_window": positron["mind_tokens_during_window"],
        },
        "linux_artifacts": linux["artifacts"],
        "linux_evidence": {
            "verdict": os.path.relpath(
                workdir / "linux" / "verdict.json", REPO
            ),
            "console": os.path.relpath(
                workdir / "linux" / "serial.log", REPO
            ),
        },
        "verdict": checks,
        "ok": all(checks.values()),
    }
    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--warmups", type=int, default=20)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    result = run(
        args.workdir,
        args.ledger,
        requests=args.requests,
        warmups=args.warmups,
        download=not args.offline,
    )
    for guest in ("positron", "linux"):
        summary = result[guest]
        print(
            f"{guest:7} p50={summary['p50_ns'] / 1e6:.3f} ms "
            f"p99={summary['p99_ns'] / 1e6:.3f} ms "
            f"QEMU-CPU={summary['qemu_cpu_ns_per_request'] / 1e6:.3f} ms/request"
        )
    print(
        f"ratios  p50={result['ratios']['p50']:.3f} "
        f"p99={result['ratios']['p99']:.3f} "
        f"CPU={result['ratios']['qemu_cpu_per_request']:.3f}"
    )
    for check, passed in result["verdict"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
