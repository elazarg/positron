"""Drain a live RTC loop, replace its commit hart and measure the gap to the next pulse."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time

from bench.control_loop import (
    A, B, CAPSULE, CARGO, CELL, JOURNAL, MAIL, ROOT, capsule, machine, provenance,
    read, stage, wait_word, words,
)
from harness.become import WorldDescriptor
from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol.schema import Priv
from harness.verbs.api import RouteTarget

PLANNER = ROOT / "build/recipes/pulse-planner.elf"
CONFIG = MAIL + 0x1000
PERIOD_NS = 10_000_000
BURST = 12


def run(directory):
    directory.mkdir(parents=True, exist_ok=False)
    planner = ElfImage.from_file(str(PLANNER))
    _, controller = ElfImage.from_file(str(CARGO)).flat()
    planner_plan = planner.load_plan()
    if not all(CONFIG + 0x1000 <= addr <= addr + len(data) <= MAIL + CELL - 0x1000
               for addr, data in planner_plan):
        raise ValueError("planner exceeds mailbox cell code region")
    with machine(directory / "machine") as (rig, transcript):
        hello = rig.hello()
        size = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:], "big")
        dtb = Dtb.parse(rig.peek_chunked(hello.dtb_addr, size)).summary()
        rtc = next(d for d in dtb["devices"] if "google,goldfish-rtc" in d["compatible"])
        plic = next(d for d in dtb["devices"] if "riscv,plic0" in d["compatible"])
        rtc_base = rtc["reg"][0][0]
        claim = plic["reg"][0][0] + 0x203004
        vector = 256 + rtc["interrupts"][0]
        frequency = dtb["timebase_hz"]
        stage(rig, A, controller, capsule(0, 1, 1))
        # Two distinct, never-executed cells. In particular the second image
        # cannot inherit a dirty stack from the failed candidate.
        destinations = (B, B + CELL)
        for destination in destinations:
            stage(rig, destination, controller, b"")

        for addr, data in planner_plan:
            rig.poke_chunked(addr, data)
        rig.poke(MAIL, bytes(48))
        rig.poke(JOURNAL, bytes(32))
        rig.sysreg("mcounteren", "w", 2, hart=2)
        rig.sysreg("pmpcell", "w", A | 16, hart=2)
        rig.sysreg("pmpshared", "w", MAIL | 16, hart=2)
        rig.sysreg("pmpio", "w", JOURNAL | 16, hart=2)
        rig.run(2, A, {"a0": A + CAPSULE, "a1": 0, "sp": A + CELL}, Priv.S)
        wait_word(rig, MAIL + 40, 1)

        def burst(epoch, initial):
            rig.poke(CONFIG, words(rtc_base, claim, MAIL, PERIOD_NS,
                                   PERIOD_NS * frequency // 1_000_000_000,
                                   epoch, initial, initial, BURST, 0, 0))
            rig.sysreg("mcounteren", "w", 2, hart=1)
            rig.sysreg("pmpcell", "w", MAIL | 16, hart=1)
            rig.sysreg("pmpio", "w", rtc_base | 12, hart=1)
            rig.sysreg("pmpshared", "w", (claim & ~4095) | 12, hart=1)
            rig.route(vector, RouteTarget.direct(planner.symbols["_pulse_irq"], Priv.S))
            rig.run(1, planner.entry, {"a0": CONFIG, "sp": MAIL + CELL}, Priv.S)
            begin = transcript.seq
            time.sleep(0.18)
            end = transcript.seq
            if read(rig, JOURNAL + 16, 1)[0] != initial + BURST:
                raise RuntimeError("burst did not complete within the quiet window")
            rig.park(1)
            rig.route(vector, RouteTarget.port())
            sequence, remaining, first, last = read(rig, CONFIG + 56, 4)
            state = read(rig, JOURNAL, 4)
            if sequence != initial + BURST or remaining != 0 or state != (epoch, sequence, sequence, 1):
                raise RuntimeError(f"failed to drain burst at {sequence}: journal {state}")
            return {"epoch": epoch, "last_commit": sequence, "first_tick": first,
                    "last_tick": last, "quiet_window_seq": [begin, end]}

        def activate(destination, next_sequence, withhold):
            identity = rig.prepare()
            data = capsule(0, identity.generation, next_sequence, withhold)
            image = bytearray(CELL)
            image[:len(controller)] = controller
            image[CAPSULE:CAPSULE + len(data)] = data
            rig.poke(destination + CAPSULE, data)
            descriptor = WorldDescriptor(
                generation=identity.generation, cell=destination | 16,
                pc=destination, sp=destination + CELL, capsule_addr=destination + CAPSULE,
                capsule_len=len(data), cell_hash=hashlib.sha256(image).digest(),
                deadline_us=200_000 if withhold else 3_000_000, hart=2, priv=Priv.S,
                io_cell=JOURNAL | 16, shared_cell=MAIL | 16,
            )
            rig.activate(identity.capability, descriptor)
            wait_word(rig, MAIL + 40, identity.generation + 1)
            return identity.generation

        initial = burst(0, 0)
        failed = activate(destinations[0], BURST + 1, withhold=True)
        deadline = time.monotonic() + 3
        while rig.sysreg("pmpio", hart=2) != (JOURNAL | 16):
            if time.monotonic() >= deadline:
                raise RuntimeError("controller did not recover its actuator after timeout")
            time.sleep(0.01)
        resumed = burst(0, BURST)
        successor = activate(destinations[1], 2 * BURST + 1, withhold=False)
        rig.finalize(successor)
        replaced = burst(successor, 2 * BURST)
        entries = read(rig, JOURNAL + 32, 9 * BURST)
        journal = list(zip(entries[::3], entries[1::3], entries[2::3]))
        bursts = [initial, resumed, replaced]
        checks = {
            "all releases committed in order": journal == [
                (i, 0 if i <= 2 * BURST else successor, i & 1) for i in range(1, 3 * BURST + 1)],
            "no operator verbs in burst windows": all(
                b["quiet_window_seq"][0] == b["quiet_window_seq"][1] for b in bursts),
            "failed generation discarded": 0 < failed < successor,
        }
        result = {
            "artifacts": provenance(Path(__file__).resolve(), PLANNER),
            "timebase_hz": frequency, "period_ns": PERIOD_NS, "bursts": bursts,
            "rollback_gap_ms": (resumed["first_tick"] - initial["last_tick"]) * 1000 / frequency,
            "handoff_gap_ms": (replaced["first_tick"] - resumed["last_tick"]) * 1000 / frequency,
            "journal": journal, "checks": checks, "ok": all(checks.values()),
        }
    (directory / "verdict.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.workdir)
    print(f"Last-to-first pulse: rollback {result['rollback_gap_ms']:.3f} ms, "
          f"handoff {result['handoff_gap_ms']:.3f} ms")
    for name, passed in result["checks"].items():
        print("PASS" if passed else "FAIL", name)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
