"""Launch, inspect or end a one-use input trial on the paired Predator."""

import argparse
import asyncio
import json
from pathlib import Path

from bench.boot_cycle.physical import predator
from bench.input_radio import monitor

from . import controller, route, watch


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "start", help="Write the inactive slot and reboot into one trial"
    )
    run.add_argument(
        "--backup",
        required=True,
        type=Path,
        help="Private backup with development installation record",
    )
    commands.add_parser("status", help="Read this trial's identity and cue")
    viewer = commands.add_parser(
        "watch", help="Follow the trial, replay and live map on one observer connection"
    )
    monitor.options(viewer, continuous=True)
    commands.add_parser(
        "finish", help="Leave the current trial and verify the original dashboard"
    )
    commands.add_parser(
        "route", help="Compare the current firmware boot path with the loaded USB path"
    )
    commands.add_parser(
        "inspect", help="Verify the current USB boot and check the confirmed slots"
    )
    args = parser.parse_args()
    if args.command == "watch":
        await monitor.run(viewer, args, watch.MapObserver)
        return
    if args.command == "start":
        report = await controller.launch(args.backup)
    elif args.command == "inspect":
        async with predator() as op:
            report = await controller.inspect(op)
    elif args.command == "route":
        async with predator() as op:
            report = await route.inspect(op)
    elif args.command == "finish":
        report = await controller.finish()
    else:
        async with controller.observe() as (_, receipt):
            report = receipt.public()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
