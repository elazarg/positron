"""Copy the standalone ZIP to blank FAT32 volumes without mounting a disk."""

import shutil
import struct
import subprocess
import tempfile
import zipfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from tools import portable, x86_media

SECTORS = 131072  # 64 MiB, 512-byte sectors
LAYOUTS = {"whole": 0, "mbr": 2048}
NAMES = (x86_media.PATH, portable.MOUSE, "START-HERE.txt")


def contents(archive, expected, mouse):
    if archive != portable.archive(expected, mouse):
        raise ValueError(
            "Kit differs from this build. Run ./positron build --platform portable"
        )
    with zipfile.ZipFile(BytesIO(archive)) as kit:
        if tuple(kit.namelist()) != NAMES:
            raise ValueError("Unexpected USB kit layout")
        return {name: kit.read(name) for name in NAMES}


def read():
    path = portable.OUT / portable.ARCHIVE
    if not path.is_file():
        raise ValueError("Missing kit. Run ./positron build --platform portable")
    archive = path.read_bytes()
    built, info = portable.bundle()
    files = contents(archive, built[x86_media.PATH], built[portable.MOUSE])
    return files, {
        "version": info["version"],
        "efi_sha256": info["efi_sha256"],
        "kit": {
            "name": path.name,
            "bytes": len(archive),
            "sha256": sha256(archive).hexdigest(),
        },
        "files": list(files),
    }


def volume(files, layout):
    """Use mtools on an ordinary temporary file. Never accept a target path."""
    if not all(shutil.which(name) for name in ("mformat", "mcopy", "mtype")):
        raise ValueError("Install mtools for the USB kit test")
    first = LAYOUTS[layout]
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        for name in NAMES:
            path = tmp / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[name])
        disk = tmp / "copy.img"
        with disk.open("xb") as f:
            f.truncate(SECTORS * 512)
            if first:
                # One FAT32 LBA partition. CHS geometry is 255 heads, 63 sectors.
                f.seek(446)
                f.write(bytes([0, 32, 33, 0, 0x0C, 40, 32, 8]))
                f.write(struct.pack("<II", first, SECTORS - first))
                f.seek(510)
                f.write(b"\x55\xaa")
        target = ["-i", f"{disk}@@{first * 512}"]
        subprocess.run(
            [
                "mformat",
                *target,
                "-F",
                "-v",
                "POSITRON",
                "-H",
                str(first),
                "-T",
                str(SECTORS - first),
                "::",
            ],
            check=True,
        )
        subprocess.run(
            ["mcopy", *target, "-s", tmp / "EFI", tmp / "START-HERE.txt", "::/"],
            check=True,
        )
        for name in NAMES:
            data = subprocess.check_output(["mtype", *target, "::/" + name])
            if data != files[name]:
                raise ValueError(f"FAT32 readback differs for {name}")
        image = disk.read_bytes()
        boot = image[first * 512 : first * 512 + 512]
        if (
            len(image) != SECTORS * 512
            or boot[82:90] != b"FAT32   "
            or int.from_bytes(boot[28:32], "little") != first
        ):
            raise ValueError("Unexpected FAT32 geometry")
        return image
