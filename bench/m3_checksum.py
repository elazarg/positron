#!/usr/bin/env python3
"""Run one ordinary batch workload inside an auditable PMP cell."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.notes import (  # noqa: E402
    Assurance,
    Component,
    Job,
    Ledger,
    check_against_transcript,
)
from harness.protocol.schema import Priv  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.transcript.record import read_jsonl  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402
from tools.inventory import inventory_from_transcript  # noqa: E402

GATE = REPO / "build" / "gate" / "gate.elf"
CHECKSUM = REPO / "build" / "workloads" / "checksum.elf"

HART = 1
CELL_BASE = 0x8040_0000
CELL_SIZE = 0x1_0000
CELL_SETTING = CELL_BASE | (CELL_SIZE.bit_length() - 1)
INPUT = CELL_BASE + 0x4000
RESULT = CELL_BASE + 0x6000
STACK = CELL_BASE + 0xF000
RESULT_BYTES = 24
DONE = 0x4D58_4348_4543_4B31
DEFAULT_INPUT = bytes((index * 17 + 11) & 0xFF for index in range(4096))


def fnv1a(data: bytes) -> int:
    digest = 0xCBF2_9CE4_8422_2325
    for byte in data:
        digest = ((digest ^ byte) * 0x0000_0100_0000_01B3) & ((1 << 64) - 1)
    return digest


def _load(rig, image: ElfImage) -> None:
    for address, data in image.load_plan():
        rig.poke_chunked(address, data)


def _regions(image: ElfImage) -> list[dict]:
    return [segment.summary() for segment in image.segments]


def _wait_result(rig) -> tuple[int, int, int]:
    deadline = time.monotonic() + 3.0
    last = (0, 0, 0)
    while time.monotonic() < deadline:
        last = struct.unpack("<3Q", rig.peek(RESULT, RESULT_BYTES))
        if last[2] == DONE:
            return last
        time.sleep(0.005)
    raise RuntimeError(f"checksum did not publish completion: {last!r}")


def _make_ledger(hello, memory: list[dict], image: ElfImage, transcript: Path) -> Ledger:
    ledger = Ledger(
        machine="m3-checksum-cell",
        backend=hello.backend,
        hello=hello.to_json(),
        memory=memory,
    )
    for hart in range(hello.nharts):
        ledger.declare("hart", f"hart{hart}")
    ledger.claim("hart0", "gate")
    ledger.claim(f"hart{HART}", "checksum")
    cell = ledger.declare(
        "ram",
        "ram:checksum-cell",
        base=CELL_BASE,
        length=CELL_SIZE,
    )
    cell.note = "one aligned physical range installed as this hart's PMP view"
    ledger.claim(cell.name, "checksum")

    ledger.components["checksum-worker"] = Component(
        name="checksum-worker",
        kind="workload",
        evidence="transcript pokes and enters the checksum ELF",
    )
    ledger.components["isolation:pmp-cell"] = Component(
        name="isolation:pmp-cell",
        kind="isolation",
        evidence=(
            f"transcript writes pmpcell=0x{CELL_SETTING:x} on hart{HART} "
            "before the workload enters"
        ),
    )
    ledger.jobs["checksum"] = Job(
        name="checksum",
        harts=[HART],
        regions=_regions(image)
        + [
            {"addr": INPUT, "len": len(DEFAULT_INPUT), "role": "input"},
            {"addr": RESULT, "len": RESULT_BYTES, "role": "result"},
        ],
        entry=image.symbols["_checksum_start"],
        priv="S",
        isolation="pmp-cell",
        isolation_config={
            "hart": HART,
            "base": CELL_BASE,
            "length": CELL_SIZE,
            "setting": CELL_SETTING,
            "control": "sysreg:pmpcell",
        },
        obligations=["checksum-correctness", "checksum-confinement"],
        note=(
            "device-free batch cargo; no availability obligation and no "
            "device, queue, vector, or DMA authority"
        ),
    )
    ledger.undertake(
        "checksum-correctness",
        "the published digest matches FNV-1a over the supplied bytes",
        Assurance.TESTED,
        assumptions=["the host reference and workload implement the same FNV-1a variant"],
        residual_risk="tested on one deterministic corpus; not a proof for every input",
        evidence="verdict recomputes the digest independently on the host",
        subject="checksum",
    )
    ledger.undertake(
        "checksum-confinement",
        "lower-privilege CPU accesses by the job cannot leave its 64 KiB cell",
        Assurance.ISOLATED,
        assumptions=[
            "PMP read-back exactly matches the requested TOR layout",
            "the job runs below M-mode",
            "the job owns no DMA-capable device",
        ],
        residual_risk=(
            "PMP constrains CPU accesses only; denial of service inside the "
            "assigned hart and cell remains possible"
        ),
        evidence=(
            f"{os.path.relpath(transcript, REPO)} pmpcell write/read-back; "
            "tests.test_gate_boot.TestGatePmpCell probes both sides of the boundary"
        ),
        subject="checksum",
    )
    return ledger


def run(workdir: Path, ledger_path: Path, data: bytes = DEFAULT_INPUT) -> dict:
    for path in (GATE, CHECKSUM):
        if not path.exists():
            raise FileNotFoundError(f"missing {path}; run ./positron build first")
    if data != DEFAULT_INPUT:
        raise ValueError("the evidence ledger currently describes DEFAULT_INPUT")
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(f"{workdir} already contains an M3 checksum run")

    raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(workdir)))
    transcript = Transcript(
        str(transcript_path),
        meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)},
    )
    rig = TranscribingRig(raw, transcript)
    result: dict = {}
    try:
        hello = rig.hello()
        total = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(rig.peek_chunked(hello.dtb_addr, total)).summary()
        ram = summary["memory"][0]
        if not (
            ram["base"] <= CELL_BASE
            and CELL_BASE + CELL_SIZE <= ram["base"] + ram["size"]
        ):
            raise RuntimeError("chosen PMP cell is not inside reported RAM")

        image = ElfImage.from_file(str(CHECKSUM))
        if any(
            segment.paddr < CELL_BASE or segment.end > CELL_BASE + CELL_SIZE
            for segment in image.segments
        ):
            raise RuntimeError("checksum image does not fit inside its PMP cell")
        _load(rig, image)
        rig.poke_chunked(INPUT, data)
        rig.poke(RESULT, bytes(RESULT_BYTES))
        installed = rig.sysreg("pmpcell", "w", CELL_SETTING, hart=HART)

        transcript.note(
            "name the installed batch worker",
            inventory={
                "item": "checksum-worker",
                "evidence": {
                    "regions": [
                        {"addr": segment.paddr, "len": segment.memsz}
                        for segment in image.segments
                    ],
                    "entries": [image.symbols["_checksum_start"]],
                },
            },
        )
        transcript.note(
            "name the installed hardware boundary",
            inventory={
                "item": "isolation:pmp-cell",
                "evidence": {
                    "sysregs": [
                        {"csr": "pmpcell", "hart": HART, "value": CELL_SETTING},
                    ],
                },
            },
        )
        rig.run(
            HART,
            image.symbols["_checksum_start"],
            {"a0": INPUT, "a1": len(data), "a2": RESULT, "sp": STACK},
            Priv.S,
        )
        observed = _wait_result(rig)
        rig.park(HART)
        pmp = {
            "setting": rig.sysreg("pmpcell", hart=HART),
            "addr0": rig.sysreg("pmpaddr0", hart=HART),
            "addr1": rig.sysreg("pmpaddr1", hart=HART),
            "cfg0": rig.sysreg("pmpcfg0", hart=HART) & 0xFF_FFFF,
        }
        satp = rig.sysreg("satp", hart=HART)
        surfaced = [
            event.name
            for event in rig.poll_events(0.1)
            if event.name in {"trap", "irq"}
        ]
        ledger = _make_ledger(hello, summary["memory"], image, transcript_path)
        ledger.save(str(ledger_path))
        result = {
            "input_bytes": len(data),
            "input_sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
            "expected_digest": fnv1a(data),
            "observed": {
                "digest": observed[0],
                "bytes": observed[1],
                "done": observed[2],
            },
            "pmp": pmp,
            "satp": satp,
            "surfaced_events": surfaced,
            "ledger_audit": ledger.audit(),
            "transcript": os.path.relpath(transcript_path, REPO),
            "ledger": os.path.relpath(ledger_path, REPO),
        }
    finally:
        try:
            rig.close()
        finally:
            transcript.close()

    ledger = Ledger.load(str(ledger_path))
    records = list(read_jsonl(str(transcript_path)))
    transcript_audit = check_against_transcript(ledger, records)
    inventory = inventory_from_transcript(str(transcript_path))
    result["transcript_audit"] = transcript_audit
    result["inventory_measured"] = inventory["inventory"]
    result["inventory_declared"] = ledger.inventory()
    result["inventory_notes_rejected"] = inventory["inventory_notes_rejected"]
    checks = {
        "checksum result exact": (
            result["observed"]
            == {
                "digest": result["expected_digest"],
                "bytes": len(data),
                "done": DONE,
            }
        ),
        "PMP cell setting installed": result["pmp"]["setting"] == CELL_SETTING,
        "PMP lower boundary exact": result["pmp"]["addr0"] == CELL_BASE >> 2,
        "PMP upper boundary exact": (
            result["pmp"]["addr1"] == (CELL_BASE + CELL_SIZE) >> 2
        ),
        "PMP permissions deny/allow/deny": result["pmp"]["cfg0"] == 0x08_0F_08,
        "no page table": result["satp"] == 0,
        "no surfaced fault or device IRQ": not result["surfaced_events"],
        "assurance ledger audits clean": not result["ledger_audit"],
        "ledger matches transcript": not transcript_audit,
        "inventory evidence accepted": not result["inventory_notes_rejected"],
        "measured and declared inventories agree": (
            result["inventory_measured"] == result["inventory_declared"]
        ),
        "job owns no device, queue, or vector": not any(
            resource.owner == "checksum"
            and resource.kind in {"device", "queue", "vector"}
            for resource in ledger.resources.values()
        ),
    }
    result["verdict"] = checks
    result["ok"] = all(checks.values())
    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    args = parser.parse_args(argv)
    result = run(args.workdir, args.ledger)
    print(f"digest:    0x{result['observed']['digest']:016x}")
    print(f"transcript: {result['transcript']}")
    print(f"ledger:     {result['ledger']}")
    print("inventory:  {" + ", ".join(result["inventory_measured"]) + "}")
    for check, passed in result["verdict"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
