"""Build the two-file study kit from a closed list of source files."""

import json
import tempfile
import zipfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from tools import build_x86, kloc, portable, x86_media

VERSION = "v0.13.11-lab"
OUT = build_x86.OUTPUT / "input-lab"
ARCHIVE = f"positron-input-{VERSION}.zip"
SHARED = (
    "gate/x86/boot.h",
    "worlds/portable/desktop.h",
    "gate/x86/portable/platform.h",
    "gate/x86/portable/efi.h",
    "gate/x86/portable/driver.h",
    "gate/x86/portable/bus.c",
    "bench/input_lab/monitor.h",
)
WORKSPACE = (
    "gate/x86/draw.h",
    "bench/input_lab/metadata.c",
    "worlds/portable/desktop.c",
    "gate/x86/portable/main.c",
    "gate/x86/portable/discover.c",
    "gate/x86/portable/graphics.c",
    "gate/x86/portable/text.c",
    "gate/x86/portable/media.c",
    "gate/x86/portable/checksum.c",
    "bench/input_lab/optical.c",
    "bench/input_lab/observer.c",
)
LAB = tuple(
    "bench/input_lab/" + name
    for name in (
        "input.h",
        "trial.h",
        "layout.c",
        "learn.c",
        "source.c",
        "handoff.c",
        "trace.c",
        "panel.c",
        "session.c",
    )
)
INPUTS = SHARED + WORKSPACE + LAB


def snapshot(root=build_x86.ROOT):
    return {p: (root / p).read_bytes() for p in INPUTS}


def digest(data):
    return sha256(data).hexdigest()


def assemble(files):
    if set(files) != set(INPUTS):
        raise ValueError("Unexpected input to the study")
    driver = portable._compile(
        {p: files[p] for p in SHARED + LAB}, version=VERSION, driver=True
    )
    workspace = {p: files[p] for p in SHARED + WORKSPACE}
    # A zero-length native pin makes run_driver return before opening files.
    workspace["pins.c"] = portable._pins(driver, b"")
    app = portable._compile(workspace, version=VERSION, entry="lab_main")
    counts = kloc.native_lines(files.items())
    pins = len(kloc.strip_c(workspace["pins.c"].decode()))
    lines = {
        "workspace": sum(counts[p] for p in SHARED + WORKSPACE) + pins,
        "lab": sum(counts[p] for p in SHARED + LAB),
        "shared": sum(counts[p] for p in SHARED),
        "distinct": sum(counts.values()) + pins,
    }
    if max(lines["workspace"], lines["lab"]) > kloc.BUDGETS["stage1"]:
        raise ValueError("Oversized study image")
    return {x86_media.PATH: app, portable.MOUSE: driver}, {
        "version": VERSION,
        "inputs": {p: digest(files[p]) for p in INPUTS},
        "lines": lines,
        "pins": {"mouse": digest(driver), "native_bytes": 0},
        "files": {
            p: {"bytes": len(data), "sha256": digest(data)}
            for p, data in ((x86_media.PATH, app), (portable.MOUSE, driver))
        },
    }


def media(files):
    if set(files) != {x86_media.PATH, portable.MOUSE}:
        raise ValueError("Expected exactly the study files")
    drivers = [(portable.MOUSE_FILE, files[portable.MOUSE])]
    image = x86_media.build(files[x86_media.PATH], drivers=drivers)
    verified = x86_media.verify(image, drivers=drivers)
    if verified["efi_sha256"] != digest(files[x86_media.PATH]):
        raise ValueError("Study image readback differs")
    return image


def distribution(root=build_x86.ROOT):
    sources = snapshot(root)
    files, record = assemble(sources)
    if sources != snapshot(root):
        raise ValueError("Inputs changed during build")
    image = media(files)
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(zipfile.ZipInfo(name), data)
    kit = buf.getvalue()
    with zipfile.ZipFile(buf) as z:
        if {p: z.read(p) for p in z.namelist()} != files:
            raise ValueError("Archive readback differs")
    record.update(image_sha256=digest(image), kit_sha256=digest(kit))
    return files, image, kit, record


def main():
    files, image, kit, record = distribution()
    dest = OUT / x86_media.PATH
    dest.parent.mkdir(exist_ok=True, parents=True)
    data = {
        **files,
        ARCHIVE: kit,
        "positron.img": image,
        "manifest.json": (json.dumps(record, indent=2) + "\n").encode(),
    }
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        for name, payload in data.items():
            path = Path(temp) / Path(name).name
            path.write_bytes(payload)
            path.replace(OUT / name)
    print(VERSION, record["lines"], record["files"])
    print(OUT / ARCHIVE)
    print(OUT / "positron.img")


if __name__ == "__main__":
    main()
