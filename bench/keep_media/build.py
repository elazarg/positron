"""Build one disposable EFI image and pair it to one USB fixture in memory."""

import subprocess
from hashlib import sha256
from secrets import token_bytes

from tools import build_x86, kloc, portable, x86_media

VERSION = "USB VM"
GRAPHICS = "gate/x86/portable/graphics.c"
VOLUME = 1 << 20


def sources(identity, direct=True):
    if len(identity) != 16 or not any(identity):
        raise ValueError("Expected a fresh 16-byte fixture ID")
    names = (
        "gate/x86/boot.h",
        "gate/x86/draw.h",
        "gate/x86/portable/efi.h",
        "gate/x86/portable/driver.h",
        "gate/x86/portable/platform.h",
        "gate/x86/portable/bus.c",
        "gate/x86/portable/checksum.c",
        GRAPHICS,
        "worlds/portable/desktop.c",
        "worlds/portable/desktop.h",
        "worlds/portable/keep.c",
        "worlds/portable/keep.h",
        "bench/keep_media/device.c",
        "bench/keep_media/transport.h",
        "bench/keep_media/journal.c",
        "bench/keep_media/journal.h",
        "bench/keep_media/finish.h",
        "bench/keep_media/session.c",
        "bench/keep_media/worker/worker.c",
        "bench/keep_media/worker/worker.h",
    )
    files = {name: (build_x86.ROOT / name).read_bytes() for name in names}
    values = ",".join(str(b) for b in identity)
    files["fixture.c"] = f"const unsigned char trial_id[16] = {{{values}}};\n".encode()
    files["fixture.c"] += f"const unsigned direct_usb = {int(direct)};\n".encode()
    return files


def build(*, direct=True):
    identity = token_bytes(16)
    files = sources(identity, direct)
    lines = sum(kloc.native_lines(files.items()).values())
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"Removable workspace exceeds budget at {lines} lines")
    app = portable._compile(
        files,
        version=VERSION + (" / DIRECT" if direct else " / UEFI"),
        entry="media_main",
        included=(GRAPHICS,),
    )
    metadata = {
        "compiler": subprocess.check_output(
            [build_x86.compiler(), "--version"], text=True
        ).splitlines()[0],
        "linker": subprocess.check_output(
            [*build_x86.linker(), "--version"], text=True
        ).strip(),
        "volume_id": identity.hex(),
        "efi_bytes": len(app),
        "efi_sha256": sha256(app).hexdigest(),
        "lines": lines,
        "sources": {n: sha256(b).hexdigest() for n, b in files.items()},
    }
    return x86_media.build(app), (b"USBNOTE1" + identity).ljust(VOLUME, b"\0"), metadata
