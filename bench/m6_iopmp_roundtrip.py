#!/usr/bin/env python3
"""Restore-checked first write to BeagleV-Fire's GEM0 IOPMP.

This experiment first repeats the read-only M6 preflight. If that passes, it
changes only the address field of one disabled, unlocked GEM0 region, reads the
value back, and restores the complete original register. It never enables a
region and never starts GEM DMA.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.m6_preflight import inspect as inspect_preflight  # noqa: E402
from harness.platforms.polarfire_mpu import (  # noqa: E402
    Master,
    MpuProbe,
)
from harness.rig.factory import open_rig, parse_spec  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import Rig  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402


def inspect(rig: Rig) -> dict[str, object]:
    preflight = inspect_preflight(rig)
    checks = {
        "read-only physical preflight passed": bool(preflight["ok"]),
        "disabled GEM0 register write read back": False,
        "complete original GEM0 state restored": False,
    }
    result: dict[str, object] = {
        "schema_version": 1,
        "platform": "beaglev-fire",
        "experiment": "gem0-disabled-register-roundtrip",
        "preflight": preflight,
        "roundtrip": None,
        "error": None,
        "checks": checks,
        "ok": False,
    }
    if not preflight["ok"]:
        result["error"] = "read-only preflight failed; no IOPMP write attempted"
        return result

    probe = MpuProbe(rig, Master.GEM0)
    before = tuple(region.raw for region in probe.snapshot())
    try:
        roundtrip = probe.roundtrip_disabled()
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    after = tuple(region.raw for region in probe.snapshot())
    checks["disabled GEM0 register write read back"] = (
        roundtrip.staged != roundtrip.before
        and roundtrip.staged >> 56 == 0
    )
    checks["complete original GEM0 state restored"] = (
        roundtrip.restored == roundtrip.before and after == before
    )
    result["roundtrip"] = asdict(roundtrip)
    result["ok"] = all(checks.values())
    return result


def run(backend: str, workdir: Path) -> dict[str, object]:
    backend_name, _ = parse_spec(backend)
    if backend_name not in ("serial", "metal"):
        raise ValueError("the M6 IOPMP roundtrip requires a physical serial backend")
    workdir = workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(f"{workdir} already contains an M6 IOPMP roundtrip")

    raw = open_rig(backend, workdir=str(workdir))
    if raw.name != "gateport-serial":  # defensive against a factory regression
        raw.close()
        raise ValueError("serial backend did not produce a physical GatePort")
    transcript = Transcript(
        str(transcript_path),
        meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)},
    )
    rig = TranscribingRig(raw, transcript)
    try:
        result = inspect(rig)
    finally:
        try:
            rig.close()
        finally:
            transcript.close()
    result["artifacts"] = {
        "transcript": os.path.relpath(transcript_path, REPO),
    }
    with verdict_path.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args(argv)
    result = run(args.backend, args.workdir)
    checks = result["checks"]
    assert isinstance(checks, dict)
    for check, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    if result["error"]:
        print(f"error: {result['error']}")
    print(f"verdict: {args.workdir / 'verdict.json'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
