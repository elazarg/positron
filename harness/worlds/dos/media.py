"""Provision the PC's FAT16 disk from pinned media. Only called with the PC stopped."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile

from .machine import ROOT

SOURCE = ROOT / "worlds/dos"
CACHE = ROOT / "build/cache/dos"
FREEDOS = "https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.3/base/"
MEDIA = {
    "msdos400.ima": (
        "https://felsqualle.com/posts/2024/05/the-broken-source-code-for-ms-dos-4-has-been-restored/msdos400_1440.ima",
        "b5b2664c21ba7f2b4557564376c0cc47a7ae0c9c6bf0703de4660529f4f1e0b2"),
    "mtools.deb": (
        "https://archive.ubuntu.com/ubuntu/pool/main/m/mtools/mtools_4.0.49-1_amd64.deb",
        "28edc5a0eee3f74a15135ec90ae2dee79270931df1d0c6415ab736b7eed46ad3"),
    "himemx.zip": (FREEDOS + "himemx.zip", "ace5462192e2ad47a52bb118a73fdef6914043aa3c9f6cb322334d96715d77a0"),
    "ctmouse.zip": (FREEDOS + "ctmouse.zip", "a891124cd5b13e8141778fcae718f3b2667b0a49727ce92b782ab11a8c4bb63a"),
}
SECTORS = 512 * 16 * 63
OFFSET = 63 * 512


def fetch(name):
    url, expected = MEDIA[name]
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / name
    if not path.exists():
        print(f"Fetching {name} ...", flush=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            copy = Path(tmp) / name
            if shutil.which("curl"):
                # Race IPv4/IPv6. A single unreachable address on a multi-address
                # mirror can otherwise hold up a new player's first boot for minutes.
                subprocess.run(["curl", "-fsSL", "--proto", "=https", "--max-time", "45",
                                "--retry", "2", "--retry-all-errors", "--max-filesize", "8388608",
                                "-o", copy, url], check=True)
            else:
                with urllib.request.urlopen(url, timeout=10) as response:
                    copy.write_bytes(response.read(8 * 1024**2))
            if hashlib.sha256(copy.read_bytes()).hexdigest() != expected:
                raise ValueError(f"Unexpected digest for {name}")
            os.replace(copy, path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected digest for {path}")
    return path


def mtools():
    if shutil.which("mcopy"):
        return
    if platform.machine() != "x86_64" or not shutil.which("dpkg-deb"):
        raise ValueError("Install mtools to prepare the MS-DOS drive")
    archive = fetch("mtools.deb")
    tools = CACHE / "mtools"
    if not tools.exists():
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            dest = Path(tmp) / "tools"
            subprocess.run(["dpkg-deb", "-x", archive, dest], check=True)
            dest.rename(tools)
    os.environ["PATH"] = str(tools / "usr/bin") + os.pathsep + os.environ["PATH"]


def fat(image, tool, *args):
    return subprocess.check_output([tool, "-i", f"{image}@@{OFFSET}", *args],
                                   stdin=subprocess.DEVNULL)


def assemble(name, dest, *options):
    subprocess.run(["nasm", "-f", "bin", "-I", str(SOURCE) + "/", *options, "-o", dest, SOURCE / (name + ".asm")], check=True)


def create(image, stage):
    floppy = fetch("msdos400.ima")
    assemble("mbr", stage / "mbr")
    with image.open("xb") as f:
        f.truncate(SECTORS * 512)
        f.write((stage / "mbr").read_bytes().ljust(446, b"\0"))
        # Active FAT16, CHS 0/1/1 through 511/15/63.
        f.write(bytes((0x80, 1, 1, 0, 6, 15, 0x7f, 255)))
        f.write(struct.pack("<II", 63, SECTORS - 63) + bytes(48) + b"\x55\xaa")
    fat(image, "mformat", "-h", "16", "-n", "63", "-T", str(SECTORS-63), "-H", "63", "-c", "8", "::")
    with image.open("r+b") as f:
        f.seek(OFFSET)
        sector = bytearray(f.read(512))
        boot = floppy.read_bytes()[:512]
        # Keep the FAT16 BPB. Install Microsoft's bootstrap and BIOS drive number.
        sector[:11], sector[62:], sector[36] = boot[:11], boot[62:], 0x80
        f.seek(OFFSET)
        f.write(sector)
    dos = stage / "DOS"
    dos.mkdir()
    subprocess.run(["mcopy", "-sn", "-i", floppy, "::*", dos], check=True)
    # The MS-DOS loader requires these first two root entries in this order.
    for name in ("IO.SYS", "MSDOS.SYS", "COMMAND.COM", "SHARE.EXE"):
        fat(image, "mcopy", dos / name, "::/")
        (dos / name).unlink()
    fat(image, "mattrib", "+h", "+s", "+r", "::/IO.SYS", "::/MSDOS.SYS")
    for driver in ("HIMEMX", "CTMOUSE"):
        with zipfile.ZipFile(fetch(driver.lower() + ".zip")) as archive:
            (dos / (driver + ".EXE")).write_bytes(archive.read(f"BIN/{driver}.EXE"))
    shutil.copyfile(SOURCE / "MS-DOS-LICENSE.txt", dos / "LICENSE.TXT")
    fat(image, "mcopy", "-s", dos, "::/")
    fat(image, "mmd", "::/GAMES", "::/PTOOLS")
    for name in ("AUTOEXEC.BAT", "CONFIG.SYS"):
        target = stage / name
        target.write_text((SOURCE / name).read_text(), encoding="ascii", newline="\r\n")
        fat(image, "mcopy", target, "::/")
