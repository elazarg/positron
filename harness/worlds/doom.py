"""Install Doom as the interactive-v0 application cargo."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _suggest_iwad() -> str:
    """A path worth trying, if one of the usual ones is actually there."""
    from tools.doctor import IWAD_PATHS

    for candidate in IWAD_PATHS:
        expanded = os.path.expanduser(candidate)
        if os.path.isfile(expanded):
            return f"try --iwad {expanded}"
    return "sh tools/install-doom-toolchain.sh fetches Freedoom"


def _check_iwad(parser: argparse.ArgumentParser, raw: str) -> None:
    """Fail here, with the path in hand, rather than deep inside the launch.

    `--iwad "$WAD"` with `WAD` unset arrives as an empty string, which argparse
    is happy with: `required=True` only means the flag was present. The old
    behaviour was to carry the empty path all the way into the world and raise
    a FileNotFoundError from inside `InteractiveWorld.launch`, as a traceback,
    without saying what path it had tried.
    """
    if not raw:
        parser.error(
            "--iwad was given an empty path (an unset shell variable looks "
            f"exactly like this); {_suggest_iwad()}"
        )
    path = Path(raw).expanduser()
    if path.is_dir():
        parser.error(f"--iwad {raw}: that is a directory; name the .wad inside it")
    if not path.is_file():
        parser.error(f"--iwad {raw}: no such file; {_suggest_iwad()}")
    if not os.access(path, os.R_OK):
        parser.error(f"--iwad {raw}: not readable")
    from harness.wad import WadError, lump

    try:
        lump(path, "PLAYPAL")
    except WadError as exc:
        # Not fatal to the run — the machine only needs the bytes, and a WAD
        # without PLAYPAL would still boot — but it is almost always the wrong
        # file, and saying so now beats a grey screen twenty seconds later.
        print(f"warning: {exc}; presentation will fall back to grey",
              file=sys.stderr)
    except OSError as exc:
        parser.error(f"--iwad {raw}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--iwad", required=True)
    parser.add_argument("--smoke-seconds", type=float, default=None)
    parser.add_argument(
        "--display", metavar="window|FBDEV", default=None,
        help="'window' opens a desktop window; a path is a Linux fbdev device",
    )
    parser.add_argument(
        "--player", default=None, metavar="COMMAND",
        help="the program --display window feeds raw RGB to (default: ffplay)",
    )
    parser.add_argument(
        "--pixel-channel", action="store_true",
        help="map the machine's RAM so frames arrive at emulation speed "
             "instead of ~2s each through the gate",
    )
    parser.add_argument(
        "--mind", nargs="?", const="scripted", metavar="scripted",
        help="run a mind against the live world while Doom keeps playing",
    )
    parser.add_argument(
        "--mind-fault", action="store_true",
        help="break a reflex once the mind has handed one over, for it to find",
    )
    parser.add_argument("--speaker", nargs="?", const="default", metavar="ALSA_DEVICE")
    args, rest = parser.parse_known_args()
    _check_iwad(parser, args.iwad)
    if args.display and args.display != "window" and not Path(args.display).exists():
        parser.error(
            f"display device {args.display!r} does not exist; use --display "
            "window for a desktop window, omit it for ANSI output, or select "
            "an available Linux fbdev device"
        )
    if args.player and args.display != "window":
        parser.error("--player only means anything with --display window")
    if args.speaker and shutil.which("aplay") is None:
        parser.error(
            "--speaker requires the ALSA aplay utility; omit it to keep PCM "
            "capture in doom-audio.pcm"
        )
    os.environ["POSITRON_DOOM"] = "1"
    # Expanded and absolute: the launcher hands this to QEMU, which is spawned
    # with the work directory as its cwd.
    os.environ["POSITRON_IWAD"] = str(Path(args.iwad).expanduser().resolve())
    if args.smoke_seconds is not None:
        os.environ["POSITRON_DOOM_SMOKE_SECONDS"] = str(args.smoke_seconds)
    if args.display:
        os.environ["POSITRON_DOOM_DISPLAY"] = args.display
    if args.player:
        os.environ["POSITRON_DOOM_PLAYER"] = args.player
    if args.pixel_channel:
        os.environ["POSITRON_DOOM_PIXEL_CHANNEL"] = "1"
    if args.mind:
        os.environ["POSITRON_DOOM_MIND"] = args.mind
        if args.mind_fault:
            os.environ["POSITRON_DOOM_MIND_FAULT"] = "1"
    elif args.mind_fault:
        parser.error("--mind-fault needs --mind; there would be nobody to notice")
    if args.speaker:
        os.environ["POSITRON_DOOM_SPEAKER"] = args.speaker
    from harness.worlds import interactive

    return interactive.main(rest)


if __name__ == "__main__":
    raise SystemExit(main())
