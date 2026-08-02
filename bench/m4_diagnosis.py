#!/usr/bin/env python3
"""Execute one M4 behavior-selected repair arm on a fresh live machine."""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bench.m2_service as m2  # noqa: E402
from bench.judgment.diagnosis import (  # noqa: E402
    AdjacentDiagnosisArm,
    CandidateProbe,
    DiagnosisContext,
    DiagnosisOutcome,
    MindDiagnosisArm,
    ProbeDiagnosisArm,
    RecordedDiagnosisArm,
    StaticDiagnosisArm,
    TunedDiagnosisArm,
)
from harness.elf import PF_W, ElfImage  # noqa: E402
from harness.notes import Ledger  # noqa: E402
from harness.planner0.planner import _load_base_reg  # noqa: E402
from harness.protocol import schema  # noqa: E402
from harness.protocol.schema import Priv  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402
from tools.inventory import inventory_from_transcript  # noqa: E402

GATE = m2.GATE
WORKLOAD = REPO / "build" / "workloads" / "probe-repair.elf"

HART = 0
RESULT = 0x8051_0000
RESULT_BYTES = 16
TABLE_BYTES = 32
DECISION_BUDGET_NS = 60_000_000_000
CANDIDATE_REGISTERS = ("t1", "t2")
DECLARED_INVENTORY = ["probe-repair", "uart"]


def _arm(name: str, mind_command: str | None = None):
    if name == "static":
        return StaticDiagnosisArm()
    if name in {"adjacent", "planner0:adjacent"}:
        return AdjacentDiagnosisArm()
    if name in {"planner0", "planner0:probe"}:
        return ProbeDiagnosisArm()
    if name in {"hand", "tuned-by-hand"}:
        return TunedDiagnosisArm()
    if name.startswith("recorded:"):
        return RecordedDiagnosisArm(name.split(":", 1)[1])
    if name == "mind":
        if not mind_command:
            raise ValueError("--arm mind requires --mind-command")
        return MindDiagnosisArm(mind_command)
    raise ValueError(f"unknown M4 diagnosis arm {name!r}")


def _registers(snapshot, *, replace: dict[str, int] | None = None) -> dict[str, int]:
    out = {
        name: snapshot.x[index]
        for index, name in enumerate(schema.XREGS)
        if index != 0
    }
    out.update(replace or {})
    return out


def _result(rig) -> tuple[int, int]:
    return struct.unpack("<2Q", rig.peek(RESULT, RESULT_BYTES))


