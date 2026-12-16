"""Stage the ThinkPad's two installed Intel files in a new private test directory."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess

FILES = {
    "WIFI.UC": ("iwlwifi-ma-b0-gf-a0-89.ucode",
                "f6e17dd2978f34c6c8fbbc9567cfcc65a23109962f4de67ec89c1ec5c8a26908"),
    "WIFI.PNV": ("iwlwifi-ma-b0-gf-a0.pnvm",
                 "b80bff2ba005faa4edb574d2a4713d332bbeefa5e313947771598dc86fc17ee6")
}


def inventory(config):
    """Read only the identity fields. Do not record addresses or network settings."""
    identity, class_rev, board = struct.unpack_from("<I4xI32xI", config)
    if (identity, class_rev, board) != (0x7e408086, 0x02800020, 0x00908086):
        raise ValueError("Expected the ThinkPad's Intel 7e40 revision 20, subsystem 0090")
    return dict(pci="8086:7e40", revision="20", subsystem="8086:0090", device="0000:00:14.3")


def checked_input(firmware, source, digest):
    path = firmware/source
    if path.is_file():
        data = path.read_bytes()
    else:
        data = subprocess.check_output(["zstd", "-dc", (firmware/(source+".zst")).resolve(strict=True)])
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected firmware build in {source}")
    return data


def stage(directory, firmware=Path("/lib/firmware")):
    buffers = {}
    report = {}
    for filename, (source, digest) in FILES.items():
        data = buffers[filename] = checked_input(firmware, source, digest)
        report[filename] = dict(source=source, size=len(data), sha256=digest)
    directory.mkdir(parents=True, exist_ok=False)
    for filename, data in buffers.items():
        with (directory/filename).open("xb") as out:
            out.write(data)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        with Path("/sys/bus/pci/devices/0000:00:14.3/config").open("rb") as cfg:
            info = inventory(cfg.read(64))
        print(json.dumps(dict(**info, files=stage(args.directory)), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Could not stage radio inputs. {exc}\n")
