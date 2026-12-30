"""Run the keyboard notebook from cold USB bytes without a controller."""

import argparse
import asyncio
import json
import secrets
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.dev_cycle import preview, startup
from bench.keep_file import build as base
from bench.keep_file.trial import Trial, digest
from bench.portable_boot import drivers
from harness.x86_boot import OVMF
from tools import portable, touch_media

from . import build, controls, trial


def prepare(kit, identity):
    files, bank, fw = kit
    entry, normal = startup.profile(files)
    normal["drivers"] = {
        label: {"sha256": digest(entry[name]), "bytes": len(entry[name])}
        for label, name in (("mouse", portable.MOUSE), ("pack", portable.NATIVE))
    }
    arena = build.bank(bank)
    binding = sha256(arena[:512]).digest()
    note = base.empty(identity, binding)
    chooser, manifest = build.bundle(
        identity, entry[touch_media.BOOT], sha256(arena).digest()
    )
    entry[touch_media.BOOT] = chooser
    raw, at = preview.disk(entry, arena, fw, secrets.token_bytes(16), notebook=note)
    return raw, at, chooser, dict(manifest, startup=normal)


async def run(out, accelerators):
    identity = secrets.token_bytes(16)
    runs = []
    checks = []
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        raw, at, launcher, manifest = prepare(kit, identity)
        for accel in accelerators:
            folder = out / accel
            folder.mkdir()
            app = Trial(accel, key, kit, images[2], launcher, identity, at, folder)
            rows, final = trial.chain(app, raw)
            runs.extend(rows)
            print(accel, "cut", flush=True)
            checks.append(controls.cut(app, raw))
            for case in ("enter", "changed", "late", "notebook"):
                print(accel, case, flush=True)
                checks.append(controls.ordinary(app, raw, case))
            print(accel, "timeout", flush=True)
            checks.append(await controls.dashboard(app, final))
            print(accel, "pending", flush=True)
            checks.append(await controls.pending(app, raw))
    return {
        "build": manifest,
        "qemu": app.qemu,
        "ovmf": {
            name: digest((OVMF / f"OVMF_{name}_4M.fd").read_bytes())
            for name in ("CODE", "VARS")
        },
        "binding": app.binding.hex(),
        "update_offset": at,
        "runs": runs,
        "controls": checks,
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
