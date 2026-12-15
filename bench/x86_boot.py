"""Cold boot the same removable image in four profiles and recheck the recorded screens."""
import argparse
import gzip
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from harness import x86_boot
from tools import build_x86

PROFILES = [(accel, standalone) for accel in ("kvm", "tcg") for standalone in (True, False)]


def record(directory):
    image = build_x86.verified_image()
    directory.mkdir(parents=True, exist_ok=False)
    (directory/"manifest.json").write_bytes((build_x86.OUTPUT/"manifest.json").read_bytes())
    records = []
    for accel, alone in PROFILES * 3:
        with TemporaryDirectory() as tmp:
            capture = Path(tmp)/"screen.ppm"
            data = x86_boot.run(image, accel=accel, standalone=alone, screenshot=capture)
            name = data["screen"]["sha256"] + ".ppm.gz"
            if not (directory/name).exists():
                (directory/name).write_bytes(gzip.compress(capture.read_bytes(), mtime=0))
        records.append(data)
        (directory/"boots.json").write_text(json.dumps(records, indent=2)+"\n")


def verify(directory):
    manifest = json.loads((directory/"manifest.json").read_text())
    records = json.loads((directory/"boots.json").read_text())
    expected = PROFILES * 3
    challenges = set()
    times = {}
    for data, (accel, alone) in zip(records, expected, strict=True):
        if (data["accel"] != accel or data["standalone"] is not alone
                or data["machine"]["readonly"] is not True or data["machine"]["network"] is not False
                or data["machine"]["media"] != "usb-storage"
                or data["ovmf"] != records[0]["ovmf"] or data["qemu"] != records[0]["qemu"]
                or not math.isfinite(data["boot_ms"]) or data["boot_ms"] <= 0
                or any(data[k] != manifest["media"][k] for k in ("image_sha256", "efi_sha256"))):
            raise ValueError("Mismatched boot profile or recording")
        value = 43
        if alone:
            if data["lines"] != [] or data["challenge"] is not None:
                raise ValueError("Unexpected controller on standalone boot")
        else:
            value = int(data["challenge"], 16)
            if not 0 < value < 2**64 or value in challenges:
                raise ValueError("Invalid or reused challenge")
            challenges.add(value)
            raw = "".join(line+"\n" for line in data["lines"]).encode("ascii")
            if len(x86_boot._trace(raw, value)) != 9:
                raise ValueError("Missing guest records")
        key = data["screen"]["sha256"]
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("Invalid frame digest")
        with gzip.open(directory/(key+".ppm.gz"), "rb") as stream:
            ppm = stream.read(32 << 20)
        if x86_boot._screen(ppm, value) != data["screen"]:
            raise ValueError("Screen does not match receipt")
        name = accel + (" standalone" if alone else " challenge")
        times.setdefault(name, []).append(data["boot_ms"])
    return dict(boots=len(records), challenges=len(challenges), milliseconds=times)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--workdir", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.workdir:
        record(args.workdir)
    print(json.dumps(verify(args.workdir or args.verify), indent=2))
