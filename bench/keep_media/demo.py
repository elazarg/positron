"""Open two fresh QEMU windows with one disposable USB volume between them."""

import argparse

from bench.keep_media.build import build
from bench.keep_media.fixture import fixture, guest
from bench.keep_media.witness import AVAIL, COUNT, visible
from bench.portable_boot.observe import wait


def demo(accel):
    image, empty, _ = build()
    print("Disposable VM. Use invented text. The second exit erases the workspace.")
    with fixture(empty) as backend:
        with guest(image, accel, backend, window=True) as vm:
            visible(vm, AVAIL, report=COUNT, timeout=25)
            print("Type sun in QEMU. Press F2, F3 and F6. Add rise. Press F6 and F4.")
            print("Make one more edit without F4. Leave the window open.")
            input("Press Enter in this terminal to cut power and boot a new VM. ")
        with guest(image, accel, backend, window=True) as vm:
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
    args = parser.parse_args()
    try:
        demo(args.accel)
    except (KeyboardInterrupt, EOFError):
        print("Trial closed.")


if __name__ == "__main__":
    main()
