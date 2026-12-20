"""Measure trap delivery while the QEMU operator waits between commands.

    python3 -m bench.operator.idle_traps record run/idle-traps
    python3 -m bench.operator.idle_traps check run/idle-traps

Use a fresh destination. The only retained files are the compressed command
and event transcript and its seal. Every phase includes two gate counter
reads, a consumer observation and a read of the frozen hart.
"""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from bench.operator.local_agent import REPO, RESULT_ADDR, _table_sums
from harness.cli import Repl, Session
from harness.elf import ElfImage
from harness.protocol.schema import Priv
from harness.rig import gateport
from harness.transcript.record import Record, read_jsonl
from harness.transcript.replay import validate

GATE = REPO / "build/gate/gate.elf"
PROBE = REPO / "build/workloads/probe-repair.elf"
ROUNDS = 30
IDLE_MS = 170
ARMS = ("previous", "current")
HEADER = "idle trap comparison"
PHASE = "idle trap phase"
DELIVERY = "idle trap delivery"
SEAL = "transcript.jsonl.seal"


def _order():
    for group in range(ROUNDS):
        for arm in ARMS if group % 2 == 0 else reversed(ARMS):
            yield group, arm


def _pause_observer(arm, delays):
    """Bind the policy and measurement list to this phase of the paired trial."""
    read_pause = gateport._idle_read_pause

    def observe(raw, pause):
        chosen = pause if arm == "previous" else read_pause(raw, pause)
        delays.append(chosen * 1000)
        return chosen

    return observe


def _run(work: Path) -> None:
    image = ElfImage.from_file(str(PROBE))
    _, sums = _table_sums(image)
    qemu = subprocess.check_output(["qemu-system-riscv64", "--version"], text=True)
    with Session("gate", workdir=str(work), kernel=str(GATE)) as session:
        rig = session.rig
        rig.hello()
        Repl(session).do_load("probe-repair")
        session.transcript.note(
            HEADER, qemu=qemu.splitlines()[0], cpus=len(os.sched_getaffinity(0)),
            gate_sha256=hashlib.sha256(GATE.read_bytes()).hexdigest(),
            probe_sha256=hashlib.sha256(PROBE.read_bytes()).hexdigest(),
            rounds=ROUNDS, idle_ms=IDLE_MS, entry=image.entry, target=sums[1])
        for group, arm in _order():
            # Capture the actual delay chosen by the daemon's helper. Restore
            # the former cadence only for the control in this process.
            delays = []
            with patch.object(gateport, "_idle_read_pause", _pause_observer(arm, delays)):
                session.transcript.note(PHASE, group=group, arm=arm)
                rig.sysreg("portdrops")
                rig.run(1, image.entry, {"a0": RESULT_ADDR, "a1": sums[1]}, Priv.S)
                with session.raw.keepalive_while_idle():
                    start = time.monotonic_ns()
                    time.sleep(IDLE_MS / 1000)
                    elapsed = time.monotonic_ns() - start
                events = rig.poll_events(0.025)
                epcs = [ev.fields["epc"] for ev in events if ev.name == "trap"]
                session.transcript.note(DELIVERY, pause_ms=delays, waited_ns=elapsed, epcs=epcs)
                rig.sysreg("portdrops")
                rig.regs(1)


