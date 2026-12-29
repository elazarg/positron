"""Run the portable EFI locally in a disposable PC. Edits stay in RAM unless confirmed in the copy preview."""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from harness import x86_boot
from tools import portable


def firmware(work):
    for name in ("code", "vars"):
        src = x86_boot.OVMF / f"OVMF_{name.upper()}_4M.fd"
        if not src.is_file():
            raise FileNotFoundError(f"Install OVMF to provide {src}")
        shutil.copyfile(src, work / f"{name}.fd")


def command(accel, console):
    args = x86_boot._argv(accel, standalone=True)
    # The local preview needs neither QMP nor a second disk.
    i = args.index("-qmp")
    del args[i : i + 2]
    args += ["-name", f"POSITRON portable {portable.VERSION}", "-monitor", "none"]
    if console:
        i = args.index("VGA")
        args[i - 1 : i + 1] = ["-serial", "stdio"]
    else:
        i = args.index("-display")
        del args[i : i + 2]
        args[args.index("VGA")] = "VGA,xres=1280,yres=800"
        args += ["-device", "usb-mouse,bus=xhci.0"]
    return args


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="./positron world portable", description=__doc__
    )
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument(
        "--console", action="store_true", help="Use the terminal in place of graphics"
    )
    parser.add_argument(
        "--keep-in",
        type=Path,
        metavar="FOLDER",
        help="Use the Linux VM preview with one existing empty folder for a confirmed revision",
    )
    parser.add_argument(
        "--require-storage-read",
        action="store_true",
        help="With --keep-in, require an RV64-checked Linux storage read before verification",
    )
    args = parser.parse_args(argv)
    if args.require_storage_read and args.keep_in is None:
        parser.error("--require-storage-read needs --keep-in FOLDER")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        firmware(work)
        if args.keep_in is not None:
            from bench.portable_keep.preview import run

            try:
                return run(
                    work,
                    args.accel,
                    args.console,
                    args.keep_in,
                    storage_read=args.require_storage_read,
                )
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                parser.error(str(error))
            except KeyboardInterrupt:
                return 130
        _, image, _, _ = portable.distribution()
        (work / "usb.img").write_bytes(image)
        print(
            "All edits are temporary.",
            "Ctrl-C exits." if args.console else "Close the window to exit.",
            flush=True,
        )
        try:
            return subprocess.call(command(args.accel, args.console), cwd=work)
        except KeyboardInterrupt:
            return 130


if __name__ == "__main__":
    raise SystemExit(main())
