"""Refresh or verify a provisioned, dedicated POSITRON USB mount on Linux."""

import argparse
import json
import mmap
import os
import shutil
import stat
import subprocess
import tempfile
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path

from harness import ble_art, x86_ble, x86_touch
from tools import (
    build_x86,
    live_x86,
    touch_desktop,
    usb_programs,
    x86_ble_kit,
    x86_media,
)

SUPPORT = "EFI/POSITRON"
PRIVATE = f"{SUPPORT}/AUDIO.KEY"
PUBLIC = f"{SUPPORT}/UPDATE.PUB"
BOOT = x86_media.PATH
# Files left by the documented self-test, numeric operator and BLE installers.
LEGACY = (
    "SELFTEST.EFI",
    "LINK1.EFI",
    "LINK2.EFI",
    "BLE1.EFI",
    "BLE2.EFI",
    "BLE3.EFI",
    "BLE4.EFI",
    "TOUCH1.EFI",
    "WIFI.UC",
    "WIFI.PNV",
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def mounted(root):
    """Match the mount itself, never a parent filesystem or a fixed disk."""
    info = json.loads(
        subprocess.check_output(
            [
                "findmnt",
                "--json",
                "--output",
                "SOURCE,FSTYPE,LABEL,VFS-OPTIONS",
                "--mountpoint",
                root,
            ]
        )
    )["filesystems"]
    check(
        len(info) == 1
        and info[0]["fstype"] == "vfat"
        and info[0]["label"] == "POSITRON",
        "Expected the POSITRON FAT volume",
    )
    devices = json.loads(
        subprocess.check_output(
            [
                "lsblk",
                "--json",
                "--inverse",
                "--output",
                "NAME,TYPE,TRAN,RM",
                info[0]["source"],
            ]
        )
    )["blockdevices"]
    disks = devices[0].get("children", []) if len(devices) == 1 else []
    check(
        len(disks) == 1
        and devices[0]["type"] == "part"
        and disks[0]["type"] == "disk"
        and disks[0]["rm"]
        and disks[0]["tran"] == "usb",
        "Expected a removable USB partition",
    )
    return "ro" in info[0]["vfs-options"].split(",")


def public_files():
    """The pairing root is never part of the build, checksums or guest files."""
    record = json.loads(usb_programs.DESKTOP_MANIFEST.read_text())
    build = touch_desktop.OUTPUT
    loader = (build / BOOT).read_bytes()
    check(
        json.loads((build / "manifest.json").read_text()) == record
        and sha256(loader).hexdigest() == record["efi_sha256"],
        "Rebuild the reviewed preloaded EFI",
    )
    files = {
        BOOT: loader,
        PUBLIC: live_x86.public(x86_touch.key_path()),
        f"{SUPPORT}/{ble_art.NAME}": ble_art.encode(ble_art.theme()),
        "START-HERE.txt": (build_x86.SOURCE / "touch/START-HERE.txt").read_bytes(),
    }
    files.update(
        {
            f"{SUPPORT}/{name}": data
            for name, data in x86_ble_kit.inputs(Path("/lib/firmware/intel")).items()
        }
    )
    files["SHA256SUMS"] = "".join(
        f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    return files


def obsolete(root):
    for name in LEGACY:
        path = root / SUPPORT / name
        if path.is_file():
            yield path
    kit = root / "POSITRON"
    if kit.is_dir():
        # Limit cleanup to the packaged operator and its companion files.
        for name in (
            "operator.pyz",
            "operator.html",
            "relay.py",
            "START-HERE.txt",
            "SHA256SUMS",
            "runtime",
            "BLE",
        ):
            path = kit / name
            if path.exists():
                yield path


def readback(path):
    """Request direct file I/O on Linux. Never retry a failed read buffered."""
    check(hasattr(os, "O_DIRECT"), "Direct readback requires Linux")
    flags = os.O_RDONLY | os.O_DIRECT | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            check(stat.S_ISREG(info.st_mode), "Expected a regular USB file")
            data = bytearray()
            # O_DIRECT needs aligned addresses, lengths and offsets. Request a
            # full buffer even for an EFI or guide ending partway into a block.
            with mmap.mmap(-1, 1 << 20) as block:
                while len(data) < info.st_size:
                    expected = min(len(block), info.st_size - len(data))
                    count = os.readv(fd, [block])
                    check(count == expected, "Short or changing USB file")
                    data.extend(block[:count])
            check(os.fstat(fd).st_size == len(data), "USB file size changed")
            return bytes(data)
        finally:
            os.close(fd)
    except OSError as exc:
        raise OSError(f"Direct readback failed for {path.name}: {exc}") from exc


def provisioned(root, files):
    check(readback(root / PUBLIC) == files[PUBLIC], "Unexpected update public key")
    check(
        compare_digest(
            readback(root / PRIVATE), x86_ble.private_key(x86_ble.audio_path())
        ),
        "Pairing file differs from the controller",
    )


def previous_receivers():
    return {
        json.loads(path.read_text())["efi_sha256"]
        for path in usb_programs.CATALOGS.values()
        if path != usb_programs.DESKTOP_MANIFEST
    } | {
        json.loads((usb_programs.MANIFEST.parent / name).read_text())["build"][
            "efi_sha256"
        ]
        for name in ("dashboard-boot.json", "dashboard-candidate.json")
    }


def preflight(root, files):
    provisioned(root, files)
    installed = readback(root / BOOT)
    check(
        installed == files[BOOT]
        or sha256(installed).hexdigest() in previous_receivers(),
        "Unknown installed receiver",
    )


def replace(path, data):
    if path.is_file() and readback(path) == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        staged = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            check(readback(staged) == data, "Staged copy differs")
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def verify(root, files):
    provisioned(root, files)
    for name, data in files.items():
        check(readback(root / name) == data, f"Unexpected contents of {name}")
    check(not list(obsolete(root)), "Obsolete operator files remain")
    loaders = [p for p in (root / "EFI").rglob("*") if p.suffix.lower() == ".efi"]
    check(
        len(loaders) == 1 and loaders[0].samefile(root / BOOT),
        "Expected one boot image",
    )
    return {
        "efi_sha256": sha256(files[BOOT]).hexdigest(),
        "efi_bytes": len(files[BOOT]),
        "efi_files": len(loaders),
        "public_files": len(files),
        "provisioning_matched": True,
        "legacy_files_removed": True,
    }


def install(root, files):
    preflight(root, files)
    for name, data in files.items():
        if name not in (BOOT, PUBLIC):
            replace(root / name, data)
    # Keep the old default in place until the new file has been read back.
    replace(root / BOOT, files[BOOT])
    check(readback(root / BOOT) == files[BOOT], "Installed EFI differs")
    for old in obsolete(root):
        if old.is_dir():
            shutil.rmtree(old)
        else:
            old.unlink()
    kit = root / "POSITRON"
    if kit.is_dir() and not any(kit.iterdir()):
        kit.rmdir()
    return verify(root, files)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--install",
        type=Path,
        help="replace the default EFI and remove earlier operator kits",
    )
    action.add_argument("--verify", type=Path, help="read back the installed files")
    args = p.parse_args()
    root = (args.install or args.verify).resolve(strict=True)
    readonly = mounted(root)
    files = public_files()
    if args.install:
        check(not readonly, "Read-only mount")
        report = install(root, files)
        subprocess.run(["sync", "-f", root], check=True)
    else:
        report = verify(root, files)
    print(json.dumps({"read_only": readonly, **report}, indent=2))


if __name__ == "__main__":
    main()