def recount(rows: list[Record]) -> dict:
    """Check both the wire event and what reached the waiting consumer."""
    def notes(text):
        return [i for i, r in enumerate(rows) if r.dir == "note" and r.args.get("text") == text]

    marks, phases = notes(HEADER), notes(PHASE)
    order = list(_order())
    if len(marks) != 1 or len(phases) != len(order) or marks[0] >= phases[0]:
        raise ValueError("missing or extra comparison phases")
    meta = rows[marks[0]].args
    if (meta["rounds"], meta["idle_ms"]) != (ROUNDS, IDLE_MS):
        raise ValueError("comparison settings changed")
    if not any(r.dir == "cmd" and r.name == "hello" and r.ok
               and r.result["backend"] == "gateport-uart" and r.result["tick_us"] == 100_000
               for r in rows[:marks[0]]):
        raise ValueError("missing gate identity or unexpected heartbeat period")
    totals = {
        arm: {
            "runs": 0, "dropped_frames": 0, "phases_with_drops": 0,
            "wire_traps": 0, "delivered": 0, "missing": 0,
        }
        for arm in ARMS
    }
    previous = None
    for (group, arm), start, end in zip(order, phases, phases[1:] + [len(rows)], strict=True):
        phase = rows[start:end]
        expected = 250 if arm == "previous" else 10
        if rows[start].args != {"text": PHASE, "group": group, "arm": arm}:
            raise ValueError("unexpected phase order")
        commands = [r for r in phase if r.dir == "cmd"]
        if ([r.name for r in commands] != ["sysreg", "run", "sysreg", "regs"]
                or any(not r.ok for r in commands)):
            raise ValueError("incomplete command sequence")
        before, launch, after, frozen = commands
        for read in (before, after):
            if (read.args["csr"] != "portdrops" or read.args["rw"] != "r"
                    or type(read.result) is not int or read.result < 0):
                raise ValueError("missing portdrops counter")
        drops = after.result - before.result
        if drops < 0 or (previous is not None and previous != before.result):
            raise ValueError("counter gap between phases")
        previous = after.result
        snapshot = frozen.result
        pc = snapshot["pc"]
        expected_launch = {
            "hart": 1, "pc": meta["entry"], "priv": 1,
            "regs": {"a0": RESULT_ADDR, "a1": meta["target"]},
        }
        if (launch.args != expected_launch
                or frozen.args != {"hart": 1} or snapshot["priv"] != 1
                or snapshot["csrs"]["mcause"] != 5 or snapshot["csrs"]["mtval"] != 0
                or snapshot["csrs"]["mepc"] != pc or pc != meta["entry"] + 22):
            raise ValueError("the expected load fault did not freeze hart 1")
        traps = [r for r in phase if r.dir == "evt" and r.name == "trap"]
        if len(traps) > 1 or any(
            r.seq <= launch.seq or r.args["hart"] != 1 or r.args["cause"] != 5
            or r.args["epc"] != pc or r.args["snapshot"] != snapshot for r in traps
        ):
            raise ValueError("unexpected or incomplete trap event")
        receipt, = [r for r in phase if r.dir == "note" and r.args.get("text") == DELIVERY]
        delivered = receipt.args["epcs"]
        if (not launch.seq < receipt.seq < after.seq or receipt.args["pause_ms"] != [expected]
                or receipt.args["waited_ns"] < IDLE_MS * 1_000_000
                or delivered not in ([], [pc])
                or delivered and not any(r.seq < receipt.seq for r in traps)):
            raise ValueError("invalid consumer observation")
        arm_totals = totals[arm]
        arm_totals["runs"] += 1
        arm_totals["dropped_frames"] += drops
        arm_totals["phases_with_drops"] += int(drops > 0)
        arm_totals["wire_traps"] += len(traps)
        arm_totals["delivered"] += len(delivered)
        arm_totals["missing"] += int(not delivered)
    return totals


def check(folder: Path) -> dict:
    with tempfile.TemporaryDirectory() as name:
        log = Path(name) / "transcript.jsonl"
        log.write_bytes(gzip.decompress((folder / "transcript.jsonl.gz").read_bytes()))
        shutil.copyfile(folder / SEAL, log.parent / SEAL)
        problems = validate(str(log))
        if problems:
            raise ValueError(problems)
        return recount(list(read_jsonl(str(log))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["record", "check"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.mode == "record":
        args.folder.mkdir(parents=True, exist_ok=False)
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            _run(work)
            body = (work / "transcript.jsonl").read_bytes()
            (args.folder / "transcript.jsonl.gz").write_bytes(gzip.compress(body, mtime=0))
            shutil.copyfile(work / SEAL, args.folder / SEAL)
    print(json.dumps(check(args.folder), indent=2))


if __name__ == "__main__":
    main()
