"""Provision one new pairing secret on a Linux operator and its removable FAT stick."""

import argparse
import hmac
import os
import secrets
import subprocess
from pathlib import Path

from harness.x86_ble import audio_path, private_key
from tools import build_x86, x86_media


def check_volume(volume):
    device, fs = subprocess.check_output(
        ["findmnt", "-nro", "SOURCE,FSTYPE", "--mountpoint", volume], text=True
    ).split()
    if fs != "vfat" or subprocess.check_output(["lsblk", "-nro", "RM", device]).strip() != b"1":
        raise ValueError("Expected a mounted removable FAT volume")
    loader = x86_media._read_loader(build_x86.verified_image(ble=True))
    with (volume / x86_media.PATH).open("rb") as stream:
        if stream.read(len(loader) + 1) != loader:
            raise ValueError("USB loader differs from the verified x86-ble build")
    return volume.stat().st_dev


def write_new(path, key):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(key)
        stream.flush()
        os.fsync(stream.fileno())


def provision(volume, local):
    device = check_volume(volume)
    target = volume / "EFI/POSITRON/AUDIO.KEY"
    if not target.parent.is_dir() or os.path.lexists(target) or os.path.lexists(local):
        raise ValueError("Expected a prepared stick and two unused key paths")
    local.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if local.parent.stat().st_dev == device:
        raise ValueError("Keep the operator key on a separate filesystem")
    key = secrets.token_bytes(16)
    write_new(local, key)
    if not hmac.compare_digest(private_key(local), key):
        raise OSError("Operator key readback failed")
    write_new(target, key)
    if not hmac.compare_digest(target.read_bytes(), key):
        raise OSError("USB key readback failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume", type=Path, help="mounted POSITRON USB volume")
    parser.add_argument("--local", type=Path, default=audio_path(), help="new private key path")
    args = parser.parse_args()
    try:
        provision(args.volume.resolve(strict=True), args.local)
        print("Verified both copies. Keep the USB private and eject before removal.")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Pairing failed. Check both paths for incomplete files. {exc}\n")
