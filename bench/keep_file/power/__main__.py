"""Power off from the keyboard on a disposable signed guest with a volatile boot disk."""

import argparse
import asyncio
import json
import secrets
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.dev_cycle import dwell
from bench.keep_file import build as base
from bench.keep_file.finish import cold_boot
from bench.keep_file.trial import Trial, digest
from bench.portable_boot import drivers
from harness.x86_boot import OVMF

from . import build
from .trial import CASES, session


async def run(out, accelerators):
    identity = secrets.token_bytes(16)
    image, manifest = build.bundle(identity)
    rows = []
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        binding = sha256(kit[1][:512]).digest()
        blank = base.empty(identity, binding)
        raw, at, _, _ = dwell.one_shot(key, kit, image, notebook=blank)
        for accel in accelerators:
            folder = out / accel
            folder.mkdir()
            app = Trial(accel, key, kit, images[2], image, identity, at, folder)
            for case in CASES:
                print(accel, case, flush=True)
                row, durable = session(app, raw, case)
                row["accelerator"] = accel
                print(" ", row["lost_bytes"], row["guest_event"], flush=True)
                if not row["trial_pending"]:
                    row["restart"] = await cold_boot(app, durable)
                rows.append(row)
    return {
        "build": manifest,
        "ovmf": {
            name: digest((OVMF / f"OVMF_{name}_4M.fd").read_bytes())
            for name in ("CODE", "VARS")
        },
        "binding": binding.hex(),
        "qemu": app.qemu,
        "update_offset": at,
        "runs": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    accels = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    data = asyncio.run(run(args.out, accels))
    (args.out / "trial.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
