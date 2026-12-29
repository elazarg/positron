"""Hold calibration fixed. Try every proposed handler with and without rehearsal."""

import json
import struct
import subprocess
from hashlib import sha256

from harness.elf import ElfImage

from . import device, guest
from .guest import require

TRIAL = guest.LAB + 16384
RESULT = struct.Struct("<IIII4B")
WORDS = struct.Struct("<27I")
FIELDS = ("status", "received", "low", "high", "id")
LABELS = ("status", "bytes received", "length low", "length high", "report ID")


def build():
    output = subprocess.check_output(
        [
            "cargo",
            "build",
            "--locked",
            "--release",
            "--example",
            "screen",
            "--message-format=json",
        ],
        cwd=guest.ROOT / "workloads/reflex-lab",
    )
    (path,) = [
        msg["executable"]
        for msg in map(json.loads, output.splitlines())
        if msg.get("executable") and msg["target"]["name"] == "screen"
    ]
    return ElfImage.from_file(path)


def proposals(code, delays, sample):
    """Only fixed, terminating edits of the lab's current handler run natively."""
    yield "learned", code, delays
    # Keep a second correct implementation, with XOR in place of subtraction.
    alt = list(WORDS.unpack(code))
    for i, expected in enumerate(sample):
        pos = 7 + 3 * i
        require(
            alt[pos] == ((-expected & 4095) << 20 | 0x28293), "Unexpected comparison"
        )
        alt[pos] = expected << 20 | 0x2C293  # xori t0,t0,expected
    yield "xor", WORDS.pack(*alt), delays
    for name, gap, other in [("early", 6, 5), ("late", 5, 6)]:
        table = delays.copy()
        table[gap] = delays[other]
        yield name, code, table
    for i, field in enumerate(FIELDS):
        pos = 8 + 3 * i
        omit = list(WORDS.unpack(code))
        require(omit[pos] & 0x01FFF07F == 0x29063, "Unexpected bnez")
        omit[pos] = 0x13  # nop
        yield f"omit-{field}", WORDS.pack(*omit), delays
        weak = list(WORDS.unpack(code))
        weak[pos - 1] = 0x0012F293  # andi t0,t0,1
        if sample[i] & 1:
            weak[pos] ^= 1 << 12  # beqz instead of bnez
        yield f"bit-{field}", WORDS.pack(*weak), delays
    # Compare the XOR of status and received length. Matching changes cancel.
    pair = list(WORDS.unpack(code))
    pair[6:11] = [
        0x00154303,  # lbu t1,1(a0)
        0x00254283,  # lbu t0,2(a0)
        0x0062C2B3,  # xor t0,t0,t1
        (sample[0] ^ sample[1]) << 20 | 0x2C293,
        0x13,
    ]
    yield "pair", WORDS.pack(*pair), delays


def rehearse(port, image, code, table, observed, sample):
    data = code + bytes(table) + bytes(observed) + sample + bytes(3)
    port.poke(TRIAL, data + bytes(RESULT.size))
    state = guest.call(port, 1, image.entry, sp=guest.LAB + guest.CELL, a0=TRIAL)
    require(
        state.pc == image.symbols["_screened"] and state.x[10] == 1, "Failed rehearsal"
    )
    after = port.peek(TRIAL, len(data) + RESULT.size)
    require(after.startswith(data), "Trial changed its input")
    first, single, total, failed, *witness = RESULT.unpack_from(after, len(data))
    require(0 < first <= single <= total and failed <= 10, "Bad screening counts")
    return {
        "first_steps": first,
        "single_steps": single,
        "total_steps": total,
        "failed_pass": failed,
        "witness": witness if failed else None,
    }


def challenges(states):
    """One independent edge per gap, including three additional reply faults."""
    extra = {"failed": (255, 32), "empty": (1, 0), "both": (0, 33)}
    faults = ["error", "short", "reset", "extended", "other", "mixed", *extra]
    for gap in range(16):
        fault = faults[gap - 1] if 1 <= gap <= len(faults) else None
        delay = next(t for t in range(8) if device.sample(states, gap, t))
        case = None if fault in extra else fault
        reply = device.capture("thinkpad", states, gap, delay, case)
        if fault in extra:
            reply = bytes(extra[fault]) + reply[2:]
        yield [gap, delay, fault, reply.hex()]


def run(port, image, report, states):
    base, data = image.flat()
    require(
        image.entry == base == guest.LAB and base + len(data) <= TRIAL,
        "Screen location",
    )
    port.poke(base, data)
    require(port.peek(base, len(data)) == data, "Screen readback mismatch")
    code = bytes.fromhex(report["code"])
    sample = bytes.fromhex(report["sample"])
    observed = report["delays"]
    cases = list(challenges(states))
    require(
        observed == [c[1] for c in cases] and sample.hex() == cases[0][3],
        "Bad calibration",
    )
    rows = {}
    for name, words, table in proposals(code, observed, sample):
        row = rehearse(port, image, words, table, observed, sample)
        row["sha256"] = sha256(words + bytes(table)).hexdigest()
        # Measure the counterfactual even for rejected proposals. Only RAM
        # belongs to the second cell. No action goes to the class driver.
        guest.install(port, {"code": words.hex(), "delays": table})
        actions = []
        for gap, ready, _, prefix in cases:
            delay = guest.invoke(port, 0, bytes([gap]))
            action = None
            if delay == ready:
                action = guest.invoke(port, 1, bytes([gap]) + bytes.fromhex(prefix))
                require(action in (8, 9), "Missing native action")
            actions.append([delay, action])
        guest.withdraw(port)
        row["native"] = actions
        rows[name] = row
    return {
        "screen": {"bytes": len(data), "sha256": sha256(data).hexdigest()},
        "probes": report["probes"],
        "review": report["review"],
        "sample": report["sample"],
        "cases": cases,
        "proposals": rows,
    }


def score(results):
    reference = [[tick, 9 if case else 8] for _, tick, case, _ in results["cases"]]
    rows = list(results["proposals"].values())
    for name, limit, cost in [
        ("direct", 0, None),
        ("low bit", 1, "first_steps"),
        ("each bit", 8, "single_steps"),
        ("plus pairs", 10, "total_steps"),
    ]:
        keep = [r for r in rows if not r["failed_pass"] or r["failed_pass"] > limit]
        wrong = sum(r["native"] != reference for r in keep)
        steps = sum(r[cost] for r in rows) if cost else 0
        yield name, len(keep), wrong, steps


def explain(row):
    failed = row["failed_pass"]
    if not failed:
        return "Passed all checks."
    gap, field, actual, expected = row["witness"]
    if not field:
        return f"After {gap} idle ticks the read was at tick {actual}, expected {expected}."
    first = LABELS[field - 1]
    if failed <= 8:
        return f"Accepted a change to bit {failed - 1} of {first}."
    other = LABELS[(field - 1 + failed - 8) % len(LABELS)]
    return f"Accepted simultaneous low-bit changes to {first} and {other}."
