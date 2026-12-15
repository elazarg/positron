"""Run native leaves emitted by a POSITRON RV64 hart on an emulated RV32 CPU."""
import argparse
from hashlib import sha256
import json
from math import sqrt
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time

from bench.optimize import RULES, page, require
from bench.synthesize import INTERFACE, traffic
from harness.worlds.decisions import Interface
from harness.worlds.dos.machine import BLOCK, INSTALL, machine
from harness.worlds.dos.synthesis import RecordRule, index, search


def rv32(functions, cases):
    """Tiny virt test runner. Only execute output from the live local compiler."""
    slot, decision = functions
    require(len(slot)+len(decision) <= 1024 and 1 <= len(cases) <= 1024, "Invalid test image")
    code = [
        0x80001437,  # lui s0,0x80001 (input table)
        0x80000937,  # lui s2,0x80000 (code base)
        0x100009b7,  # lui s3,0x10000 (UART)
        len(cases) << 20 | 0x493,  # li s1,count
        0x42503,  # loop: lw a0,0(s0)
        0x100900e7,  # jalr ra,256(s2)
        0xa98023,  # sb a0,0(s3)
        0x855513,  # srli a0,a0,8
        0xa98023,  # sb a0,0(s3)
        0x445583,  # lhu a1,4(s0)
        0x840513,  # addi a0,s0,8
        (256+len(slot)) << 20 | 0x900e7,  # jalr ra,decision(s2)
        0xa98023,  # sb a0,0(s3)
        0x20840413,  # addi s0,s0,520
        0xfff48493,  # addi s1,s1,-1
        0xfc049ae3,  # bnez s1,loop (-44)
        0x1002b7, 0x5337, 0x55530313, 0x62a023, 0x6f,  # write 0x5555 to virt finisher
    ]
    image = struct.pack(f"<{len(code)}I", *code).ljust(256, b"\0") + slot + decision
    data = b"".join(struct.pack("<IHxx512s", block, arg, sector) for block, arg, sector in cases)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"image.bin"
        path.write_bytes(image.ljust(4096, b"\0") + data)
        output = subprocess.check_output([
            "qemu-system-riscv32", "-machine", "virt", "-bios", "none", "-m", "16M",
            "-display", "none", "-monitor", "none", "-serial", "stdio", "-no-reboot",
            "-device", f"loader,file={path},addr=0x80000000,force-raw=on,cpu-num=0"], timeout=10)
    require(len(output) == 3*len(cases), "Missing RV32 answers")
    return list(struct.iter_unpack("<HB", output))


def teleport(corrections):
    """Simulate H, CNOT and projection on three qubits. Check each branch separately."""
    states = [(1, 0), (0, 1)] + [(1/sqrt(2), phase/sqrt(2)) for phase in (1, -1, 1j, -1j)]
    fidelities = []
    for a, b in states:
        # Qubit order is input, Alice's half, Bob's half. Start with a Bell pair.
        psi = [a/sqrt(2), 0, 0, a/sqrt(2), b/sqrt(2), 0, 0, b/sqrt(2)]
        for i in (4, 5):
            psi[i], psi[i+2] = psi[i+2], psi[i]
        for i in range(4):
            x, y = psi[i], psi[i+4]
            psi[i], psi[i+4] = (x+y)/sqrt(2), (x-y)/sqrt(2)
        for outcome, correction in enumerate(corrections):
            x, y = psi[2*outcome:2*outcome+2]
            probability = abs(x)**2 + abs(y)**2
            require(abs(probability-.25) < 1e-12, "Unexpected branch probability")
            if correction & 1:
                x, y = y, x
            if correction & 2:
                y = -y
            fidelities.append(abs(a.conjugate()*x+b.conjugate()*y)**2/probability)
    return fidelities


def run(folder):
    folder.mkdir(parents=True)
    stream = list(traffic(137))[:32]
    mask = search([(1, 0, block) for block, _ in stream])
    fixture = [(block, arg, page(block)[:512]) for block, arg in stream]
    feedback = Interface.parse("feedforward:measurement unused:local x z xz")
    mapping = [["measurement", "==", i-32768, feedback.actions[i]] for i in (1, 2, 3)]
    results = {}
    with machine(folder) as disk, tempfile.TemporaryFile() as f:
        for name, rule, cases in [
            ("records", RecordRule(INTERFACE, RULES, {"reading": 0}, "limit"), fixture),
            ("feedback", RecordRule(feedback, mapping, {"measurement": 0}, "unused"),
             [(v, 0, bytes([v]).ljust(512, b"\0")) for v in range(4)]),
        ]:
            wire = struct.pack("<I", mask) + rule.wire
            functions = disk.request(INSTALL, payload=wire)
            answers = []
            for block, arg, data in cases:
                os.pwrite(f.fileno(), data, block*BLOCK)
                disk.opens += 1
                sector, action = disk.record(1, f.fileno(), block*BLOCK, arg)
                require(sector == data and action == rule.reference(rule.values(data, arg)), "Bad RV64 result")
                answers.append((index(block, mask), action))
            other = rv32(functions, cases)
            require(other == answers, "Different RV32 index or action")
            summary = dict(spec=wire.hex(), slot=functions[0].hex(), decision=functions[1].hex(),
                           digest=sha256(b"".join(functions)).hexdigest(),
                           code_bytes=sum(map(len, functions)), answers=other)
            if name == "feedback":
                fidelities = teleport([action for _, action in other])
                require(min(fidelities) > 1-1e-12, "Incorrect feed-forward")
                summary.update(branches=len(fidelities), minimum_fidelity=round(min(fidelities), 12),
                               uncorrected_mean=round(sum(teleport([0]*4))/24, 12))
            disk.log.note("Portable functions checked", source="controller", state=summary)
            results[name] = summary
    (folder/"portable.json").write_text(json.dumps(results, indent=2)+"\n")
    print(json.dumps(results))
    return results


def verify(folder):
    results = json.loads((folder/"portable.json").read_text())
    notes = [r["args"]["state"] for r in map(json.loads, (folder/"transcript.jsonl").read_text().splitlines())
             if r["args"].get("text") == "Portable functions checked"]
    # JSON arrays represent tuples as lists.
    require(notes == [results["records"], results["feedback"]], "Disagreement with machine history")
    stream = list(traffic(137))[:32]
    mask = search([(1, 0, block) for block, _ in stream])
    for name, summary in results.items():
        native = bytes.fromhex(summary["slot"]+summary["decision"])
        require(sha256(native).hexdigest() == summary["digest"] and len(native) == summary["code_bytes"],
                "Kernel receipt changed")
    expected = []
    for block, arg in stream:
        reading = int.from_bytes(page(block)[:2], "little")
        expected.append([index(block, mask), int(reading < arg) + 2*(reading > arg)])
    require(results["records"]["answers"] == expected, "Record mismatch")
    feedback = results["feedback"]
    require(feedback["answers"] == [[index(i, mask), i] for i in range(4)], "Correction mismatch")
    values = teleport([v for _, v in feedback["answers"]])
    require(len(values) == feedback["branches"] == 24 and min(values) > 1-1e-12
            and feedback["minimum_fidelity"] == 1 and feedback["uncorrected_mean"] == .5,
            "Invalid branch evidence")
    print("Verified 32 record decisions and 24 simulated branches")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify)
    run(args.workdir or Path("run")/time.strftime("portable-%Y%m%d-%H%M%S"))


if __name__ == "__main__":
    main()
