"""Measure an RTC-driven control loop and transfer its simulated actuator ownership."""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from harness.become import (
    CapsuleKind,
    CapsuleSection,
    ContinuationCapsule,
    WorldDescriptor,
)
from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol.schema import Priv
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.transcript.replay import validate
from harness.transcript.writer import Transcript
from harness.verbs.api import RouteTarget
from harness.verbs.transcribe import TranscribingRig

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "build/gate/gate.elf"
CARGO = ROOT / "build/workloads/control-loop.elf"
CELL = 0x10000
A, B, PLANNER = 0x80400000, 0x80410000, 0x80420000
MAIL, JOURNAL, CLOCK = 0x80600000, 0x80610000, 0x80620000
CAPSULE = 0x1000
SAMPLES = 64
PERIOD_NS = 5_000_000
NEVER = 2**64 - 1


def words(*values):
    return struct.pack(f"<{len(values)}Q", *values)


def read(rig, addr, count):
    return struct.unpack(f"<{count}Q", rig.peek_chunked(addr, count * 8))


def wait_word(rig, addr, value):
    start = previous = time.monotonic()
    attempts, longest, actual = 0, 0.0, None
    while (now := time.monotonic()) - start < 3:
        actual = read(rig, addr, 1)[0]
        observed = time.monotonic()
        attempts += 1
        longest = max(longest, observed - previous)
        if actual == value:
            return
        previous = observed
        time.sleep(0.005)
    longest = max(longest, now - previous)
    raise RuntimeError(
        f"timed out waiting for {addr:#x} to hold {value}, last value {actual}, "
        f"{attempts} reads in {now-start:.3f}s, longest observation gap {longest:.3f}s"
    )


@contextmanager
def machine(directory, extra_args=(), *, keepalive_s=0):
    directory.mkdir()
    raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(directory), keepalive_s=keepalive_s,
                                    machine=MachineConfig(extra_args=extra_args)))
    transcript = Transcript(str(directory / "transcript.jsonl"), meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)})
    rig = TranscribingRig(raw, transcript)
    try:
        yield rig, transcript
    finally:
        try:
            rig.close()
        finally:
            transcript.close()
    problems = validate(str(directory / "transcript.jsonl"))
    if problems:
        raise ValueError(f"invalid transcript in {directory}: {problems}")


def provenance(*drivers):
    files = [GATE, CARGO, ROOT / "bench/control_loop.py", *drivers]
    return {
        "sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        "qemu": subprocess.check_output(["qemu-system-riscv64", "--version"], text=True).splitlines()[0],
    }


