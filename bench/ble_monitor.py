"""Check the access map and authenticated read-only diagnostics on a disposable guest."""

import argparse
import asyncio
import json
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, check_hidden, panel
from harness import ble_monitor as monitor, ble_monitor_screen as ui, x86_ble as ble
from tools import build_x86, x86_ble_kit, x86_media


def check_map(capture, pci):
    """Read the visible labels and access markers from the guest framebuffer."""
    _, pixel = panel(capture())
    check(pixel(17, 196) == bytes.fromhex("eff7ff"), "Missing negative center")
    check(pixel(25, 192) == bytes.fromhex("60e6ad"), "Missing positive particle")

    def label(x, y, text, color):
        ink = color.to_bytes(3, "big")
        for i, ch in enumerate(text):
            rows = bytes(sum((pixel(x + i * 6 + col, y + row) == ink) << (7 - col)
                             for col in range(5)) for row in range(7))
            check(rows == (bytes(7) if ch == " " else ui.FONT[ch][:7]), f"Bad {text!r} at character {i}")

    label(36, 193, "CONTROL MAP", ui.CYAN)
    label(201, 193, "SNAPSHOT", ui.DIM)
    for top, row in zip((25, 36, 49, 60, 71, 82, 95, 106, 117), ui.rows(pci[0][0], pci[1][0]), strict=True):
        name, detail, access, color = row
        y = 186 + top
        label(23, y, name, ui.WHITE)
        label(89, y, detail, ui.DIM)
        label(168, y, access, color)
        check(pixel(160, y + 3) == color.to_bytes(3, "big"), "Bad access marker")


async def exercise(peer, key, capture, press, expected):
    op = ble.Operator(peer, key)
    state, health = await monitor.sample(op)
    check(state.next == 1 and state.state == "empty", "Expected fresh boot")
    check(health is not None and health["phase"] == "OPERATOR", "Missing diagnostic report")
    for field, value in expected.items():
        check(health[field] == value, f"Unexpected {field}")
    host, wireless = health["pci"]
    check(host[0] == 0x000D1B36 and host[1] >> 8 == 0x0C0330 and wireless == [0xFFFFFFFF] * 3,
          "Unexpected virtual PCI functions")
    check_hidden(capture())
    drawn = await monitor.draw(op, state, health)
    peer.radio.disconnect()
    check_map(capture, health["pci"])
    press("shift", "a")
    press("1")
    check(panel(capture())[0](268, 186, 2) == "A1", "Lost local typing")
    peer.connect()
    current, again = await monitor.sample(op)
    check(current.next == drawn["final_next"] and again["connections"] == 2, "Lost state")
    check(await op.read(ui.BASE, drawn["tile_bytes"]) == bytes(drawn["tile_bytes"]), "Map data remained")
    check(await monitor.probe(op) == health["pci"], "Cached PCI report disagrees with VM reads")
    # Fall off the end of this one-instruction program, then recover.
    await op.install(ble.assemble("set r0 1"))
    fault = await op.request(ble.RUN)
    current, after_fault = await monitor.sample(op)
    check(current.state == "fault" and current.next == fault.next and current.receipt == fault.receipt,
          "Status changed the failed program's receipt")
    check(after_fault["vm_faults"] == 1 and after_fault["last_fault_pc"] == 1, "Lost fault")
    recovery = ble.assemble("halt")
    before = await op.install(recovery)
    peer.drop = True
    result = await op.request(ble.RUN)
    check(op.retries == 1 and result.state == "halted" and result.next == before.next + 1,
          "Lost reply did not recover exactly once")
    await peer.reconnect()
    fresh = ble.Operator(peer, key)
    final, last = await monitor.sample(fresh)
    check(final.receipt == result.receipt and final.next == result.next, "Could not confirm last action")
    check(last == dict(after_fault, connections=4, program_sha256=sha256(recovery).hexdigest()),
          "Program, fault history or radio retries changed")
    check_map(capture, health["pci"])
    return dict(start=monitor.summary(state, health), map=drawn, checked_labels=True, local_typing=True,
                pci_probe_matched=True, fault_reported=True, dropped_replies=1, operator_retries=op.retries,
                fresh_operator_verified_receipt=True, end=monitor.summary(final, last))


def simulated(accel, revision):
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel")) if revision is not None else None
    image = build_x86.verified_image(ble=True)
    schedule = [1, 1, 1, 255, 256, 2729] if revision == 16 else []
    expected = dict(source=build_x86.source_id(build_x86.sources(ble=True)), vm_faults=0,
                    last_fault_pc=None, usb_retries=len(schedule), connections=1,
                    firmware={None: "already running", 0: "BT0", 16: "BT16", "ax211": "BTAX"}[revision],
                    bluetooth_usb="8087:0033" if revision == "ax211" else "8087:0AAA")
    with boot(accel, image, revision, files) as (radio, capture, press):
        radio.receive_errors.extend(schedule)
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        result = asyncio.run(exercise(peer, key, capture, press, expected))
        check(not radio.receive_errors, "Incomplete injected error schedule")
        return dict(accel=accel, physical=False, revision=revision, faults_at_fragment=schedule,
                    efi_sha256=sha256(x86_media._read_loader(image)).hexdigest(), **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--revision", choices=("0", "16", "ax211"), help="cold firmware path")
    args = parser.parse_args()
    rev = int(args.revision) if args.revision in ("0", "16") else args.revision
    print(json.dumps(simulated(args.accel, rev), indent=2))
