"""Run the disposable one-stick notebook with keyboard restart in a QEMU window."""

import argparse
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.boot_cycle import stall
from bench.keep_file.local.runner import prepare
from bench.keep_file.local.trial import BOARD
from bench.keep_media.fixture import fixture
from bench.portable_boot import drivers
from bench.portable_boot.guest import guest
from tools import x86_media

from . import build


def demo(accel, refuse_once=False, usb_once=False):
    print(
        "Building a disposable notebook. Closing QEMU erases it. Use invented text.",
        flush=True,
    )
    with TemporaryDirectory() as tmp:
        _, kit = drivers.synthetic(Path(tmp) / "guest.pem")
        raw, _, chooser, _ = prepare(kit, secrets.token_bytes(16), build.bundle)
        internal = stall.inert_trial(Path(tmp)) if usb_once else chooser
        with fixture(raw) as backend:
            if refuse_once:
                backend.disk.arm([{"op": "flush", "index": 0, "action": "error"}])
                print("The first sync will fail. Press F5 when offered to retry it.")
            print("Press N within five seconds of the menu. Type sun, then F2 and F3.")
            print("Wait for USB sync checked. Add rise and press F4.")
            if usb_once:
                print("USB was chosen once. F10 omits restart. R returns to the draft.")
            else:
                print("After the sync, F10 then R restarts. Press N again at boot.")
            print("F10 then P ends the demo.", flush=True)
            with guest(
                raw,
                accel,
                1280,
                720,
                keyboard="usb",
                board=BOARD,
                internal=x86_media.build(internal),
                backend=backend,
                window=True,
                allow_reset=True,
                usb_once=usb_once,
            ) as vm:
                vm.wait_for_exit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument(
        "--refuse-once", action="store_true", help="refuse the first USB sync to try F5"
    )
    parser.add_argument(
        "--usb-once",
        action="store_true",
        help="choose USB once and leave the simulated internal drive first",
    )
    args = parser.parse_args()
    try:
        demo(args.accel, args.refuse_once, args.usb_once)
    except KeyboardInterrupt:
        print("Trial closed.")


if __name__ == "__main__":
    main()