def timing(directory, cargo, watchdog_us, delay_sample=NEVER):
    with machine(directory) as (rig, transcript):
        hello = rig.hello()
        length = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:], "big")
        devices = Dtb.parse(rig.peek_chunked(hello.dtb_addr, length)).summary()["devices"]
        rtc = next(d for d in devices if "google,goldfish-rtc" in d["compatible"])
        plic = next(d for d in devices if "riscv,plic0" in d["compatible"])
        claim = plic["reg"][0][0] + 0x203004  # hart 1, supervisor context
        for addr, data in cargo.load_plan():
            rig.poke_chunked(addr, data)
        rig.poke(CLOCK, words(claim, rtc["reg"][0][0], PERIOD_NS, 0, 0, JOURNAL, delay_sample))
        rig.poke(JOURNAL, words(0, 0, 0, 0))
        if rig.tick(watchdog_us) != watchdog_us:
            raise RuntimeError("gate installed a different watchdog period")
        rig.route(256 + rtc["interrupts"][0], RouteTarget.direct(cargo.symbols["_rtc_reflex"], Priv.S))
        rig.run(1, cargo.symbols["_rtc_idle"], {"a0": CLOCK, "sp": A + CELL}, Priv.S)
        start = transcript.seq
        time.sleep(0.8)
        end = transcript.seq
        rig.park(1)
        count = read(rig, CLOCK + 32, 1)[0]
        if count != SAMPLES:
            raise RuntimeError(f"RTC produced {count}/{SAMPLES} samples")
        samples = list(struct.iter_unpack("<4Q", rig.peek_chunked(CLOCK + 56, count * 32)))
        accepted = read(rig, JOURNAL + 8, 1)[0]
        if accepted > count:
            raise RuntimeError("journal length exceeds number of IRQs")
        entries = list(struct.iter_unpack("<3Q", rig.peek_chunked(JOURNAL + 32, accepted * 24)))
        skipped = (samples[-1][0] - samples[0][0]) // PERIOD_NS + 1 - count
        missed = sum(done >= due + PERIOD_NS for due, _, done, _ in samples)
        accepted_values = [(i & 1) ^ 1 for i in range(count) if i != delay_sample]
        expected_misses = int(delay_sample != NEVER)
        return {
            "injected_delay_at_sample": delay_sample if expected_misses else None,
            "watchdog_us": watchdog_us, "period_ns": PERIOD_NS, "samples": samples,
            "accepted_entries": entries, "missed_deadlines": missed, "skipped_releases": skipped,
            "max_irq_lateness_ns": max(arrived - due for due, arrived, _, _ in samples),
            "max_completion_lateness_ns": max(done - due for due, _, done, _ in samples),
            "quiet_window_seq": [start, end],
            "operator_commands_in_window": end - start,
            "ok": (
                start == end and all(due <= arrival <= done for due, arrival, done, _ in samples)
                and all(b[0] - a[0] == PERIOD_NS * (1 + (a[2] - a[0]) // PERIOD_NS)
                        for a, b in zip(samples, samples[1:]))
                and missed == expected_misses and skipped >= expected_misses
                and all(row[3] == (4 if i == delay_sample else 1) for i, row in enumerate(samples))
                and entries == [(i + 1, 0, value) for i, value in enumerate(accepted_values)]
            ),
        }


def capsule(previous, generation, next_commit, withhold=False):
    return ContinuationCapsule(previous, generation, next_commit, (
        CapsuleSection(CapsuleKind.OBLIGATIONS, 1, words(MAIL, JOURNAL, withhold)),
        CapsuleSection(CapsuleKind.PENDING_EVENTS, 1, b""),
        CapsuleSection(CapsuleKind.DEVICE_CONTINUATIONS, 1, b""),
        CapsuleSection(CapsuleKind.LEDGER, 1, b""),
    )).encode()


def stage(rig, base, code, continuation):
    if len(code) > CAPSULE or CAPSULE + len(continuation) >= CELL:
        raise ValueError("cargo or capsule exceeds its cell layout")
    image = bytearray(CELL)
    image[:len(code)] = code
    image[CAPSULE:CAPSULE + len(continuation)] = continuation
    rig.poke_chunked(base, bytes(image))
    return hashlib.sha256(image).digest()


def transfer(rig, code, base, previous, next_commit, withhold=False, *, entry_offset=0, ready_offset=40):
    identity = rig.prepare()
    data = capsule(previous, identity.generation, next_commit, withhold)
    digest = stage(rig, base, code, data)
    descriptor = WorldDescriptor(
        generation=identity.generation, cell=base | 16, pc=base + entry_offset, sp=base + CELL,
        capsule_addr=base + CAPSULE, capsule_len=len(data), cell_hash=digest,
        deadline_us=200_000 if withhold else 3_000_000, hart=2, priv=Priv.S,
        io_cell=JOURNAL | 16, shared_cell=MAIL | 16,
    )
    rig.activate(identity.capability, descriptor)
    wait_word(rig, MAIL + ready_offset, identity.generation + 1)
    return identity.generation


def ownership(directory, cargo):
    with machine(directory) as (rig, _):
        rig.hello()
        base, code = cargo.flat()
        if base != A or cargo.entry != A:
            raise ValueError("unexpected control-loop link layout")
        stage(rig, A, code, capsule(0, 1, 1))
        rig.poke_chunked(PLANNER, code)
        rig.poke(MAIL, words(0, 0, 0, 0, 0, 0))
        rig.poke(JOURNAL, words(0, 0, 0, 0))
        rig.sysreg("mcounteren", "w", 2, hart=2)
        rig.sysreg("pmpcell", "w", A | 16, hart=2)
        rig.sysreg("pmpshared", "w", MAIL | 16, hart=2)
        rig.sysreg("pmpio", "w", JOURNAL | 16, hart=2)
        rig.run(2, A, {"a0": A + CAPSULE, "a1": 0, "sp": A + CELL}, Priv.S)
        wait_word(rig, MAIL + 40, 1)
        observations = []

        def propose(epoch, sequence, expiry, value, expected):
            ticket = len(observations) + 1
            rig.sysreg("pmpcell", "w", PLANNER | 16, hart=3)
            rig.sysreg("pmpshared", "w", MAIL | 16, hart=3)
            if rig.sysreg("pmpio", hart=3) != 0:
                raise RuntimeError("planner unexpectedly holds I/O authority")
            registers = {f"a{i}": v for i, v in enumerate((MAIL, ticket, epoch, sequence, expiry, value))}
            registers["sp"] = PLANNER + CELL
            rig.run(3, PLANNER + cargo.symbols["_planner_start"] - A, registers, Priv.S)
            wait_word(rig, JOURNAL + 16, ticket)
            rig.park(3)
            state = read(rig, JOURNAL, 4)
            observations.append({"proposal": [epoch, sequence, expiry, value],
                                 "journal": state, "expected_outcome": expected})

        propose(0, 1, NEVER, 11, 1)
        propose(0, 1, NEVER, 91, 3)
        propose(0, 2, 0, 92, 4)
        before = read(rig, JOURNAL, 7)
        failed = transfer(rig, code, B, 0, 2, withhold=True)
        provisional_io = rig.sysreg("pmpio", hart=2)
        during = read(rig, JOURNAL, 7)
        # Wait for the watchdog to restore this hart's device authority.
        deadline = time.monotonic() + 3
        while rig.sysreg("pmpio", hart=2) == 0:
            if time.monotonic() >= deadline:
                raise RuntimeError("predecessor did not recover its actuator")
            time.sleep(0.01)
        propose(0, 2, NEVER, 22, 1)
        owner = transfer(rig, code, B, 0, 3)
        rig.finalize(owner)
        propose(0, 3, NEVER, 93, 2)
        propose(owner, 2, NEVER, 94, 3)
        propose(owner, 3, NEVER, 33, 1)
        journal = read(rig, JOURNAL + 32, 9)
        checks = {
            "provisional authority withheld": provisional_io == 0 and before == during,
            "rollback resumed predecessor": observations[3]["journal"][:2] == (0, 2),
            "retired epoch and invalid sequences refused": all(
                obs["journal"][3] == obs["expected_outcome"] for obs in observations),
            "exact committed effects": journal == (1, 0, 11, 2, 0, 22, 3, owner, 33),
            "failed generation retired": 0 < failed < owner,
        }
        return {"failed_generation": failed, "owner_generation": owner,
                "proposals": observations, "journal": journal, "checks": checks, "ok": all(checks.values())}


def run(directory):
    directory.mkdir(parents=True, exist_ok=False)
    cargo = ElfImage.from_file(str(CARGO))
    timing_runs = [timing(directory / f"rtc-{period}", cargo, period) for period in (100_000, 20_000)]
    timing_runs.append(timing(directory / "rtc-overrun", cargo, 20_000, delay_sample=32))
    authority = ownership(directory / "authority", cargo)
    result = {"artifacts": provenance(),
              "timing": timing_runs, "ownership": authority,
              "ok": all(r["ok"] for r in timing_runs) and authority["ok"]}
    (directory / "verdict.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.workdir)
    for row in result["timing"]:
        print(f"watchdog {row['watchdog_us']} us: worst completion {row['max_completion_lateness_ns']} ns, "
              f"{row['missed_deadlines']} late, {row['skipped_releases']} skipped")
    for name, passed in result["ownership"]["checks"].items():
        print("PASS" if passed else "FAIL", name)
    print(args.workdir / "verdict.json")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
