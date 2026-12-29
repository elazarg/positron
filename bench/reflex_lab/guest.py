"""Drive two independent S-mode cells through the existing gate port."""

import json
import struct
import subprocess
import time
from hashlib import sha256
from pathlib import Path

from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol.schema import Priv

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "build/gate/gate.elf"
IMAGE = ROOT / "build/workloads/reflex-lab.elf"
LAB, CODE = 0x81A00000, 0x81B00000
RAM, IO = CODE + 4096, CODE + 8192
CELL = 65536
TRIAL = LAB + 16384
STACK = LAB + CELL // 2
HEADER = struct.Struct("<8IQ")
WITNESS = struct.Struct("<4B")
HISTORY = 21 * WITNESS.size
CODE_SIZE = 27 * 4
REPORT = HEADER.size + HISTORY + CODE_SIZE + 16


def require(condition, message):
    if not condition:
        raise ValueError(message)


def prepare(port):
    hello = port.hello()
    require(hello.nharts >= 3, "Need two free harts")
    size = int.from_bytes(port.peek(hello.dtb_addr + 4, 4), "big")
    require(0 < size <= 1 << 20, "Bad device tree size")
    board = Dtb.parse(port.peek(hello.dtb_addr, size)).summary()
    cells = {}
    for hart, base in [(1, LAB), (2, CODE)]:
        require(
            any(
                m["base"] <= base and base + CELL <= m["base"] + m["size"]
                for m in board["memory"]
            ),
            "Cell outside RAM",
        )
        port.sysreg("pmpcell", "w", base | 16, hart=hart)
        regs = [
            port.sysreg(r, hart=hart)
            for r in ("pmpcell", "pmpaddr0", "pmpaddr1", "pmpcfg0", "satp")
        ]
        cells[str(hart)] = regs
        require(
            regs[:3] == [base | 16, base >> 2, (base + CELL) >> 2]
            and regs[3] & 0xFFFFFF == 0x080F08
            and regs[4] == 0,
            f"Unexpected PMP or translation on hart {hart}",
        )
    port.sysreg("mcounteren", "w", 2, hart=1)
    image = ElfImage.from_file(IMAGE)
    for address, data in image.load_plan():
        require(
            LAB <= address and address + len(data) <= STACK,
            "Leave upper half of lab for stack",
        )
        port.poke(address, data)
    # Only a lower bound. A stack slot can be reserved but never written.
    port.poke(STACK, b"\xa5" * (CELL // 2))
    return image, board["timebase_hz"], cells


def build_checker(example):
    output = subprocess.check_output(
        [
            "cargo",
            "build",
            "--locked",
            "--release",
            "--example",
            example,
            "--message-format=json",
        ],
        cwd=ROOT / "workloads/reflex-lab",
    )
    (path,) = [
        msg["executable"]
        for msg in map(json.loads, output.splitlines())
        if msg.get("executable") and msg["target"]["name"] == example
    ]
    return ElfImage.from_file(path)


def load_checker(port, image):
    base, data = image.flat()
    require(
        image.entry == base == LAB and base + len(data) <= TRIAL,
        "Checker location",
    )
    port.poke(base, data)
    require(port.peek(base, len(data)) == data, "Checker readback mismatch")
    return {"bytes": len(data), "sha256": sha256(data).hexdigest()}


def stack_depth(port):
    stack = port.peek(STACK, CELL // 2)
    depth = len(stack.lstrip(b"\xa5"))
    require(0 < depth < len(stack), "Missing stack evidence or stack exhausted")
    return depth


def call(port, hart, pc, **regs):
    port.run(hart, pc, regs, Priv.S)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        # A positive poll can keep waiting after a breakpoint is queued.
        # Drain ready events first and yield only while the hart runs.
        for event in port.poll_events(0.0):
            if event.name == "tick":
                continue
            f = event.fields
            if event.name == "trap" and f["hart"] == hart and f["cause"] == 3:
                return f["snapshot"]
            raise RuntimeError(f"Unexpected event {event}")
        time.sleep(0.0002)
    raise TimeoutError(f"Hart {hart} did not stop")


def learn(port, image, sample, capture, review, *, split, boundaries, next_gap):
    """The resident selects every probe and decides when to start over."""
    rounds = []
    state = call(
        port,
        1,
        image.entry,
        sp=LAB + CELL,
        a0=int(split) | (int(boundaries) << 1),
        a1=next_gap,
    )
    while state.pc != image.symbols["_finished"]:
        require(len(rounds) < 2, "Relearning budget exceeded")
        queries = []
        while state.pc == image.symbols["_sample"]:
            gap, tick = state.x[10:12]
            require(len(queries) < 128 and 0 <= gap < 16 and 0 <= tick < 8, "Bad probe")
            ready = sample(gap, tick)
            queries.append([gap, tick, int(ready)])
            state = call(port, 1, state.pc + 4, a0=int(ready))
        observed = None
        if state.pc == image.symbols["_capture"]:
            gap, tick = state.x[10:12]
            require([gap, tick, 1] in queries, "Unconfirmed calibration read")
            observed = capture(gap, tick)
            require(len(observed) == 5, "Calibration header size")
            state = call(port, 1, state.pc + 4, a0=int.from_bytes(observed, "little"))
        require(state.pc == image.symbols["_review"], "Unexpected lab exit")
        report = decode(port, state.x[10], queries, observed)
        if report["decision"] == "try":
            for i, delay in enumerate(report["delays"]):
                require(
                    [i, delay, 1] in queries
                    and (delay == 0 or [i, delay - 1, 0] in queries),
                    "Unobserved timer boundary",
                )
        rounds.append(report)
        mask = state.x[11]
        require(
            0 <= mask < 65536 and bool(mask) == (report["decision"] == "try"),
            "Invalid review request",
        )
        feedback = review(report, mask) if mask else 0
        state = call(port, 1, state.pc + 4, a0=feedback)
    return rounds, state.x[10]


def decode(port, address, queries, observed):
    require(LAB <= address <= LAB + CELL - REPORT, "Report outside lab")
    raw = port.peek(address, REPORT)
    status, n, revision, repairs, instructions, edges, forks, snapshot, ticks = (
        HEADER.unpack_from(raw)
    )
    require(
        n == len(queries) and repairs <= 21 and status in (0, 1, 3),
        "Invalid lab report",
    )
    history = raw[HEADER.size : HEADER.size + repairs * WITNESS.size]
    code = raw[-CODE_SIZE - 16 : -16]
    table = raw[-16:]
    if status:
        require(not any(code + table), "Refusal exposed a candidate")
    return {
        "probes": queries,
        "sample": observed.hex() if observed else None,
        "decision": {0: "try", 1: "timeout", 3: "framing"}[status],
        "revision": revision,
        "delays": None if status else list(table),
        "repairs": list(map(list, WITNESS.iter_unpack(history))),
        "ticks": ticks,
        "instructions": instructions,
        "edges": edges,
        "forks": forks,
        "snapshot_bytes": snapshot,
        "code": None if status else code.hex(),
    }


def install(port, report):
    code = bytes.fromhex(report["code"])
    table = bytes(report["delays"])
    require(len(code) == CODE_SIZE and len(table) == 16 and max(table) < 8, "Bad image")
    for addr, data in ((CODE, code), (RAM, table)):
        port.poke(addr, data)
        require(port.peek(addr, len(data)) == data, "Native readback mismatch")


def invoke(port, phase, request, *, table=RAM):
    require((phase, len(request)) in ((0, 1), (1, 6)), "Bad adapter request")
    require(table == RAM or (phase == 0 and table == RAM + 16), "Bad table address")
    return callback(port, phase, request, table)


def callback(port, phase, request, table, *, stop=None):
    # No physical MMIO. The register page is ordinary RAM in hart 2's cell.
    require(0 < len(request) <= 40, "Bad register input")
    before = request.ljust(40, b"\xa5")
    port.poke(IO, before + b"\xff")
    state = call(port, 2, CODE, a0=IO, a1=table, a2=phase)
    require(CODE <= state.pc < CODE + CODE_SIZE, "Unexpected reflex exit")
    require(stop is None or state.pc == stop, "Unexpected callback length")
    after = port.peek(IO, 41)
    require(after[:-1] == before, "Reflex changed its input")
    return after[-1]


def withdraw(port):
    """At a breakpoint the hart is frozen. Erase its code and data."""
    for address, size in ((CODE, CODE_SIZE), (RAM, 16), (IO, 41)):
        port.poke(address, bytes(size))
        require(port.peek(address, size) == bytes(size), "Stale trial bytes")
