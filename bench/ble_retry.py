"""Inject xHCI bulk IN errors while the simulated Intel controller loads."""

import argparse
import asyncio
import json
import select
import time
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, check_hidden, panel
from harness import x86_ble as ble
from tools import build_x86, x86_ble_kit, x86_media


def trial(accel, image, schedule, *, recovered):
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
    with boot(accel, image, 16, files) as (radio, capture, press):
        radio.receive_errors.extend(schedule)
        end = time.monotonic() + 50
        while not radio.advertising:
            if time.monotonic() >= end:
                raise TimeoutError("No controller progress")
            if select.select([radio.sock], [], [], 0.15)[0]:
                radio.handle()
            elif panel(capture())[0](402, 58, 8) == "00200504":
                break
        check(not radio.receive_errors, f"Stopped at {radio.fragments}, pending {list(radio.receive_errors)}")
        check(radio.advertising == recovered, "Unexpected radio state")
        result = dict(faults_at_fragment=schedule, fragments=radio.fragments)
        if recovered:
            check(radio.ddc == files["BT16.DDC"], "Incomplete configuration")
            peer = Peer(radio)
            peer.connect()
            key = bytes.fromhex(panel(capture())[0](0, 134, 32))
            state = asyncio.run(ble.Operator(peer, key).request())
            check_hidden(capture())
            check(state.next == 1, "Failed status")
            result["status_authenticated"] = True
        else:
            press("shift", "a")
            check(panel(capture())[0](268, 186, 1) == "A", "Local keyboard unavailable")
            result.update(error="00200504", local_typing=True)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument("--baseline", action="store_true", help="expect failure at the first error")
    args = parser.parse_args()
    image = build_x86.verified_image(ble=True)
    cases = [([1], False)] if args.baseline else [
        ([1, 1, 1, 255, 256, 2729], True),
        ([1, 1, 1, 1], False),
    ]
    print(json.dumps(dict(
        accel=args.accel, physical=False, efi_sha256=sha256(x86_media._read_loader(image)).hexdigest(),
        revision=16, trials=[trial(args.accel, image, seq, recovered=ok) for seq, ok in cases],
    ), indent=2))
