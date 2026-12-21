"""Observe the input trial over Bluetooth. By default read a single snapshot."""

import argparse
import asyncio
import os
import select
import sys
from contextlib import ExitStack
from pathlib import Path

from bench.input_lab.monitor import Reader, describe
from bench.input_lab.replay import parse
from harness import x86_ble as ble

from .protocol import Monitor
from .provision import controller_key, default_key


async def snapshot(monitor, reader):
    while True:
        reader.observe(await monitor.read(reader.trial))
        if reader.trial.complete():
            return reader.trial.latest


async def follow(link, root, reader, *, watch=False, action=None, control=False):
    monitor = await Monitor.open(link, root)
    # A complete authenticated page must precede any request to change a cue.
    frame = await snapshot(monitor, reader)
    if action:
        await monitor.command(frame, action)
        newer = await snapshot(monitor, reader)
        if (frame.session, frame.cue) == (newer.session, newer.cue):
            raise ValueError(
                "Action unconfirmed. Read the current trial before trying again."
            )
        frame = newer
    if not (watch or control):
        if not reader.finished:
            print(describe(parse(reader.trial.contents(), frame.cue, final=False)))
        return
    if control:
        print("Type 1–4, next, reset or quit, then Enter.", file=sys.stderr)
    while True:
        if control and select.select([sys.stdin], [], [], 0)[0]:
            line = sys.stdin.readline()
            if not line or line.strip() == "quit":
                return
            choice = line.strip()
            last = reader.trial.latest
            try:
                last.command(choice)
            except ValueError as bad:
                print(bad, file=sys.stderr)
            else:
                await monitor.command(last, choice)
                print("Requested", choice, "in the current cue.", file=sys.stderr)
        raw = await monitor.read(reader.trial)
        reader.observe(raw)
        if reader.trial.complete():
            await asyncio.sleep(0.12)


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--key-file", type=Path, default=default_key())
    ap.add_argument("--address", help="use a known POSITRON radio")
    ap.add_argument(
        "--save", type=Path, help="record private frames to a new local file"
    )
    ap.add_argument("--details", action="store_true")
    ap.add_argument(
        "--watch", action="store_true", help="continuously follow the trial"
    )
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--action", choices=["1", "2", "3", "4", "next", "reset"])
    group.add_argument(
        "--control", action="store_true", help="accept cue requests from stdin"
    )
    args = ap.parse_args()
    root = controller_key(args.key_file)
    link = ble.Bluetooth(args.address)
    with ExitStack() as resources:
        output = None
        if args.save:
            fd = os.open(args.save, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
            output = resources.enter_context(os.fdopen(fd, "wb", buffering=0))
        reader = Reader(output=output, details=args.details)
        try:
            await link.reconnect()
            await follow(
                link,
                root,
                reader,
                watch=args.watch,
                action=args.action,
                control=args.control,
            )
        finally:
            await link.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, EOFError) as exc:
        raise SystemExit(str(exc)) from exc
