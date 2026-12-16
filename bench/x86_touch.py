"""Boot the PAD1 image and exercise its real i8042 path on QEMU."""

import argparse
import asyncio
import json

from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import build_x86


async def exercise(accel, image):
    with boot(accel, image=image) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        op = ble.Operator(peer, key)
        source = await touch.identify(op)
        before = await touch.sample(op)
        check(before["mode"] == 0 and before["tables"], f"inventory {before}")
        check(
            not await peer.transfer(ble.encode(bytes(16), 1, 12, 1)), "unsigned action"
        )
        for action, data in ((2, b"\4\0"), (2, b"\0\2"), (4, b""), (6, b"\1\3")):
            try:
                await op.request(12, action, data)
            except ValueError as exc:
                check("rejected" in str(exc) and op.state.next == 1, "invalid action")
            else:
                raise ValueError("accepted invalid device command")
        failed = await touch.operate(op, "probe", [0, 0])
        check(failed["error"] == 3 and not failed["ready"], "absent PCI device")
        peer.drop = True
        started = await touch.operate(op, "ps2", [])
        check(started["mode"] == 3, f"no PS/2 acknowledgements {started}")
        check(op.retries == 1 and started["bytes"] == 2, "duplicate action")
        radio.monitor.execute(
            "input-send-event",
            events=[
                {"type": "rel", "data": {"axis": "x", "value": 23}},
                {"type": "rel", "data": {"axis": "y", "value": -9}},
                {"type": "btn", "data": {"button": "left", "down": True}},
            ],
        )
        await asyncio.sleep(0.08)
        moved = await touch.sample(op)
        check(
            (moved["x"], moved["y"], moved["buttons"]) == (151, 55, 1),
            f"motion {moved}",
        )
        check(
            panel(capture())[1](151, 186 + 55) == bytes.fromhex("60e6ad"),
            "button color",
        )
        press("shift", "a")
        await asyncio.sleep(0.05)
        check(panel(capture())[0](268, 186, 1) == "A", "typing")
        press("esc")
        check((await touch.sample(op))["mode"] == 0, "Esc did not pause")
        press("ctrl", "alt", "delete")
        radio.wait(lambda: radio.advertising, 5)
        peer.connect()
        first = next(ble.fragments(ble.encode(key, op.state.next, 12, 1)))
        check(
            radio.att(b"\x12\x09\0" + first) == bytes.fromhex("01 12 0900 03"),
            "local only",
        )
        return {
            "accel": accel,
            "source": source,
            "before": before,
            "moved": moved,
            "absent_pci_error": failed["error"],
            "retries": op.retries,
            "typing": True,
            "escape_stopped": True,
            "local_takeover": True,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", default="tcg", choices=("tcg", "kvm"))
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(exercise(args.accel, build_x86.verified_image(touch=True))),
            indent=2,
        )
    )
