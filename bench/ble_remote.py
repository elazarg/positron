"""Test program replacement, reconnect and print the result on the target."""

import argparse
import asyncio
import json
import time
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from bench.x86_ble import EXAMPLES, Peer, check, panel
from harness import x86_ble as ble
from harness.x86_boot import GLYPHS

INPUTS = bytes([7, 13, 29, 42])


def result_lines(pci, total):
    return [
        "REMOTE RUN / BLE",
        f"PCI {pci:08X}",
        " + ".join(str(n) for n in INPUTS),
        f"SUM = {total}",
        "RECONNECT OK",
    ]


def display_program(lines):
    # Start on a fresh line and leave a free line for typing. A full-width
    # line would wrap before the newline, scrolling the result too soon.
    check(len(lines) <= 5 and all(len(line) < 19 for line in lines), "Result exceeds local pad")
    text = "\n" + "\n".join(lines) + "\n"
    return ble.assemble("".join(f"set r1 {ord(c)}\nputc r1\n" for c in text) + "halt")


async def exercise(link, key, expected_pci, repeat_after=None):
    """Use an already connected link. Keep the original RAM bytes and receipts private."""
    probe = ble.assemble((EXAMPLES / "probe.seed").read_text())
    program = ble.assemble((EXAMPLES / "sum.seed").read_text())
    inputs = INPUTS
    start = time.monotonic()
    op = ble.Operator(link, key)
    initial = await op.request()
    check(not initial.staged, "Pending upload. Leaving it intact.")
    if repeat_after is None:
        check(initial.state == "empty" and not initial.size, "Expected an empty machine")
    else:
        previous = display_program(result_lines(expected_pci, sum(inputs)))
        check(initial.next == repeat_after and initial.state == "halted"
              and initial.pc * 4 == initial.size == len(previous),
              "Expected the previous halted display program and its final NEXT")
    await op.install(probe)
    first = await op.request(ble.RUN)
    check(first.state == "halted" and first.value == expected_pci, "Unexpected PCI identity")

    # Stage the right bytes but present the previous program's digest.
    staged = await op.request(ble.BEGIN, data=program)
    try:
        await op.request(ble.INSTALL, data=sha256(probe).digest())
    except ValueError:
        # Only a verified rejection at the same sequence counts as evidence.
        if op.state is None or not op.state.rejected or op.state.next != staged.next:
            raise
    else:
        raise ValueError("Mismatched program digest accepted")
    rejected = await op.request()
    check(rejected.next == staged.next and rejected.receipt == staged.receipt
          and rejected.size == len(probe) and rejected.staged == len(program),
          "Rejected install changed the receipt or installed size")
    reset = await op.request(ble.RESTART)
    check(reset.state == "ready" and reset.value == 0 and reset.pc == 0, "Probe did not reset")
    again = await op.request(ble.RUN)
    check(again.state == "halted" and again.value == first.value, "Original probe failed")
    probe_end = time.monotonic()

    original = await op.read(32, 5)
    try:
        # A distinct output sentinel prevents an old result from passing the test.
        await op.write(32, inputs + b"\0")
        installed = await op.request(ble.INSTALL, data=sha256(program).digest())
        check(installed.state == "ready" and installed.size == len(program) and not installed.staged,
              "Correct digest did not publish the staged program")
        check(await op.read(32, 5) == inputs + b"\0", "Replacement changed input RAM")
        result = await op.request(ble.RUN)
        check(result.state == "halted" and result.value == sum(inputs), "Unexpected sum")
        output = await op.read(36, 1)
        check(output == bytes([result.value]), "Program did not store the sum")
        before = op.state
        disconnect = time.monotonic()
        await link.reconnect()
        resumed = await op.request()
        check(resumed.next == before.next and resumed.receipt == before.receipt
              and resumed.state == "halted" and resumed.value == result.value,
              "Reconnect lost the last receipt or result")
        after = await op.read(36, 1)
        check(after == output, "Reconnect changed output RAM")
        reconnect_end = time.monotonic()
    finally:
        # Never guess a sequence number after an unconfirmed transport failure.
        if op.state is None:
            raise ConnectionError("Unconfirmed command. Check RAM before continuing.")
        await op.write(32, original)
        check(await op.read(32, 5) == original, "RAM restoration failed")
    restored = time.monotonic()
    program = display_program(result_lines(first.value, result.value))
    await op.install(program)
    displayed = await op.request(ble.RUN)
    check(displayed.state == "halted" and displayed.pc * 4 == len(program),
          "Result program did not finish")
    end = time.monotonic()
    return {
        "initial_next": initial.next,
        "pci_hex": f"{first.value:08X}",
        "wrong_digest_rejected": True,
        "next_before_and_after_rejection": [staged.next, rejected.next],
        "pci_after_restart_hex": f"{again.value:08X}",
        "inputs_survived_install": True,
        "sum_r0": result.value,
        "offset_36_before_and_after_reconnect": [output.hex(), after.hex()],
        "next_before_and_after_reconnect": [before.next, resumed.next],
        "receipt_retained": True,
        "ram_restored": True,
        "display_program_bytes": displayed.size,
        "final_next": op.state.next,
        "automatic_retries": op.retries,
        "seconds": {
            "probe_and_rejection": round(probe_end - start, 3),
            "install_and_sum": round(disconnect - probe_end, 3),
            "reconnect_and_read": round(reconnect_end - disconnect, 3),
            "through_ram_restore": round(restored - start, 3),
            "display_result": round(end - restored, 3),
        },
    }


async def physical(path, repeat_after):
    key = ble.private_key(path)
    link = ble.Bluetooth(None)
    try:
        start = time.monotonic()
        await link.reconnect()
        connected = time.monotonic()
        report = await exercise(link, key, 0xA36D8086, repeat_after)
        report["seconds"]["discovery_and_connect"] = round(connected - start, 3)
        return dict(physical=True, **report)
    finally:
        await link.close()


def check_display(capture, lines):
    glyphs = {
        **GLYPHS,
        (0, 0, 0, 0, 0, 0, 0): " ",
        (0, 4, 4, 31, 4, 4, 0): "+",
        (0, 0, 31, 0, 31, 0, 0): "=",
    }
    end = time.monotonic() + 3
    while time.monotonic() < end:
        read, _ = panel(capture(), glyphs=glyphs)
        if all(read(268, 186 + row * 18, len(line)) == line
               for row, line in enumerate(lines, 1)):
            return
        time.sleep(0.05)
    raise ValueError("Result was not visible after disconnect")


def simulated(accel):
    with boot(accel) as (radio, capture, _):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        report = asyncio.run(exercise(peer, key, 0x000D1B36))
        radio.disconnect()
        check_display(capture, result_lines(0x000D1B36, 91))
        return dict(physical=False, accel=accel, visible_after_disconnect=True, **report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--accel", choices=["kvm", "tcg"], help="use a disposable QEMU machine")
    mode.add_argument("--key-file", type=Path, help="run on the physical Predator with a saved session")
    parser.add_argument("--repeat-after", type=int, metavar="NEXT",
                        help="replace this trial's halted display on the same physical boot")
    args = parser.parse_args()
    if args.repeat_after is not None and not args.key_file:
        parser.error("--repeat-after requires --key-file")
    try:
        report = (asyncio.run(physical(args.key_file, args.repeat_after)) if args.key_file
                  else simulated(args.accel))
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Remote trial stopped. {exc}\n")
