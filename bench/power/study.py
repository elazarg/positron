"""Exercise two power layouts, system changes and missing evidence in one session."""

import re
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ALL = (1 << 20) - 1


@dataclass(frozen=True)
class Case:
    name: str
    expected: str
    online: int = 1
    bay: int = 31
    flags: int = 2
    unit: int = 0
    rate: int = 2000
    remaining: int = 20000
    full: int = 40000
    valid: int = ALL
    attachment: int = 1
    base: int = 32
    age: int = 25

    def data(self, extended):
        sizes = (self.remaining, self.full)
        return struct.pack(
            "<4B4I",
            self.online,
            self.bay,
            self.flags,
            self.unit,
            self.rate,
            *(sizes[::-1] if extended else sizes),
            14200,
        )

    def wire(self, extended, at_ms):
        prefix = struct.pack(
            ">IBIII", self.attachment, self.base, self.valid, at_ms, at_ms + self.age
        )
        return b":" + (prefix + self.data(extended)).hex().encode() + b"."


# The first five also run through ACPICA with its operation region simulator.
REFERENCE = (
    Case("charging", "AC online charging 50% 20000/40000 mWh 2000 mW age 25ms"),
    Case(
        "unplug",
        "AC offline discharging 49% 19999/40000 mWh 8000 mW age 25ms",
        online=0,
        flags=1,
        rate=8000,
        remaining=19999,
    ),
    Case(
        "under load",
        "AC offline discharging 42% 16800/40000 mWh 25000 mW age 25ms",
        online=0,
        flags=1,
        rate=25000,
        remaining=16800,
    ),
    Case(
        "reconnect",
        "AC online idle limited 80% 32000/40000 mWh 0 mW age 25ms",
        flags=8,
        rate=0,
        remaining=32000,
    ),
    Case(
        "charge units",
        "AC online charging 60% 3000/5000 mAh 250 mA age 25ms",
        unit=1,
        rate=250,
        remaining=3000,
        full=5000,
    ),
)
CASES = REFERENCE + (
    Case(
        "unknown quantity",
        "AC online charging ?% ?/40000 mWh ? mW age 25ms",
        remaining=0xFFFFFFFF,
        rate=0xFFFFFFFF,
    ),
    Case(
        "zero",
        "AC offline discharging critical 0% 0/40000 mWh 2000 mW age 25ms",
        online=0,
        flags=5,
        remaining=0,
    ),
    Case(
        "missing status byte",
        "AC online state ? ?% ?/40000 mWh ? mW failed _BST age 25ms",
        valid=ALL ^ (1 << 18),
    ),
    Case(
        "missing unit byte", "AC online charging ?% failed info age 25ms", valid=ALL ^ 8
    ),
    Case(
        "missing adapter byte",
        "AC ? charging 50% 20000/40000 mWh 2000 mW failed _PSR age 25ms",
        valid=ALL ^ 1,
    ),
    Case("read failed", "AC ? battery ? failed _PSR _STA age 25ms", valid=0),
    Case("absent pack", "AC online battery absent age 25ms", bay=15),
    Case("bad source", "AC ? charging 50% 20000/40000 mWh 2000 mW age 25ms", online=2),
    Case("bad charge flags", "AC online state ? ?% ?/40000 mWh ? mW age 25ms", flags=3),
    Case("unknown units", "AC online charging ?% age 25ms", unit=4),
    Case(
        "above full",
        "AC online charging ?% 40001/40000 mWh 2000 mW age 25ms",
        remaining=40001,
    ),
    Case("other attachment", "wrong source", attachment=2),
    Case("wrong region", "wrong source", base=0),
    Case("clock reversal", "bad time", age=-1),
    Case(
        "last fresh",
        "AC online charging 50% 20000/40000 mWh 2000 mW age 5000ms",
        age=5000,
    ),
    Case("expired", "stale age 5001ms", age=5001),
    Case(
        "recovered",
        "AC offline discharging 25% 10000/40000 mWh 9000 mW age 0ms",
        online=0,
        flags=1,
        rate=9000,
        remaining=10000,
        age=0,
    ),
)


def compile_table(work, name):
    args = ["iasl", "-p", name]
    if name in ("extended", "indirect"):
        args.extend(["-D", name.upper()])
    asl = HERE / ("oracle.asl" if name == "oracle" else "power.asl")
    subprocess.run([*args, asl], check=True, cwd=work, stdout=subprocess.DEVNULL)
    return work / f"{name}.aml"


def check_reference(work, table, oracle):
    """Independently check the meaning of each supplied register image."""
    extended = table.stem == "extended"
    info = "_BIX" if extended else "_BIF"
    commands = []
    for c in REFERENCE:
        words = struct.unpack("<5I", c.data(extended))
        commands.append(r"ev \PSET " + " ".join(hex(w) for w in words))
        for path in (
            "ACAD._STA",
            "ACAD._PSR",
            "BAT0._STA",
            f"BAT0.{info}",
            "BAT0._BST",
        ):
            commands.append("ev \\_SB." + path)
    result = subprocess.check_output(
        ["acpiexec", "-di", "-dr", "-b", ";".join(commands), table, oracle],
        text=True,
        cwd=work,
        stderr=subprocess.STDOUT,
        timeout=15,
    )
    blocks = result.split("Evaluating \\PSET")[1:]
    if (
        len(blocks) != len(REFERENCE)
        or "ACPI Error" in result
        or "ACPI Warning" in result
    ):
        raise ValueError(f"Incomplete ACPICA run\n{result}")
    observed = {}
    for c, block in zip(REFERENCE, blocks):
        parts = block.split("Evaluating \\_SB.")[1:]
        data = {
            p.splitlines()[0]: [
                int(x, 16) for x in re.findall(r"\[Integer\] = ([A-Fa-f0-9]+)", p)
            ]
            for p in parts
        }
        b = data.get(f"BAT0.{info}", [])
        offset = int(extended)
        if (
            data.get("ACAD._STA") != [15]
            or data.get("ACAD._PSR") != [c.online]
            or data.get("BAT0._STA") != [c.bay]
            or b[offset : offset + 4] != [c.unit, 45000, c.full, 1]
            or data.get("BAT0._BST") != [c.flags, c.rate, c.remaining, 14200]
        ):
            raise ValueError(f"{c.name} disagrees with ACPICA\n{block}")
        observed[c.name] = {
            "online": data["ACAD._PSR"][0],
            "bay": data["BAT0._STA"][0],
            "unit": b[offset],
            "full": b[offset + 2],
            "status": data["BAT0._BST"],
        }
    return observed
