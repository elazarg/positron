"""Run the visible RAM replacement trial on a fresh Predator or QEMU boot."""

import argparse
import asyncio
import json
import time
from hashlib import sha256
from pathlib import Path

from bench.ble_monitor import check_map
from bench.ble_remote import INPUTS, check_display, display_program
from bench.ble_usb import boot
from bench.x86_ble import EXAMPLES, Peer, check, panel
from harness import ble_monitor as monitor, x86_ble as ble
from tools import build_x86

LINES = ["RAM TRIAL / BLE", "SUM = 91", "LOOP ROLLED BACK", "LINK ROLLED BACK", "2 COMMITS OK"]


def programs():
    # All changes to bytes 32..36 occur inside trial banks. A failed
    # replacement must leave the confirmed result at 36 untouched.
    seed = "".join(f"set r5 {n}\nstore r5 r6 {32+i}\n" for i, n in enumerate(INPUTS))
    first = ble.assemble(seed + (EXAMPLES / "sum.seed").read_text())
    spin = ble.assemble("set r0 1\nstore r0 r1 36\nspin: jnz r0 spin")
    dropped = ble.assemble("set r0 2\nstore r0 r1 36\nyield\nhalt")
    clear = "".join(f"store r1 r1 {i}\n" for i in range(32, 37))
    last = ble.assemble("load r0 r1 36\n" + clear + "yield") + display_program(LINES)
    return first, spin, dropped, last


async def exercise(link, key, physical):
    start = time.monotonic()
    op = ble.Operator(link, key)
    initial, health = await monitor.sample(op)
    check(health and health.get("trial_pending") is False, "A version 3 loader with no trial is required")
    check(health["source"] == build_x86.source_id(build_x86.sources(ble=True)), "Unexpected loader source")
    check(health["pci"][0][0] == (0xA36D8086 if physical else 0x000D1B36), "Unexpected USB host")
    check(initial.next == 1 and initial.state == "empty" and not initial.staged, "Expected a fresh session")
    check(await op.read(32, 5) == bytes(5), "Expected unused test bytes")
    first, spin, dropped, last = programs()
    drawn = await monitor.draw(op, op.state, health)
    prior = await op.replace(first, 91)
    check(await op.read(32, 5) == INPUTS + bytes([91]), "First commit did not publish its RAM")
    outcomes = []
    for code, expected in ((spin, "fuel"), (dropped, "link down")):
        await op.stage(code)
        trial = await op.request(ble.TRY, data=sha256(code).digest())
        if code == dropped:
            pending = await op.program()
            check(pending.pending and pending.digest == sha256(code).digest(), "Candidate not pending")
            await link.reconnect()
        restored = await op.program()
        check(restored == ble.Program(False, expected, prior.digest), "Unexpected rollback state")
        check(op.state.next == trial.next and op.state.receipt == trial.receipt, "Lost trial receipt")
        check(op.state.state == "halted" and op.state.value == 91, "Lost register state")
        check(await op.read(32, 5) == INPUTS + bytes([91]), "Lost original data during trial")
        outcomes.append(expected)
    final = await op.replace(last, 91)
    await link.reconnect()
    check(await op.program() == final and op.state.state == "yielded", "Lost final commit")
    check(await op.read(32, 5) == bytes(5), "Workspace not restored")
    result = await op.request(ble.RUN)
    check(result.state == "halted" and result.value == 91, "Display program did not finish")
    state, end = await monitor.sample(op)
    check(end["program_sha256"] == final.digest.hex() and state.receipt == result.receipt,
          "Final status changed")
    return dict(physical=physical, start=monitor.summary(initial, health), map=drawn,
                confirmed_sha256=[prior.digest.hex(), final.digest.hex()], rollbacks=outcomes,
                preserved_sum=91, test_bytes_restored=True, verified_reconnects=2,
                automatic_retries=op.retries, end=monitor.summary(state, end),
                seconds_after_connection=round(time.monotonic()-start, 3))


async def handoff(link, key, physical, expected_next):
    """Two uninterrupted confirmations over the known halted report. Preserve both panels."""
    op = ble.Operator(link, key)
    start = time.monotonic()
    state, health = await monitor.sample(op)
    check(health and health.get("trial_pending") is False, "Expected no trial")
    check(health["source"] == build_x86.source_id(build_x86.sources(ble=True)), "Unexpected loader source")
    check(health["pci"][0][0] == (0xA36D8086 if physical else 0x000D1B36), "Unexpected USB host")
    report = programs()[-1]
    check(health["program_sha256"] == sha256(report).hexdigest()
          and state.next == expected_next and not state.staged and state.state == "halted"
          and state.size == len(report) and state.pc == len(report) // 4 and state.value == 91,
          "Expected the specified halted display program")
    check(await op.read(36, 1) == bytes(1), "Expected an unused handoff byte")
    sender = ble.assemble("set r0 21\nstore r0 r1 36\nyield\nhalt")
    receiver = ble.assemble("load r0 r1 36\nadd r0 r0\nstore r1 r1 36\nhalt")
    first = await op.replace(sender, 21)
    first_next = op.state.next
    second = await op.replace(receiver, 42)
    check(op.state.next == first_next + 4, "Unexpected command between replacements")
    await link.reconnect()
    fresh = ble.Operator(link, key)
    check(await fresh.program() == second and fresh.state.value == 42, "Lost successor on reconnect")
    check(fresh.state.receipt == op.state.receipt and fresh.state.next == op.state.next, "Receipt changed")
    check(await fresh.read(36, 1) == bytes(1), "Handoff byte left occupied")
    return dict(physical=physical, initial_next=state.next, confirmed_next=[first_next, op.state.next],
                confirmed_sha256=[first.digest.hex(), second.digest.hex()], results=[21, 42],
                fresh_receipt_verified=True, handoff_byte_restored=True, final_next=fresh.state.next,
                automatic_retries=op.retries + fresh.retries, seconds_after_connection=round(time.monotonic()-start, 3))


async def physical(path, after):
    key = ble.private_key(path)
    link = ble.Bluetooth(None)
    try:
        await link.reconnect()
        if after is not None:
            return await handoff(link, key, True, after)
        return await exercise(link, key, True)
    finally:
        await link.close()


def simulated(accel):
    with boot(accel) as (radio, capture, _):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        report = asyncio.run(exercise(peer, key, False))
        radio.disconnect()
        check_display(capture, LINES)
        pci = [[int(value, 16) for value in row] for row in report["start"]["pci"]]
        check_map(capture, pci)
        peer.connect()
        again = asyncio.run(handoff(peer, key, False, report["end"]["next"]))
        radio.disconnect()
        check_display(capture, LINES)
        check_map(capture, pci)
        return dict(accel=accel, visible_after_disconnect=True, handoff=again, **report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--key-file", type=Path, help="run on a fresh, disposable Predator boot")
    mode.add_argument("--accel", choices=("tcg", "kvm"), help="run on a disposable QEMU boot")
    parser.add_argument("--handoff-after", type=int, metavar="NEXT",
                        help="replace the specified halted report with two consecutive versions")
    args = parser.parse_args()
    if args.handoff_after is not None and not args.key_file:
        parser.error("--handoff-after requires --key-file")
    result = asyncio.run(physical(args.key_file, args.handoff_after)) if args.key_file else simulated(args.accel)
    print(json.dumps(result, indent=2))
