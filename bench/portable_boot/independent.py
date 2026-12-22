"""Compare one copied kit across QEMU firmware and the Bochs text console."""

import argparse
import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from bench.portable_boot import bochs, firmware, kit, pointers
from harness.x86_boot import OVMF


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--uboot", type=Path, required=True)
    parser.add_argument("--ovmf2", type=Path, required=True)
    args = parser.parse_args()
    binary = shutil.which("bochs-bin")
    if not binary or not shutil.which("mren"):
        parser.error("Expected bochs-bin and mtools")
    rom, small = args.uboot.read_bytes(), args.ovmf2.read_bytes()
    if (
        sha256(rom).hexdigest() != firmware.UBOOT
        or sha256(small).hexdigest() != bochs.ROM
    ):
        parser.error("ROM differs from the recorded comparison")
    files, record = kit.read()
    image = kit.volume(files, "mbr")
    args.out.mkdir()
    record.update(
        mbr_sha256=sha256(image).hexdigest(),
        qemu=subprocess.check_output(
            ["qemu-system-x86_64", "-version"], text=True
        ).splitlines()[0],
        ovmf_sha256=sha256((OVMF / "OVMF_CODE_4M.fd").read_bytes()).hexdigest(),
        uboot_sha256=firmware.UBOOT,
        bochs_sha256=sha256(Path(binary).read_bytes()).hexdigest(),
        bochs_ovmf_sha256=bochs.ROM,
    )
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [
            pool.submit(
                pointers.exercise,
                image,
                accel,
                profile,
                None,
                firmware_pc=firmware.PC,
                rom=bios,
            )
            for profile in ("none", "usb-mouse", "usb-tablet")
            for bios in (None, rom)
            for accel in ("kvm", "tcg")
        ]
        record["graphics"] = [job.result() for job in jobs]
    record["text"] = [
        bochs.exercise(image, small, binary, medium, files, control=control)
        for medium in bochs.MEDIA
        for control in (False, True)
    ]
    (args.out / "runs.json").write_text(json.dumps(record, indent=2) + "\n")
    for r in record["graphics"]:
        print(
            r["accelerator"],
            r["firmware"],
            r["profile"],
            r["mouse_driver"],
            r["after"],
            r["click"],
        )
    for r in record["text"]:
        print(r["medium"], r["start"], r["draft"], r["NvVars_bytes"])


if __name__ == "__main__":
    main()
