"""Run the Bluetooth copy trial entirely on disposable machines and folders."""

import argparse
import asyncio
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.portable_boot import drivers
from bench.readback import linux, study, workshop
from tools import build_x86

from . import build, trial


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--disk", type=Path, default=build_x86.ROOT / "build")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--case", choices=(*trial.CASES, "teardown", "read-error"))
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("Choose a nonnegative outage duration")
    if args.case == "teardown" and not args.seconds:
        parser.error("A disconnect failure requires a positive pause")
    out = args.out
    out.mkdir(parents=True)
    image, manifest = build.bundle()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        key = root / "guest.pem"
        images, kit = drivers.synthetic(key)
        binary = linux.alignment(root)
        runs = []
        with workshop.workshop(root) as (fresh, info):
            for accel in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
                for case in [args.case] if args.case else trial.CASES:
                    print(accel, case, flush=True)
                    row = await trial.run(
                        accel,
                        key,
                        kit,
                        images[2],
                        image,
                        fresh,
                        binary,
                        args.disk,
                        args.seconds,
                        case,
                        out,
                    )
                    runs.append(row)
                    print(" ", row["final"], flush=True)
    report = {
        "manifest": manifest,
        "resident": info,
        "store": study.describe(args.disk),
        "requested_seconds": args.seconds,
        "runs": runs,
        "screens": {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in sorted(out.glob("*.png"))
        },
    }
    (out / "trial.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
