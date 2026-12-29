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

VERSION = "v0.13.9"
LEGACY = "v0.13.5"
LEGACY_COMMIT = "e60b056d1d1e3c1dada08628344f1021cfb6095d"
MOUSE = "EFI/BOOT/MOUSE.DRV"
NATIVE = "EFI/BOOT/NATIVE.DRV"
MOUSE_FILE = b"MOUSE   DRV"
NATIVE_FILE = b"NATIVE  DRV"
OUT = build.OUTPUT / "portable"
CORE = build.ROOT / "worlds/portable"
ADAPTER = build.SOURCE / "portable"
ARCHIVE = f"positron-portable-{VERSION}.zip"


def inputs(*, laptops=False, legacy=False):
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
    if laptops or legacy:
        # Historical signed receivers embed the old three-second handoff.
        # Rebuild those exact bytes without importing that policy into the kit.
        names = (p.relative_to(build.ROOT).as_posix() for p in units)
        try:
            return {
                name: subprocess.check_output(
                    ["git", "show", f"{LEGACY_COMMIT}:{name}"],
                    cwd=build.ROOT,
                    stderr=subprocess.PIPE,
                )
                for name in names
            }
        except (FileNotFoundError, subprocess.CalledProcessError) as exc:
            raise ValueError(
                f"Rebuilding the historical {LEGACY} handoff requires a Git checkout "
                f"with commit {LEGACY_COMMIT}. In a shallow clone run "
                f"git fetch --no-tags origin {LEGACY_COMMIT}"
            ) from exc
    units += [
        ADAPTER / name
        for name in ("bus.c", "driver.h", "media.c", "checksum.c", "hid.h")
    ]
    return {p.relative_to(build.ROOT).as_posix(): p.read_bytes() for p in units}


def _pin(name, data):
    if len(data) > 65536:
        raise ValueError("Driver exceeds the in-memory limit")
    digest = ",".join(str(n) for n in sha256(data).digest())
    return f"const struct fingerprint {name}_pin = {{{len(data)}, {{{digest}}}}};\n"


def _pins(mouse, pack):
    return (
        '#include "driver.h"\n' + _pin("mouse", mouse) + _pin("pack", pack)
    ).encode()


def _mouse_units(files):
    return {
        name: data
        for name, data in files.items()
        if (name.endswith(".h") and not name.endswith("/draw.h"))
        or name.endswith(("/bus.c", "/mouse.c"))
    }


def workspace_units(files):
    return {k: v for k, v in files.items() if not k.endswith(("/mouse.c", "/hid.h"))}


def footprint(files):
    """Count the two images, their common source and the generated data unit."""
    sizes = kloc.native_lines(files.items())
    common = _mouse_units(files)
    mouse = sum(sizes[name] for name in common)
    mouse_only = sizes["gate/x86/portable/mouse.c"] + sizes["gate/x86/portable/hid.h"]
    generated = len(kloc.strip_c(_pins(b"", b"").decode()))
    distinct = sum(sizes.values()) + generated
    return {
        "workspace": distinct - mouse_only,
        "mouse": mouse,
        "shared": mouse - mouse_only,
        "generated": generated,
        "distinct": distinct,
    }


def line_count(*, laptops=False, legacy=False):
    files = inputs(laptops=laptops, legacy=legacy)
    if legacy or laptops:
        return sum(kloc.native_lines(files.items()).values())
    return footprint(files)["distinct"]


def _compile(
    files, *, version=VERSION, laptops=False, driver=False, entry=None, included=()
):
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
            if name in included or not name.endswith(".c"):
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
                    f'-DPORTABLE_VERSION="{version.upper()}"',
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
                "/subsystem:efi_boot_service_driver"
                if driver
                else "/subsystem:efi_application",
                "/entry:" + (entry or ("mouse_main" if driver else "efi_main")),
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
    x86_media._check_loader(app, boot_driver=driver)
    return app


def bundle(*, pack=b""):
    """Use an identical workspace on every board. Only file digests vary."""
    files = inputs()
    mouse = _compile(_mouse_units(files), driver=True)
    if pack:
        x86_media._check_loader(pack)
    units = workspace_units(files)
    units["pins.c"] = _pins(mouse, pack)
    app = _compile(units)
    record = _record(files, app, False)
    record["line_counts"] = footprint(files)
    drivers = {MOUSE: mouse}
    if pack:
        drivers[NATIVE] = pack
    record["drivers"] = {
        name: {"bytes": len(data), "sha256": sha256(data).hexdigest()}
        for name, data in drivers.items()
    }
    return {x86_media.PATH: app, **drivers}, record


def assemble(*, laptops=False):
    if not laptops:
        files, record = bundle()
        return files[x86_media.PATH], record
    files = inputs(laptops=True)
    app = _compile(files, version=LEGACY, laptops=True)
    return app, _record(files, app, True)


def _record(files, app, laptops):
    lines = (
        sum(kloc.native_lines(files.items()).values())
        if laptops
        else footprint(files)["distinct"]
    )
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError("Portable image exceeds the stage I budget")
    if files != inputs(laptops=laptops):
        raise ValueError("Portable inputs changed during the build")
    return {
        "version": LEGACY if laptops else VERSION,
        "laptop_handoff": laptops,
        "inputs": {name: sha256(data).hexdigest() for name, data in files.items()},
        "lines": lines,
        "efi_bytes": len(app),
        "efi_sha256": sha256(app).hexdigest(),
    }


def archive(app, mouse):
    """A reproducible copy-to-FAT32 kit with the optional mouse file."""
    content = {
        x86_media.PATH: app,
        MOUSE: mouse,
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
    files, record = bundle()
    app, mouse = files[x86_media.PATH], files[MOUSE]
    drivers = ((MOUSE_FILE, mouse),)
    image = x86_media.build(app, drivers=drivers)
    record["media"] = x86_media.verify(image, drivers=drivers)
    if record["media"]["efi_sha256"] != record["efi_sha256"]:
        raise ValueError("Removable image readback differs")
    kit = archive(app, mouse)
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
    with zipfile.ZipFile(BytesIO(kit)) as archive_file:
        mouse = archive_file.read(MOUSE)
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        for path, data in (
            (OUT / MOUSE, mouse),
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
