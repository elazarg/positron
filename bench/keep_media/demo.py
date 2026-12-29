"""Work on a disposable USB volume across a guest restart or a simulated power cut."""

import argparse

from bench.keep_media.build import build
from bench.keep_media.fixture import fixture, guest
from bench.keep_media.witness import AVAIL, COUNT, visible
from bench.portable_boot.observe import wait


def demo(accel, session=False):
    image, empty, _ = build()
    print("Disposable VM. Use invented text. Closing the demo erases the workspace.")
    with fixture(empty) as backend:
        with guest(image, accel, backend, window=True, wired=True) as vm:
            visible(vm, AVAIL, report=COUNT, timeout=25)
            print("Type sun in QEMU. Press F2, F3 and F6. Add rise. Press F6 and F4.")
            if session:
                print(
                    "F10 opens the power menu. Esc cancels. R restarts. P ends the demo.",
                    flush=True,
                )
                vm.wait_for_exit()
                return
            print("Make one more edit without F4. Leave the window open.")
            input("Press Enter in this terminal to cut power and boot a new VM. ")
        with guest(image, accel, backend, window=True, wired=True) as vm:
            wait(
                vm.capture, lambda s: s.says(16, s.h - 17, COUNT), "restart", timeout=25
            )
            print(
                "Check the draft and confirmed revision. F6 counts the recovered text."
            )
            input(
                "Press Enter in this terminal to close and discard both test images. "
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument(
        "--session",
        action="store_true",
        help="use the guest keyboard to restart and power off",
    )
    args = parser.parse_args()
    try:
        demo(args.accel, args.session)
    except (KeyboardInterrupt, EOFError):
        print("Trial closed.")


if __name__ == "__main__":
    main()
