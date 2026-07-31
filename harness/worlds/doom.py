"""Install Doom as the interactive-v0 application cargo."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--iwad", required=True)
    parser.add_argument("--smoke-seconds", type=float, default=None)
    parser.add_argument("--display", metavar="FBDEV", default=None)
    parser.add_argument("--speaker", nargs="?", const="default", metavar="ALSA_DEVICE")
    args, rest = parser.parse_known_args()
    if args.display and not Path(args.display).exists():
        parser.error(
            f"display device {args.display!r} does not exist; omit --display "
            "for ANSI output or select an available Linux fbdev device"
        )
    if args.speaker and shutil.which("aplay") is None:
        parser.error(
            "--speaker requires the ALSA aplay utility; omit it to keep PCM "
            "capture in doom-audio.pcm"
        )
    os.environ["POSITRON_DOOM"] = "1"
    os.environ["POSITRON_IWAD"] = args.iwad
    if args.smoke_seconds is not None:
        os.environ["POSITRON_DOOM_SMOKE_SECONDS"] = str(args.smoke_seconds)
    if args.display:
        os.environ["POSITRON_DOOM_DISPLAY"] = args.display
    if args.speaker:
        os.environ["POSITRON_DOOM_SPEAKER"] = args.speaker
    from harness.worlds import interactive

    return interactive.main(rest)


if __name__ == "__main__":
    raise SystemExit(main())
