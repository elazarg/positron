"""Build the two-file study kit from a closed list of source files."""

import json
import tempfile
import zipfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from tools import build_x86, kloc, portable, x86_media

VERSION = "v0.13.15-lab"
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
    "bench/input_lab/observer.c",
)
INTERFACE = ("bench/input_lab/access.h", "bench/input_lab/trial.h")
PROVIDER = tuple(
    "bench/input_lab/" + name for name in ("layout.c", "source.c", "handoff.c")
)
LAB = tuple(
    "bench/input_lab/" + name
    for name in (
        "input.h",
        "attach.c",
        "learn.c",
        "trace.c",
        "optical.c",
        "panel.c",
        "session.c",
    )
)
INPUTS = SHARED + WORKSPACE + INTERFACE + PROVIDER + LAB


def image_sources(version=VERSION):
    # Keep the original link order and line counts for archived controls.
    # The paired dwell experiment checks the full v0.13.13 manifest.
    if version in ("v0.13.13-lab", "v0.13.14-lab"):
        optical = "bench/input_lab/optical.c"
        observer = WORKSPACE.index("bench/input_lab/observer.c")
        host = WORKSPACE[:observer] + (optical,) + WORKSPACE[observer:]
        return host, tuple(p for p in LAB if p != optical)
    return WORKSPACE, LAB


def snapshot(root=build_x86.ROOT):
    return {p: (root / p).read_bytes() for p in INPUTS}


def digest(data):
    return sha256(data).hexdigest()


def embedded(name, data):
    if not name.isidentifier() or not name.isascii():
        raise ValueError("Invalid embedded image name")
    source = (
        f"const unsigned {name}_bytes = {len(data)};\n"
        f'__asm__(".section .rdata,\\"dr\\"\\n.globl {name}\\n{name}:\\n.incbin \\"{name}\\"\\n.text");\n'
    )
    return {name: data, f"{name}_data.c": source.encode()}


def assemble(files, *, version=VERSION):
    if set(files) != set(INPUTS):
        raise ValueError("Unexpected input to the study")
    workspace_paths, lab_paths = image_sources(version)
    common = SHARED + INTERFACE
    transport = {p: files[p] for p in common + PROVIDER}
    provider = portable._compile(
        transport, version=version, driver=True, entry="source_main"
    )
    trial = {p: files[p] for p in common + lab_paths}
    trial.update(embedded("provider", provider))
    driver = portable._compile(trial, version=version, driver=True)
    if driver.count(provider) != 1:
        raise ValueError("Embedded provider differs")
    workspace = {p: files[p] for p in SHARED + workspace_paths}
    # A zero-length native pin makes run_driver return before opening files.
    workspace["pins.c"] = portable._pins(driver, b"")
    app = portable._compile(workspace, version=version, entry="lab_main")
    counts = kloc.native_lines(files.items())
    pins = len(kloc.strip_c(workspace["pins.c"].decode()))
    embedded_lines = len(kloc.strip_c(trial["provider_data.c"].decode()))
    lines = {
        "workspace": sum(counts[p] for p in SHARED + workspace_paths) + pins,
        "lab": sum(counts[p] for p in common + lab_paths) + embedded_lines,
        "provider": sum(counts[p] for p in common + PROVIDER),
        "shared": sum(counts[p] for p in SHARED),
        "distinct": sum(counts.values()) + pins + embedded_lines,
    }
    for name in ("workspace", "lab", "provider"):
        if lines[name] > kloc.BUDGETS["stage1"]:
            raise ValueError(f"Oversized study image {name} ({lines[name]} lines)")
    return {x86_media.PATH: app, portable.MOUSE: driver}, {
        "version": version,
        "inputs": {p: digest(files[p]) for p in INPUTS},
        "lines": lines,
        "provider": {"bytes": len(provider), "sha256": digest(provider)},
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


def distribution(root=build_x86.ROOT, *, version=VERSION):
    sources = snapshot(root)
    files, record = assemble(sources, version=version)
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
