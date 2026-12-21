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


class Radio(ble.Bluetooth):
    """Wait for this observer to advertise again after an interrupted read."""

    connected_once = False

    async def _connect(self, client, scanner):
        if self.connected_once:
            # The host can still have a cached device while the other end
            # is tearing down a lost connection. Wait for a fresh sighting.
            found = await scanner.find_device_by_filter(
                lambda dev, ad: (
                    dev.address == self.address and ble.SERVICE in ad.service_uuids
                ),
                service_uuids=[ble.SERVICE],
                timeout=8,
            )
            if found is None:
                raise ConnectionError("Observer has not resumed advertising")
        await super()._connect(client, scanner)
        self.connected_once = True


class Observer:
    """Recover telemetry across radio drops. Never send a cue twice."""

    def __init__(self, link, root, reconnects):
        self.link = link
        self.root = root
        self.remaining = reconnects
        self.monitor = None
        self.reopen = False

    def lost(self, exc):
        self.monitor = None
        self.reopen = True
        if not self.remaining:
            raise exc
        self.remaining -= 1
        print("Link interrupted. Reconnecting to read the trial.", file=sys.stderr)

    async def connect(self):
        if self.reopen:
            await self.link.reconnect()
            self.reopen = False
        if self.monitor is None:
            self.monitor = await Monitor.open(self.link, self.root)

    async def read(self, trial=None):
        while True:
            try:
                await self.connect()
                return await self.monitor.read(trial)
            except (ConnectionError, TimeoutError, EOFError) as exc:
                self.lost(exc)

    async def collect(self, reader):
        reader.observe(await self.read(reader.trial))

    async def command(self, frame, choice):
        try:
            await self.monitor.command(frame, choice)
        except (ConnectionError, TimeoutError, EOFError) as exc:
            print("Cue delivery unknown. No automatic repeat.", file=sys.stderr)
            self.lost(exc)
            return False
        return True


async def snapshot(monitor, reader):
    while True:
        reader.observe(await monitor.read(reader.trial))
        if reader.trial.complete():
            return reader.trial.latest


async def follow(
    link,
    root,
    reader,
    *,
    watch=False,
    action=None,
    control=False,
    reconnects=0,
    observer=Observer,
):
    monitor = observer(link, root, reconnects)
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
                if await monitor.command(last, choice):
                    print("Requested", choice, "in the current cue.", file=sys.stderr)
        await monitor.collect(reader)
        if reader.trial.complete():
            await asyncio.sleep(0.12)


def options(ap, *, continuous=False):
    ap.add_argument("--key-file", type=Path, default=default_key())
    ap.add_argument("--address", help="use a known POSITRON radio")
    ap.add_argument(
        "--save", type=Path, help="record private frames to a new local file"
    )
    ap.add_argument("--details", action="store_true")
    ap.add_argument(
        "--reconnects",
        type=int,
        default=3,
        help="total reconnect attempts for interrupted reads (default 3)",
    )
    group = ap.add_mutually_exclusive_group()
    if continuous:
        ap.set_defaults(watch=True, action=None)
    else:
        ap.add_argument(
            "--watch", action="store_true", help="continuously follow the trial"
        )
        group.add_argument("--action", choices=["1", "2", "3", "4", "next", "reset"])
    group.add_argument(
        "--control", action="store_true", help="accept cue requests from stdin"
    )


async def run(ap, args, observer=Observer):
    if args.reconnects < 0:
        ap.error("--reconnects must be nonnegative")
    root = controller_key(args.key_file)
    link = Radio(args.address)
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
                reconnects=args.reconnects,
                observer=observer,
            )
        finally:
            await link.close()


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    options(ap)
    await run(ap, ap.parse_args())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, EOFError) as exc:
        raise SystemExit(str(exc)) from exc
