"""Compare two USB cache policies and boot just the surviving bytes."""

import argparse
import asyncio
import json
import secrets
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.dev_cycle import dwell
from bench.portable_boot import drivers
from harness.x86_boot import OVMF

from . import build, trial


async def run(out, accelerators):
    identity = secrets.token_bytes(16)
    image, manifest = build.bundle(identity)
    runs, controls = [], []
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        binding = sha256(kit[1][:512]).digest()
        blank = build.empty(identity, binding)
        raw, at, _, _ = dwell.one_shot(key, kit, image, notebook=blank)
        for accel in accelerators:
            folder = out / accel
            folder.mkdir()
            app = trial.Trial(accel, key, kit, images[2], image, identity, at, folder)
            for wt in False, True:
                print(accel, "cut", wt, flush=True)
                row, durable = app.cut(raw, writethrough=wt)
                print(
                    accel,
                    row["cache"],
                    "lost",
                    row["lost_bytes"],
                    "pending",
                    row["trial_pending"],
                    flush=True,
                )
                cold = await app.reopen(durable, row)
                print(
                    accel,
                    "reopened",
                    cold["recovered"],
                    "dashboard",
                    cold["returned_sequence"],
                    flush=True,
                )
                runs.append({"accelerator": accel, "cut": row, "next_boot": cold})
            for case in (
                "missing",
                "short",
                "identity",
                "selector",
                "footer",
                "reserved",
                "revision",
                "torn",
            ):
                print(accel, "refuse", case, flush=True)
                controls.append({"accelerator": accel, **await app.reject(raw, case)})
    return {
        "qemu": app.qemu,
        "controls": controls,
        "build": manifest,
        "binding": binding.hex(),
        "update_offset": at,
        "ovmf": {
            name: trial.digest((OVMF / f"OVMF_{name}_4M.fd").read_bytes())
            for name in ("CODE", "VARS")
        },
        "runs": runs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    accelerators = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    data = asyncio.run(run(args.out, accelerators))
    (args.out / "trial.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
