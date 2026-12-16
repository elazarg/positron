"""Prepare a new directory for a spare removable FAT volume. No device I/O."""

from __future__ import annotations

import argparse
import json
import subprocess
from hashlib import sha256
from pathlib import Path

from harness import ble_art
from tools import build_x86, x86_media

FILES = {
    "BT0.SFI": (
        "ibt-17-0-1.sfi",
        "43f033a45d3e594ca135eba95774d7e15ab7f5f868eecc20e14724cb9200a4cd",
    ),
    "BT0.DDC": (
        "ibt-17-0-1.ddc",
        "a251dac7382530032a8e74460edc5e22212437f70c5f57be101fb19e637aa5a8",
    ),
    "BT16.SFI": (
        "ibt-17-16-1.sfi",
        "a0604a0685a322e0ab2c3bd019bf862498c7b2b440ca6f515e0c8d7f849ac517",
    ),
    "BT16.DDC": (
        "ibt-17-16-1.ddc",
        "fe272982577efdc289cfe3e8bedafca607c0b7d6c9df1aab1880e22ef930d077",
    ),
    "BTAX.SFI": (
        "ibt-0180-0041.sfi",
        "205f22d76408283bad6d26e1fe21cc30cdb0c331b41de1e6d093c9ea2401feaa",
    ),
    "BTAX.DDC": (
        "ibt-0180-0041.ddc",
        "fe272982577efdc289cfe3e8bedafca607c0b7d6c9df1aab1880e22ef930d077",
    ),
}


def inputs(firmware):
    result = {}
    for name, (file, digest) in FILES.items():
        path = firmware / file
        if path.is_file():
            data = path.read_bytes()
        else:
            data = subprocess.check_output(
                ["zstd", "-dc", (firmware / (file + ".zst")).resolve(strict=True)]
            )
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected Bluetooth firmware in {file}")
        result[name] = data
    return result


def stage(directory, firmware):
    image = build_x86.verified_image(ble=True)
    files = {x86_media.PATH: x86_media._read_loader(image)}
    files["EFI/POSITRON/" + ble_art.NAME] = ble_art.encode(ble_art.theme())
    files.update({"EFI/POSITRON/" + name: data for name, data in inputs(firmware).items()})
    # Keep operator files separate from the EFI payload.
    files["ble_control.py"] = (build_x86.ROOT / "harness/x86_ble.py").read_bytes()
    for name in ("sum.seed", "bars.seed", "probe.seed", "map.seed", "type.seed", "ready.seed", "screen.seed", "README.txt"):
        files[name] = (build_x86.SOURCE / "ble" / name).read_bytes()
    directory.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        out = directory / name
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as stream:
            stream.write(data)
        if out.read_bytes() != data:
            raise OSError(f"Readback failed for {name}")
    return {file: sha256(data).hexdigest() for file, data in files.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=Path("/lib/firmware/intel"))
    args = parser.parse_args()
    try:
        print(json.dumps(stage(args.directory, args.firmware), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Could not prepare the local kit. {exc}\n")
