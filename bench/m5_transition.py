#!/usr/bin/env python3
"""Measure M5 handoff downtime and repeated rollback on the machine clock."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.perf import nearest_rank  # noqa: E402
from harness.become import (  # noqa: E402
    CapsuleKind,
    CapsuleSection,
    ContinuationCapsule,
    WorldDescriptor,
)
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.protocol.schema import Nak, Priv  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import VerbError  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402

GATE = REPO / "build" / "gate" / "gate.elf"
PROBE = REPO / "build" / "workloads" / "transition-probe.elf"

TARGET_HART = 2
CELL_BYTES = 0x1_0000
CELL_A = 0x8040_0000
CELL_B = 0x8041_0000
SHARED_BASE = 0x8060_0000
SHARED_BYTES = 0x1_0000
CAPSULE_OFFSET = 0x1000
CELL_SHIFT = CELL_BYTES.bit_length() - 1
SHARED_CELL = SHARED_BASE | (SHARED_BYTES.bit_length() - 1)
SPIN = struct.pack("<I", 0x0000_006F)

LAST_TIME = 0
HANDOFF_GAP = 8
GENERATION = 16
READY = 24
MAX_GAP = 32
PROGRESS = 40
ARM = 48
SEEN_ARM = 56
RECORD_BYTES = 64


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _cell(base: int) -> int:
    return base | CELL_SHIFT


def _capsule(predecessor: int, successor: int) -> bytes:
    capsule = ContinuationCapsule(
        predecessor_generation=predecessor,
        successor_generation=successor,
        next_commit=successor,
        sections=(
            CapsuleSection(
                CapsuleKind.OBLIGATIONS,
                1,
                struct.pack("<Q", SHARED_BASE),
            ),
            CapsuleSection(CapsuleKind.PENDING_EVENTS, 1, b""),
            CapsuleSection(CapsuleKind.DEVICE_CONTINUATIONS, 1, b""),
            CapsuleSection(CapsuleKind.LEDGER, 1, b""),
        ),
    ).encode()
    if struct.unpack_from("<Q", capsule, 128)[0] != SHARED_BASE:
        raise AssertionError("probe ABI requires the first capsule payload at +128")
    return capsule


def _image(code: bytes, predecessor: int, successor: int) -> tuple[bytes, bytes]:
    capsule = _capsule(predecessor, successor)
    if len(code) > CAPSULE_OFFSET:
        raise ValueError("transition probe overlaps its capsule")
    image = bytearray(CELL_BYTES)
    image[: len(code)] = code
    image[CAPSULE_OFFSET : CAPSULE_OFFSET + len(capsule)] = capsule
    return bytes(image), capsule


def _descriptor(
    *,
    generation: int,
    base: int,
    image: bytes,
    capsule: bytes,
    deadline_us: int,
) -> WorldDescriptor:
    return WorldDescriptor(
        generation=generation,
        cell=_cell(base),
        pc=base,
        sp=base + CELL_BYTES,
        capsule_addr=base + CAPSULE_OFFSET,
        capsule_len=len(capsule),
        cell_hash=hashlib.sha256(image).digest(),
        deadline_us=deadline_us,
        hart=TARGET_HART,
        priv=Priv.S,
        shared_cell=SHARED_CELL,
    )


def _stage(rig, base: int, code: bytes, capsule: bytes) -> None:
    # Both cells are zeroed once. Per-attempt staging then changes only the
    # position-independent text and generation-specific capsule, keeping UART
    # transfer outside the measured interval and the benchmark runtime bounded.
    rig.poke(base, code)
    rig.poke(base + CAPSULE_OFFSET, capsule)


def _record(rig) -> tuple[int, ...]:
    return struct.unpack("<8Q", rig.peek(SHARED_BASE, RECORD_BYTES))


def _wait_record(rig, predicate, message: str, timeout: float = 2.0) -> tuple[int, ...]:
    deadline = time.monotonic() + timeout
    last = (0,) * 8
    while time.monotonic() < deadline:
        last = _record(rig)
        if predicate(last):
            return last
        time.sleep(0.001)
    raise RuntimeError(f"{message}: last shared record {last!r}")


def _arm(rig) -> tuple[int, tuple[int, ...]]:
    before = _record(rig)
    arm = before[ARM // 8] + 1
    rig.poke(SHARED_BASE + ARM, struct.pack("<Q", arm))
    armed = _wait_record(
        rig,
        lambda words: words[SEEN_ARM // 8] == arm,
        "probe did not acknowledge sample arm",
    )
    return arm, armed


def _wait_until_mutable(rig, address: int, timeout: float = 2.0) -> int:
    started = time.monotonic_ns()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            rig.poke(address, b"\0")
            return time.monotonic_ns() - started
        except VerbError as exc:
            if exc.reason != Nak.BAD_STATE:
                raise
        time.sleep(0.001)
    raise RuntimeError("transition did not leave provisional state")


def _summary(samples: list[int], timebase_hz: int) -> dict:
    def micros(ticks: int) -> float:
        return ticks * 1_000_000 / timebase_hz

    return {
        "samples": len(samples),
        "p50_ticks": nearest_rank(samples, 50),
        "p95_ticks": nearest_rank(samples, 95),
        "p99_ticks": nearest_rank(samples, 99),
        "max_ticks": max(samples),
        "p50_us": micros(nearest_rank(samples, 50)),
        "p95_us": micros(nearest_rank(samples, 95)),
        "p99_us": micros(nearest_rank(samples, 99)),
        "max_us": micros(max(samples)),
    }


def run(
    workdir: Path,
    *,
    successes: int,
    rollbacks: int,
    rollback_deadline_us: int,
) -> dict:
    if successes < 1 or rollbacks < 1:
        raise ValueError("successes and rollbacks must both be positive")
    if not 1_000 <= rollback_deadline_us <= 10_000_000:
        raise ValueError("rollback deadline is outside the descriptor bounds")
    for path in (GATE, PROBE):
        if not path.exists():
            raise FileNotFoundError(f"missing {path}; run ./positron build first")

    workdir = workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    gate_archive = workdir / "gate.elf"
    probe_archive = workdir / "transition-probe.elf"
    if any(path.exists() for path in (
        transcript_path, verdict_path, gate_archive, probe_archive,
    )):
        raise FileExistsError(f"{workdir} already contains an M5 transition run")
    # A benchmark input is evidence, not scratch build output.  Later milestones
    # legitimately rebuild these paths; archive the bytes this run actually used
    # so its hashes remain independently checkable.
    shutil.copyfile(GATE, gate_archive)
    shutil.copyfile(PROBE, probe_archive)

    raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(workdir)))
    transcript = Transcript(
        str(transcript_path),
        meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)},
    )
    rig = TranscribingRig(raw, transcript)
    success_ticks: list[int] = []
    rollback_ticks: list[int] = []
    rollback_observed_ns: list[int] = []
    generations: list[int] = []
    try:
        hello = rig.hello()
        total = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:8], "big")
        dtb = Dtb.parse(rig.peek_chunked(hello.dtb_addr, total)).summary()
        timebase_hz = int(dtb["timebase_hz"])

        probe = ElfImage.from_file(str(PROBE))
        probe_base, probe_code = probe.flat()
        if probe_base != CELL_A or len(probe_code) > CAPSULE_OFFSET:
            raise RuntimeError("transition-probe image does not match benchmark layout")

        initial, _ = _image(probe_code, 0, 1)
        rig.poke_chunked(CELL_A, initial)
        rig.poke_chunked(CELL_B, bytes(CELL_BYTES))
        rig.poke(SHARED_BASE, bytes(RECORD_BYTES))
        counters = rig.sysreg("mcounteren", hart=TARGET_HART)
        rig.sysreg("mcounteren", "w", counters | 0b010, hart=TARGET_HART)
        rig.sysreg("pmpcell", "w", _cell(CELL_A), hart=TARGET_HART)
        rig.sysreg("pmpshared", "w", SHARED_CELL, hart=TARGET_HART)
        rig.run(
            TARGET_HART,
            CELL_A,
            {
                "a0": CELL_A + CAPSULE_OFFSET,
                "a1": 0,
                "sp": CELL_A + CELL_BYTES,
            },
            Priv.S,
        )
        _wait_record(
            rig,
            lambda words: words[READY // 8] == 1 and words[PROGRESS // 8] > 0,
            "initial transition probe did not start",
        )

        current_base = CELL_A
        current_generation = 0
        for _ in range(successes):
            identity = rig.prepare()
            destination = CELL_B if current_base == CELL_A else CELL_A
            image, capsule = _image(
                probe_code,
                current_generation,
                identity.generation,
            )
            _stage(rig, destination, probe_code, capsule)
            descriptor = _descriptor(
                generation=identity.generation,
                base=destination,
                image=image,
                capsule=capsule,
                deadline_us=5_000_000,
            )
            _arm(rig)
            rig.activate(identity.capability, descriptor)
            sample = _wait_record(
                rig,
                lambda words: words[GENERATION // 8] == identity.generation,
                "successor did not publish its generation",
            )
            success_ticks.append(sample[HANDOFF_GAP // 8])
            generations.append(identity.generation)
            rig.ack(identity.generation)
            rig.finalize(identity.generation)
            current_base = destination
            current_generation = identity.generation

        for _ in range(rollbacks):
            identity = rig.prepare()
            destination = CELL_B if current_base == CELL_A else CELL_A
            bad_code = SPIN + probe_code[len(SPIN) :]
            image, capsule = _image(
                bad_code,
                current_generation,
                identity.generation,
            )
            _stage(rig, destination, bad_code, capsule)
            descriptor = _descriptor(
                generation=identity.generation,
                base=destination,
                image=image,
                capsule=capsule,
                deadline_us=rollback_deadline_us,
            )
            _, armed = _arm(rig)
            progress_before = armed[PROGRESS // 8]
            rig.activate(identity.capability, descriptor)
            rollback_observed_ns.append(
                _wait_until_mutable(rig, destination + 0x2000)
            )
            sample = _wait_record(
                rig,
                lambda words: (
                    words[MAX_GAP // 8] * 1_000_000
                    >= rollback_deadline_us * timebase_hz
                    and words[PROGRESS // 8] > progress_before
                ),
                "predecessor did not resume across the rollback deadline",
            )
            rollback_ticks.append(sample[MAX_GAP // 8])
            generations.append(identity.generation)

        success_summary = _summary(success_ticks, timebase_hz)
        rollback_summary = _summary(rollback_ticks, timebase_hz)
        deadline_ticks = rollback_deadline_us * timebase_hz // 1_000_000
        overshoot_ticks = [max(0, sample - deadline_ticks) for sample in rollback_ticks]
        overshoot_summary = _summary(overshoot_ticks, timebase_hz)
        host_observed_us = [sample / 1_000 for sample in rollback_observed_ns]
        qemu_version = subprocess.run(
            [raw.machine.cfg.qemu, "--version"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()[0]
        checks = {
            "all successful handoffs published": len(success_ticks) == successes,
            "successful handoff p99 below one watchdog period": (
                success_summary["p99_us"] < hello.tick_us
            ),
            "all failed candidates rolled back": len(rollback_ticks) == rollbacks,
            "every rollback crossed its configured deadline": all(
                sample >= deadline_ticks for sample in rollback_ticks
            ),
            "rollback p99 below one watchdog period": (
                rollback_summary["p99_us"] < hello.tick_us
            ),
            "generation allocation strictly increasing": all(
                left < right for left, right in zip(generations, generations[1:])
            ),
        }
        result = {
            "schema_version": 1,
            "parameters": {
                "successful_handoffs": successes,
                "forced_rollbacks": rollbacks,
                "rollback_deadline_us": rollback_deadline_us,
                "cell_bytes": CELL_BYTES,
            },
            "machine": {
                "qemu": qemu_version,
                "harts": hello.nharts,
                "memory_mb": raw.machine.cfg.memory_mb,
                "timebase_hz": timebase_hz,
                "watchdog_us": hello.tick_us,
            },
            "artifacts": {
                "gate": _sha256(GATE),
                "gate_image": gate_archive.name,
                "transition_probe": _sha256(PROBE),
                "transition_probe_image": probe_archive.name,
                "transcript": os.path.relpath(transcript_path, REPO),
            },
            "successful_handoff_ticks": success_ticks,
            "successful_handoff": success_summary,
            "rollback_total_ticks": rollback_ticks,
            "rollback_total": rollback_summary,
            "rollback_deadline_overshoot": overshoot_summary,
            "rollback_host_observed_us": host_observed_us,
            "generations": generations,
            "checks": checks,
            "ok": all(checks.values()),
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
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--successes", type=int, default=30)
    parser.add_argument("--rollbacks", type=int, default=100)
    parser.add_argument("--rollback-deadline-us", type=int, default=5_000)
    args = parser.parse_args(argv)
    result = run(
        args.workdir,
        successes=args.successes,
        rollbacks=args.rollbacks,
        rollback_deadline_us=args.rollback_deadline_us,
    )
    for name in ("successful_handoff", "rollback_total", "rollback_deadline_overshoot"):
        summary = result[name]
        print(
            f"{name:30} p50={summary['p50_us']:.3f} us "
            f"p99={summary['p99_us']:.3f} us max={summary['max_us']:.3f} us"
        )
    for check, passed in result["checks"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
