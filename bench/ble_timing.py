"""Measure the guest's xHCI reset in QEMU's timestamped register trace."""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, panel
from harness import x86_ble as ble
from tools import build_x86, x86_media


def reset_gap(trace):
    """The final reset must lead to our status poll and one-slot setup.

    Firmware can also issue HCRST. Check the subsequent writes so a missing
    guest reset cannot silently pass on the firmware's timing.
    """
    events = [line.split(maxsplit=1) for line in trace.splitlines() if "usb_xhci_" in line]
    resets = [
        i
        for i, (_, event) in enumerate(events)
        if event == "usb_xhci_oper_write off 0x0000, val 0x00000002"
    ]
    check(resets, "No xHCI reset in QEMU trace")
    i = resets[-1]
    check(
        events[i + 1 : i + 2] and events[i + 1][1].startswith("usb_xhci_oper_read off 0x0000,"),
        "First post-reset access was not the command poll",
    )
    writes = (event for _, event in events[i + 1 :] if "_write " in event)
    check(
        next(writes, None) == "usb_xhci_oper_write off 0x0038, val 0x00000001",
        "Missing guest one-slot setup after reset",
    )
    start, end = (datetime.fromisoformat(row[0]) for row in events[i : i + 2])
    return round((end - start).total_seconds() * 1_000_000)


def occupy(radio, capture):
    """Read the public name repeatedly without authenticating, then reconnect."""
    radio.connect()
    start = time.monotonic()
    reads = 0
    while not radio.advertising:
        check(radio.att(b"\x0a\x03\0") == b"\x0bPOSITRON", "Public name read failed")
        reads += 1
        try:
            radio.wait(lambda: radio.advertising, 2)
        except TimeoutError:
            check(time.monotonic() - start < 24, "Discovery extended unauthorized connection")
    seconds = round(time.monotonic() - start, 3)
    check(seconds >= 14 and reads >= 7 and 0x0406 in radio.commands, "Premature disconnect")
    peer = Peer(radio)
    peer.connect()
    key = bytes.fromhex(panel(capture())[0](0, 134, 32))
    state = asyncio.run(ble.Operator(peer, key).request())
    check(state.next == 1, "Operator could not reconnect after idle disconnect")
    return {"public_reads": reads, "disconnect_seconds": seconds, "reconnected": True}


def measure(image, accel, *, idle=False):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "registers.log"
        with boot(accel, image, trace=path) as (radio, capture, _):
            radio.wait(lambda: radio.advertising, 50)
            connection = occupy(radio, capture) if idle else None
        return reset_gap(path.read_text()), connection


def trial(accel, idle):
    image = build_x86.verified_image(ble=True)
    gaps = []
    result = {
        "accel": accel,
        "physical": False,
        "efi_sha256": sha256(x86_media._read_loader(image)).hexdigest(),
        "reset_to_read_us": gaps,
    }
    for i in range(3):
        gap, connection = measure(image, accel, idle=idle and i == 0)
        check(gap >= 1000, f"xHCI accessed after only {gap} us")
        gaps.append(gap)
        if connection:
            result["unauthenticated"] = connection
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument(
        "--idle", action="store_true", help="also exercise the unauthenticated deadline"
    )
    args = parser.parse_args()
    print(json.dumps(trial(args.accel, args.idle), indent=2))