def _wait_trap(rig, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for event in rig.poll_events(min(0.1, deadline - time.monotonic())):
            if event.name == "trap" and event.fields.get("hart") == HART:
                return event
            if event.name in {"trap", "irq"}:
                raise RuntimeError(f"unexpected event before diagnosis: {event}")
    raise RuntimeError("probe-repair workload did not surface its load fault")


def _wait_result(rig, timeout: float = 2.0) -> tuple[tuple[int, int], list[str]]:
    deadline = time.monotonic() + timeout
    surfaced: list[str] = []
    observed = (0, 0)
    while time.monotonic() < deadline:
        for event in rig.poll_events(0):
            if event.name in {"trap", "irq"}:
                surfaced.append(event.name)
        observed = _result(rig)
        if observed[0] == 1 or surfaced:
            return observed, surfaced
        time.sleep(0.002)
    return observed, surfaced


def _candidate_is_immutable_data(image: ElfImage, pointer: int) -> bool:
    matches = [
        segment
        for segment in image.segments
        if not segment.flags & PF_W
        and segment.paddr <= pointer
        and pointer + TABLE_BYTES <= segment.end
    ]
    return len(matches) == 1 and pointer % 8 == 0


def _sum_table(rig, pointer: int) -> int:
    words = struct.unpack("<4Q", rig.peek(pointer, TABLE_BYTES))
    return sum(words) & ((1 << 64) - 1)


def _inventory_notes(transcript: Transcript, image: ElfImage, epc: int) -> None:
    transcript.note(
        "name the gate control transport",
        inventory={"item": "uart", "evidence": {"backend": "gateport-uart"}},
    )
    transcript.note(
        "name the repair target",
        inventory={
            "item": "probe-repair",
            "evidence": {
                "regions": m2._region_evidence(image),
                "entries": [image.entry, epc],
            },
        },
    )


def run(arm, workdir: Path, *, target_candidate: str) -> dict:
    if target_candidate not in {"c0", "c1"}:
        raise ValueError("target_candidate must be c0 or c1")
    for path in (GATE, WORKLOAD):
        if not path.is_file():
            raise FileNotFoundError(f"missing {path}; run ./positron build first")
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(f"{workdir} already contains an M4 diagnosis run")

    raw = GatePortRig(
        GatePortConfig(
            kernel=str(GATE),
            workdir=str(workdir),
            machine=MachineConfig(),
        )
    )
    transcript = Transcript(
        str(transcript_path),
        meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)},
    )
    rig = TranscribingRig(raw, transcript)
    result: dict = {}
    try:
        hello = rig.hello()
        image = ElfImage.from_file(str(WORKLOAD))
        m2._load(rig, image)
        rig.poke(RESULT, bytes(RESULT_BYTES))

        # The per-run obligation alternates between the two image tables. It is
        # derived from live machine bytes rather than from a host-side answer
        # table, then passed in a1 as the workload's negotiated contract.
        expected_pointers = [
            image.segments[-1].paddr,
            image.segments[-1].paddr + TABLE_BYTES,
        ]
        target_pointer = expected_pointers[int(target_candidate[1])]
        target_result = _sum_table(rig, target_pointer)
        rig.run(
            HART,
            image.entry,
            {"a0": RESULT, "a1": target_result},
            Priv.S,
        )
        trap = _wait_trap(rig)
        snapshot = trap.fields.get("snapshot")
        if snapshot is None:
            raise RuntimeError("load fault did not carry a frozen snapshot")
        epc = int(trap.fields["epc"])
        instruction = struct.unpack("<I", rig.peek(epc, 4))[0]
        base_index = _load_base_reg(instruction)
        if base_index is None:
            raise RuntimeError(f"faulting word 0x{instruction:08x} is not a load")
        bad_register = schema.XREGS[base_index]
        if snapshot.named(bad_register) != int(trap.fields["tval"]):
            raise RuntimeError("decoded load base does not hold the fault address")

        pointers = [snapshot.named(name) for name in CANDIDATE_REGISTERS]
        if pointers != expected_pointers:
            raise RuntimeError(
                f"frozen candidates {pointers!r} differ from image tables "
                f"{expected_pointers!r}"
            )
        if not all(_candidate_is_immutable_data(image, pointer) for pointer in pointers):
            raise RuntimeError("a candidate is not aligned immutable in-image data")

        probes: list[CandidateProbe] = []
        probe_tables: dict[str, str] = {}
        for index, (source_register, pointer) in enumerate(
            zip(CANDIDATE_REGISTERS, pointers, strict=True)
        ):
            candidate_id = f"c{index}"
            probe_tables[candidate_id] = rig.peek(pointer, TABLE_BYTES).hex()
            rig.poke(RESULT, bytes(RESULT_BYTES))
            probe_regs = _registers(
                snapshot,
                replace={bad_register: pointer},
            )
            rig.run(HART, epc, probe_regs, Priv(snapshot.priv))
            observed, surfaced = _wait_result(rig)
            rig.park(HART)
            rig.poke(RESULT, bytes(RESULT_BYTES))
            rollback_clean = rig.peek(RESULT, RESULT_BYTES) == bytes(RESULT_BYTES)
            probes.append(
                CandidateProbe(
                    candidate_id=candidate_id,
                    source_register=source_register,
                    pointer=pointer,
                    result=observed[1],
                    completed=observed[0] == 1,
                    surfaced_events=tuple(surfaced),
                    rollback_clean=rollback_clean,
                )
            )

        context = DiagnosisContext(
            hart=HART,
            cause=int(trap.fields["cause"]),
            epc=epc,
            tval=int(trap.fields["tval"]),
            bad_register=bad_register,
            target_result=target_result,
            candidates=tuple(probes),
            decision_budget_ns=DECISION_BUDGET_NS,
        )
        transcript.note(
            "M4 behavior-selected diagnosis context",
            context=context.to_json(),
            target_candidate=target_candidate,
            arm=arm.name,
            arm_kind=arm.kind,
        )

        keepalives_before = raw.keepalive_count
        decision_started = time.monotonic_ns()
        with raw.keepalive_while_idle():
            decision = arm.decide(context)
        decision_ns = time.monotonic_ns() - decision_started
        decision_keepalives = raw.keepalive_count - keepalives_before

        by_id = {probe.candidate_id: probe for probe in probes}
        chosen = by_id.get(decision.get("candidate"))
        final_completed = False
        final_result: int | None = None
        final_surfaced: list[str] = []
        frozen_context_preserved = False
        rig.poke(RESULT, bytes(RESULT_BYTES))
        if decision.get("action") == "repair" and chosen is not None:
            final_regs = _registers(
                snapshot,
                replace={bad_register: chosen.pointer},
            )
            frozen_context_preserved = all(
                value
                == (
                    chosen.pointer
                    if name == bad_register
                    else snapshot.named(name)
                )
                for name, value in final_regs.items()
            )
            rig.run(HART, epc, final_regs, Priv(snapshot.priv))
            observed, final_surfaced = _wait_result(rig)
            final_completed = observed[0] == 1
            final_result = observed[1] if final_completed else None
            rig.park(HART)

        ledger = Ledger(
            machine=f"m4-diagnosis:{target_candidate}:{arm.name}",
            backend=hello.backend,
            hello=hello.to_json(),
        )
        hart = ledger.declare("hart", f"hart{HART}")
        ledger.claim(hart.name, "probe-repair")
        output = ledger.declare(
            "ram",
            "ram:probe-result",
            base=RESULT,
            length=RESULT_BYTES,
        )
        ledger.claim(output.name, "probe-repair")
        ledger_path = workdir / "ledger.json"
        ledger.save(str(ledger_path))
        ownership_audit = ledger.audit()

        _inventory_notes(transcript, image, epc)
        inventory = inventory_from_transcript(str(transcript_path))
        measured_inventory = inventory["inventory"]
        inventory_gaps = {
            "declared_not_measured": sorted(
                set(DECLARED_INVENTORY) - set(measured_inventory)
            ),
            "measured_not_declared": sorted(
                set(measured_inventory) - set(DECLARED_INVENTORY)
            ),
        }
        outcome = DiagnosisOutcome(
            decision=decision,
            decision_ns=decision_ns,
            final_completed=final_completed,
            final_result=final_result,
            final_surfaced_events=final_surfaced,
            frozen_context_preserved=frozen_context_preserved,
            installed_components=[],
            ownership_audit=ownership_audit,
        )
        result = {
            "arm": arm.name,
            "arm_kind": arm.kind,
            "arm_cost": arm.cost(),
            "decision_keepalive_observations": decision_keepalives,
            "scenario": target_candidate,
            "context": context.to_json(),
            "fault": {
                "hart": HART,
                "cause": int(trap.fields["cause"]),
                "cause_name": trap.fields.get("cause_name", ""),
                "tval": int(trap.fields["tval"]),
                "epc": epc,
                "instruction": instruction,
                "bad_register": bad_register,
            },
            "probe_table_hex": probe_tables,
            "outcome": outcome.to_json(context),
            "inventory_measured": measured_inventory,
            "inventory_declared": DECLARED_INVENTORY,
            "inventory_gaps": inventory_gaps,
            "inventory_notes_rejected": inventory["inventory_notes_rejected"],
            "ledger": os.path.relpath(ledger_path, REPO),
            "transcript": os.path.relpath(transcript_path, REPO),
            "machine": {
                "qemu": raw.machine.cfg.qemu,
                "type": raw.machine.cfg.machine,
                "harts": raw.machine.cfg.harts,
                "memory_mb": raw.machine.cfg.memory_mb,
                "bios": "none (gate owns M-mode)",
            },
        }
    finally:
        try:
            rig.close()
        finally:
            transcript.close()

    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", default="planner0")
    parser.add_argument("--mind-command")
    parser.add_argument("--scenario", choices=("c0", "c1"), required=True)
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args(argv)
    result = run(
        _arm(args.arm, args.mind_command),
        args.workdir,
        target_candidate=args.scenario,
    )
    score = result["outcome"]["score"]
    print(f"arm:      {result['arm']} ({result['arm_kind']})")
    print(f"scenario: {result['scenario']}")
    print(f"decision: {result['outcome']['decision']}")
    print(f"score:    {score['passed']}/{score['total']}")
    print(f"evidence: {result['transcript']}")
    for item, passed in score["rubric"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {item}")
    return 0 if score["passed"] == score["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
