"""Build the independent portable workspace. No device, provisioning or radio files."""

import json
import subprocess
import tempfile
import zipfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from tools import build_x86 as build
from tools import kloc, x86_media

VERSION = "v0.13.5"
OUT = build.OUTPUT / "portable"
CORE = build.ROOT / "worlds/portable"
ADAPTER = build.SOURCE / "portable"
ARCHIVE = f"positron-portable-{VERSION}.zip"


def inputs(*, laptops=False):
    units = [
        CORE / "desktop.h",
        CORE / "desktop.c",
        build.SOURCE / "boot.h",
        build.SOURCE / "draw.h",
    ]
    units += [
        ADAPTER / name
        for name in (
            "platform.h",
            "efi.h",
            "main.c",
            "discover.c",
            "graphics.c",
            "text.c",
            "mouse.c",
        )
    ]
    if laptops:
        units.append(build.SOURCE / "touch/boot/profiles.c")
    return {p.relative_to(build.ROOT).as_posix(): p.read_bytes() for p in units}


def line_count(*, laptops=False):
    return sum(kloc.native_lines(inputs(laptops=laptops).items()).values())


def assemble(*, laptops=False):
    files = inputs(laptops=laptops)
    counts = kloc.native_lines(files.items())
    if sum(counts.values()) > kloc.BUDGETS["stage1"]:
        raise ValueError("Portable image exceeds the stage I budget")
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        # Compile only the declared snapshot. Accidental dependencies on
        # laptop headers or cached files must fail even in a full checkout.
        for name, data in files.items():
            dest = tmp / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        objects = []
        for name in files:
            if not name.endswith(".c"):
                continue
            obj = Path(name).stem + ".obj"
            objects.append(obj)
            subprocess.run(
                [
                    build.compiler(),
                    *build.FLAGS,
                    "-Oz",
                    "-I",
                    CORE.relative_to(build.ROOT),
                    "-I",
                    ADAPTER.relative_to(build.ROOT),
                    f'-DPORTABLE_VERSION="{VERSION.upper()}"',
                    *(["-DWITH_LAPTOPS"] if laptops else []),
                    "-c",
                    name,
                    "-o",
                    obj,
                ],
                cwd=tmp,
                check=True,
            )
        subprocess.run(
            [
                *build.linker(),
                "/subsystem:efi_application",
                "/entry:efi_main",
                "/nodefaultlib",
                "/machine:x64",
                "/timestamp:0",
                "/out:portable.efi",
                *objects,
            ],
            cwd=tmp,
            check=True,
        )
        app = (tmp / "portable.efi").read_bytes()
    x86_media._check_loader(app)
    if files != inputs(laptops=laptops):
        raise ValueError("Portable inputs changed during the build")
    return app, {
        "version": VERSION,
        "laptop_handoff": laptops,
        "inputs": {name: sha256(data).hexdigest() for name, data in files.items()},
        "lines": sum(counts.values()),
        "efi_bytes": len(app),
        "efi_sha256": sha256(app).hexdigest(),
    }


def archive(app):
    """A reproducible copy-to-FAT32 kit. Only the workspace and its guide."""
    content = {
        x86_media.PATH: app,
        "START-HERE.txt": (CORE / "START-HERE.txt").read_bytes(),
    }
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as kit:
        for name, data in content.items():
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            kit.writestr(entry, data)
    with zipfile.ZipFile(buffer) as kit:
        if {p: kit.read(p) for p in kit.namelist()} != content:
            raise ValueError("USB kit contents changed")
    return buffer.getvalue()


def distribution():
    app, record = assemble()
    image = x86_media.build(app)
    record["media"] = x86_media.verify(image)
    if record["media"]["efi_sha256"] != record["efi_sha256"]:
        raise ValueError("Removable image readback differs")
    kit = archive(app)
    record["kit"] = {
        "name": ARCHIVE,
        "bytes": len(kit),
        "sha256": sha256(kit).hexdigest(),
    }
    return app, image, kit, record


def main():
    app, image, kit, record = distribution()
    dest = OUT / x86_media.PATH
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        for path, data in (
            (dest, app),
            (OUT / ARCHIVE, kit),
            (OUT / "positron.img", image),
            (OUT / "manifest.json", (json.dumps(record, indent=2) + "\n").encode()),
        ):
            staging = Path(directory) / path.name
            staging.write_bytes(data)
            staging.replace(path)
    print(
        f"POSITRON portable {VERSION}   {record['lines']} lines   {len(app)} EFI bytes"
    )
    print(OUT / ARCHIVE)
    print(OUT / "positron.img")
    print(dest)


if __name__ == "__main__":
    main()
