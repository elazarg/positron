"""Operate only the authenticated Predator, with the dedicated SanDisk inserted."""

import argparse
import asyncio
import json

from bench.boot_cycle import physical


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predator", action="store_true", required=True)
    parser.add_argument(
        "--countdown",
        type=int,
        default=0,
        metavar="SECONDS",
        help="Show a restart countdown on the Predator (0 to 30)",
    )
    parser.add_argument(
        "action", choices=("probe", "inspect", "update", "reboot", "confirm", "cycle")
    )
    args = parser.parse_args()
    if not 0 <= args.countdown <= 30 or (
        args.countdown and args.action not in ("cycle", "reboot")
    ):
        parser.error("A countdown of up to 30 seconds applies only to cycle or reboot")
    result = asyncio.run(physical.execute(args.action, countdown=args.countdown))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
