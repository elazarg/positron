"""Type through QEMU's real keyboard path and disconnect while running downloaded rules."""

import argparse
import asyncio
import json
import time
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, check_hidden, panel
from harness import x86_ble as ble
from harness.live.bridge import Bridge
from harness.x86_boot import GLYPHS
from tools import build_x86, x86_ble_kit, x86_media

KEYS = {"*": ("shift", "8"), "+": ("shift", "equal"), "(": ("shift", "9"),
        ")": ("shift", "0"), "=": ("equal",), " ": ("spc",), "\t": ("tab",),
        "\b": ("backspace",), "\n": ("ret",)}
GLYPHS_WITH_SPACE = {**GLYPHS, (0,) * 7: " "}


def displayed(capture, result):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        read, _ = panel(capture(), glyphs=GLYPHS_WITH_SPACE)
        if read(268, 186 + 5 * 18, len(result)) == result:
            return
        time.sleep(0.03)
    raise ValueError(f"Missing simulated output {result!r}")


async def exercise(peer, key, capture, press, wide=False):
    op = ble.Operator(peer, key)
    bridge = Bridge(op)
    await bridge.install(wide=wide)
    if wide:
        # The program can repaint the former pairing area after authentication.
        frame = capture()
        width, height = map(int, frame.split(b"\n", 2)[1].split())
        scale = min(width // 544, height // 384)
        _, pixel = panel(frame, full=True)
        check(pixel(0, 16) == bytes.fromhex("102e40"), "Missing full width title bar")
        check(pixel(width // scale - 1, height // scale - 1) == bytes.fromhex("081b29"),
              "Missing full width footer")
    else:
        check_hidden(capture())

    def type_line(line):
        for char in line + "\n":
            press(*KEYS.get(char, (char,)))

    type_line("6*7")
    check(await bridge.step() == "answered", "First expression bypassed the operator")
    displayed(capture, "T 42")
    type_line("f(x)=x*x+1")
    check(await bridge.step() == "answered", "Missing definition")
    before = op.state.next
    peer.radio.disconnect()
    # No GATT traffic or Python command handling while these execute.
    for line, output in [("7*8", "P 56"), ("f 7", "P 50"), ("\t", "P 50"), ("f(8)", "P 65"),
                         ("3*9\b5", "P 15")]:
        type_line(line)
        displayed(capture, output)
    check(peer.radio.advertising, "Radio reconnected unexpectedly")
    peer.connect()
    check(await bridge.step() == "ready", "Local command needed a response")
    after = op.state.next
    check(after == before, "Local command used the operator")
    check(bridge.local_meter == 5, "Incorrect local count")
    _, pixel = panel(capture())
    for y, count, color in [(50, 2, "61ddeb"), (61, 5, "60e6ad"), (72, 2, "60e6ad")]:
        check(all(pixel(89 + x, 186 + y).hex() == color for x in range(2 * count)), "Missing meter")
        check(pixel(89 + 2 * count, 186 + y).hex() == "081b29", "Unexpected meter length")
    type_line("upper bee")
    peer.drop = True
    check(await bridge.step() == "answered" and op.retries == 1, "Missing reply recovery")
    displayed(capture, "T BEE")
    type_line("upper ram")
    displayed(capture, "P RAM")
    check(await bridge.step() == "ready", "Repeated upper needed operator")
    type_line("exit")
    check(await bridge.step() == "closed", "Exit did not return to local pad")
    check(await op.read(32768, 8192) == bytes(8192), "Terminal RAM not cleared")
    return dict(program_bytes=len(bridge.term.code), terminal_sha256=bridge.term.digest.hex(),
                assets_bytes=len(bridge.term.assets) + len(bridge.term.labels), local_results_offline=[56, 50, 50, 65, 15],
                next_before_and_after_offline=[before, after], meters_verified=True,
                dropped_reply_retries=op.retries, terminal_workspace_cleared=True, rules=len(bridge.workspace.rules))


def simulate(accel, cold, wide=False):
    image = build_x86.verified_image(ble=True)
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel")) if cold else None
    with boot(accel, image, 16 if cold else None, files) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        report = asyncio.run(exercise(peer, key, capture, press, wide))
        if wide:
            report["wide"] = True
        return dict(physical=False, accel=accel, revision=16 if cold else None,
                    efi_sha256=sha256(x86_media._read_loader(image)).hexdigest(), **report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--cold", action="store_true", help="use pinned local firmware for revision 16")
    parser.add_argument("--wide", action="store_true")
    args = parser.parse_args()
    print(json.dumps(simulate(args.accel, args.cold, args.wide), indent=2))
