"""Rehearse the wide terminal with a fixed input stream on a disposable VM."""

import argparse
import asyncio
import json
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, panel
from harness import ble_monitor as monitor, x86_ble as ble
from harness.live import program
from harness.live.shell import Workspace

FIRST = b"upper a line that passes the old right edge"
BODY = (b"the predator handles this longer line in local memory " + b"0123456789" * 2)
# Type one wrong letter at input cell 75, erase it across a line break on
# the Predator, finish the 80-byte command, recall it with Tab and exit.
TAPE = FIRST + b"\nupper " + BODY[:68] + b"x\b" + BODY[68:] + b"\n\t\nexit\n"


def scripted_terminal():
    # Compile the regular wide program with one substitution. The test
    # reads a public fixture in its own zero-checked 8 KiB workspace.
    _, _, hooks = program.wide_display()
    keyboard = hooks["keyboard"]
    check(keyboard.count("key r1\n") == 1 and len(TAPE) < 256, "Unexpected terminal layout")
    hooks["keyboard"] = keyboard.replace("key r1\n", """
        load r3 r15 35679
        load r1 r3 35680
        jz r1 occupied
        addi r3 r3 1
        store r3 r15 35679
    """)
    template = Path(program.__file__).with_name("terminal.seed").read_text()
    code = ble.assemble(template.format(coefficient=program.WORD, **hooks))
    ops = [ble.OPS[i] for i in code[::4]]
    check("key" not in ops and ops.count("yield") == 2, "Expected scripted input only")
    return code, len(ops) - ops[::-1].index("yield")


async def exercise(op, previous=None, next_number=None):
    code, request = scripted_terminal()
    state, health = await monitor.sample(op)
    check(health and health.get("trial_pending") is False and not state.staged, "Busy loader")
    if previous is None:
        check(state.state == "empty" and state.next == 1, "Expected a fresh model")
    else:
        check(state.state == "halted" and state.next == next_number and
              health["program_sha256"] == previous, "Expected the selected halted program")
    active = await op.replace(code, program.READY)
    check(active.digest == sha256(code).digest(), "Unexpected rehearsal program")
    await op.write(32768, program.terminal(0, 0, wide=True).assets)
    await op.write(35680, TAPE)

    async def run_until(expected):
        for _ in range(32):
            state = await op.request(ble.RUN)
            if state.state != "yielded" or state.pc == request:
                break
        if expected is None:
            check(state.state == "halted", "Exit failed")
        else:
            check(state.state == "yielded" and state.pc == request and
                  state.value == len(expected), "Unexpected request")
            check(await op.read(program.INPUT, len(expected)) == expected, "Input mismatch")

    await run_until(FIRST)
    workspace = Workspace()
    reply = workspace.answer(FIRST.decode("ascii"))
    check(reply.slot == 1, "Missing upper rule")
    await op.write(program.RESPONSE, reply.packet(wide=True))
    await run_until(b"exit")
    # The long line and recall must both complete without a remote answer.
    check(await op.read(35456, 3) == bytes([1, 2, 1]), "Unexpected meters")
    expected = b"P " + BODY.upper() + b"\0"
    check(await op.read(35520, len(expected)) == expected, "Local result mismatch")
    await op.write(program.RESPONSE, workspace.answer("exit").packet(wide=True))
    await run_until(None)
    final = op.state
    await op.transport.reconnect()
    state, status = await monitor.sample(op)
    check(state.state == "halted" and not state.staged and not status["trial_pending"] and
          status["program_sha256"] == active.digest.hex() and state.next == final.next and
          state.receipt == final.receipt, "Rehearsal changed on reconnect")
    return dict(previous_next=next_number, next=state.next, digest=active.digest.hex(),
                script_bytes=len(code), terminal_bytes=len(program.terminal(0, 0, wide=True).code),
                command_bytes=6 + len(BODY), remote_answers=1, local_answers=2,
                result_bytes=len(BODY), recall_verified=True, verified_reconnect=True,
                transport_retries=op.retries, vm_faults=status["vm_faults"] - health["vm_faults"])


async def physical(args):
    link = ble.Bluetooth(None)
    op = ble.Operator(link, ble.private_key(args.key_file))
    try:
        await link.reconnect()
        return await exercise(op, args.previous_sha256, args.replace_halted_at)
    finally:
        await link.close()


def simulate(accel):
    with boot(accel) as (radio, capture, _):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        return asyncio.run(exercise(ble.Operator(peer, key)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--replace-halted-at", type=int)
    parser.add_argument("--previous-sha256")
    args = parser.parse_args()
    flags = (args.key_file, args.replace_halted_at, args.previous_sha256)
    if any(v is not None for v in flags) and not all(flags):
        parser.error("Live mode needs a session, a halted NEXT and a previous SHA-256")
    if args.key_file:
        try:
            report = dict(physical=True, **asyncio.run(physical(args)))
        except (OSError, EOFError, ValueError):
            parser.exit(1, "Rehearsal stopped. Inspect status before continuing.\n")
    else:
        report = dict(physical=False, accel=args.accel, **simulate(args.accel))
    print(json.dumps(report, indent=2))
