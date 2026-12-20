"""Check two recoverable x86 user errors and continuing operator service in QEMU."""

import argparse
import json
import tempfile
import time
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from bench.x86_link import shown
from harness import x86_console, x86_host, x86_relay, x86_world
from harness import x86_operator as op
from tools import build_x86

COMMANDS = (
    "set 18",
    "load 1",
    "run",
    "add 5",
    "load 2",
    "run",
    "load x 2 mul",
    "run",
    "fault",
    "spin",
    "park",
)
ERRORS = {3: "divide-error", 6: "invalid-opcode"}
FIXTURE = Path(__file__).with_name("x86_recovery_fixture.c")


def images():
    """Build a control and a fixture in isolation from the actual boot image."""
    root = build_x86.ROOT / "build"
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        with patch.object(build_x86, "OUTPUT", work / "control"):
            control = build_x86.build(link=True)
            ordinary = build_x86.verified_image(link=True)
        source = work / "source"
        source.mkdir()
        for name in control["sources"]:
            (source / name).write_bytes((build_x86.SOURCE / name).read_bytes())
        compiler = source / "program.c"
        compiler.write_bytes(
            b"#define compile_program compile_checked\n"
            + compiler.read_bytes()
            + b"\n"
            + FIXTURE.read_bytes()
        )
        with (
            patch.object(build_x86, "SOURCE", source),
            patch.object(build_x86, "OUTPUT", work / "fixture"),
        ):
            fixture = build_x86.build(link=True)
            instrumented = build_x86.verified_image(link=True)
        changed = {
            name
            for name in control["sources"].keys() | fixture["sources"].keys()
            if control["sources"].get(name) != fixture["sources"].get(name)
        }
        if changed != {"program.c"}:
            raise ValueError("Unexpected fixture inputs")
        if instrumented == ordinary:
            raise ValueError("The two guest images must differ")
        return {"control": (control, ordinary), "fixture": (fixture, instrumented)}


def check_trace(rows, fixture, keyboard):
    """Recheck every transition, including the operation after each fault."""
    if len(rows) != len(COMMANDS) + 1:
        raise ValueError("Incomplete operator run")
    initial = {
        "session": rows[0]["screen"]["session"],
        "next": 1,
        "last": "boot",
        "state": "ready",
        "value": 43,
    }
    if rows[0] != {"screen": shown(op.check(initial))}:
        raise ValueError("Unexpected initial display")
    current = initial
    for n, (command, row) in enumerate(zip(COMMANDS, rows[1:], strict=True), 1):
        after = op.expected(current, command)
        outcome = "committed"
        if fixture and n in ERRORS:
            after.update(state=ERRORS[n], value=current["value"])
            outcome = "faulted"
        expected = {
            "sequence": n,
            "command": command,
            "outcome": outcome,
            "reply": x86_world.core(after) if keyboard else after,
            "screen": shown(after),
        }
        if row != expected:
            raise ValueError(f"NEXT {n} {command} gave {row}, expected {expected}")
        current = after


def trial(image, accel, *, fixture, keyboard):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp) / "vm"
        x86_host.start(image, work, accel, keyboard=keyboard, lifetime=120)
        stack.callback(x86_host.stop, work)
        console = stack.enter_context(closing(x86_console.Console(work, pace=0.075)))
        if keyboard:
            gate = x86_console.ScreenGate(console)
        else:
            port = stack.enter_context(x86_host.serial(work))
            gate = x86_relay.Gate.attach(port)

        def screen():
            # The emulated display can lag the UART by a refresh. Wait for
            # the same receipt without resending a command or typing a key.
            expected = shown(gate.state)
            deadline = time.monotonic() + 5
            problem = None
            while time.monotonic() < deadline:
                try:
                    frame = console.read()
                    if not frame.pop("entry") and frame == expected:
                        return frame
                    problem = frame
                except x86_console.Unreadable as exc:
                    problem = str(exc)
                time.sleep(0.025)
            raise TimeoutError(f"Screen {problem} did not settle to {expected}")

        rows = [{"screen": screen()}]
        for command in COMMANDS:
            record = (
                gate.submit(command, "worker") if keyboard else gate.submit(command)
            )
            if not keyboard and not op.parked(gate.state):
                gate.confirm()
            row = {k: record[k] for k in ("sequence", "command", "outcome", "reply")}
            rows.append(dict(row, screen=screen()))
        if gate.ledger.open() or gate.ledger.gaps_before(gate.state["next"]):
            raise ValueError("Missing command result")
        check_trace(rows, fixture, keyboard)
        return rows


def measure(accel):
    report = {"format": "x86-link-user-errors-v1", "accelerator": accel}
    for name, (build, image) in images().items():
        fixture = name == "fixture"
        report[name] = {
            "build": build,
            "uart": trial(image, accel, fixture=fixture, keyboard=False),
            "keyboard": trial(image, accel, fixture=fixture, keyboard=True),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    report = measure(args.accel)
    if args.record:
        with args.record.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
    else:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
