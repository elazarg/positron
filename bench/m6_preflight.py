#!/usr/bin/env python3
"""Read-only first-boot acceptance for POSITRON on BeagleV-Fire.

This stops deliberately before the hostile-spin, interrupt, or DMA tests. Its
job is to preserve the first physical facts and reject an obviously wrong boot
handoff before any machine-protection register is changed.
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

from harness.platforms.polarfire_mpu import Master, MpuProbe  # noqa: E402
from harness.protocol import schema  # noqa: E402
from harness.rig.factory import open_rig  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import Rig  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402

PLATFORM_REVISION = "6b77f42f2fef5b6044f6ca1ce6e03c90ec07cdab"
EXPECTED_HARTS = (1, 2, 3, 4)
EXPECTED_GATE_START = 0x8000_0000
EXPECTED_GATE_LEN = 0x1B000


def _expected_pmp(hart: int) -> dict:
    claim = 0x0C20_0004 + 0x1000 * (2 * hart)
    limits = (0x0200_BFF8, 0x0201_0000, claim, claim + 4, 0x2000_8000,
              EXPECTED_GATE_START, EXPECTED_GATE_START + EXPECTED_GATE_LEN, (1 << 56) - 4)
    return {"pmpcfg0": 0x0F08_0F08_0B08_0908, "pmpaddr": [limit >> 2 for limit in limits]}


def _has_extension(misa: int, letter: str) -> bool:
    return bool(misa & (1 << (ord(letter.upper()) - ord("A"))))


def inspect(rig: Rig) -> dict:
    """Collect only observations; every operation is a read."""

    hello = rig.hello()
    hart_ids: dict[str, int] = {}
    misa: dict[str, int] = {}
    pmp: dict[str, dict] = {}
    for hart in EXPECTED_HARTS:
        hart_ids[str(hart)] = rig.sysreg("mhartid", hart=hart)
        misa[str(hart)] = rig.sysreg("misa", hart=hart)
        pmp[str(hart)] = {
            "pmpcfg0": rig.sysreg("pmpcfg0", hart=hart),
            "pmpaddr": [
                rig.sysreg(f"pmpaddr{index}", hart=hart)
                for index in range(8)
            ],
        }

    time_before = rig.sysreg("time", hart=hello.boot_hart)
    time_after = rig.sysreg("time", hart=hello.boot_hart)
    gem0 = MpuProbe(rig, Master.GEM0).snapshot()
    gem0_json = [asdict(region) for region in gem0]
    for region in gem0_json:
        region["permissions"] = int(region["permissions"])

    expected_ids = {str(hart): hart for hart in EXPECTED_HARTS}
    checks = {
        "gate protocol is current": hello.proto_ver == schema.PROTO_VERSION,
        "expected gate revision": hello.gate_ver == 5,
        "four U54 harts reported": hello.nharts == len(EXPECTED_HARTS),
        "U54_1 is the boot hart": hello.boot_hart == EXPECTED_HARTS[0],
        "gate occupies the audited physical range": (
            hello.gate_start == EXPECTED_GATE_START
            and hello.gate_len == EXPECTED_GATE_LEN
        ),
        "physical hart ids are U54_1 through U54_4": hart_ids == expected_ids,
        "every application hart reports RV64 S/U privilege": all(
            value >> 62 == 2
            and _has_extension(value, "S")
            and _has_extension(value, "U")
            for value in misa.values()
        ),
        "physical time advances": time_after > time_before,
        "eight CPU PMP entries match the expected U54 layout": all(
            pmp[str(hart)] == _expected_pmp(hart) for hart in EXPECTED_HARTS
        ),
        "GEM0 exposes eight known-format IOPMP regions": (
            len(gem0) == 8
            and all(region.address_mode in (0, 3) for region in gem0)
            and all(region.reserved == 0 for region in gem0)
        ),
        "GEM0 has no immutable access grant": not any(
            region.locked and region.grants_access for region in gem0
        ),
    }
    return {
        "schema_version": 1,
        "platform": "beaglev-fire",
        "platform_revision": PLATFORM_REVISION,
        "hello": asdict(hello),
        "hart_ids": hart_ids,
        "misa": misa,
        "time": {"before": time_before, "after": time_after},
        "cpu_pmp": pmp,
        "gem0_iopmp": gem0_json,
        "checks": checks,
        "ok": all(checks.values()),
    }


def run(backend: str, workdir: Path) -> dict:
    workdir = workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(f"{workdir} already contains an M6 preflight")

    raw = open_rig(backend, workdir=str(workdir))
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
    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args(argv)
    result = run(args.backend, args.workdir)
    for check, passed in result["checks"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    print(f"verdict: {args.workdir / 'verdict.json'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
