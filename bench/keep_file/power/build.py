"""Embed a separate EFI application for an explicitly requested power-off."""

from hashlib import sha256

from bench.input_lab.build import embedded
from bench.keep_file import build as base
from tools import build_x86, kloc, portable

PREFIX = "bench/keep_file/power/"
OWNER = (
    "gate/x86/boot.h",
    "gate/x86/portable/efi.h",
    "gate/x86/portable/driver.h",
    "gate/x86/portable/platform.h",
    "gate/x86/portable/bus.c",
    "gate/x86/portable/checksum.c",
    "worlds/portable/desktop.h",
    "worlds/portable/keep.h",
    "gate/x86/ble/seed.h",
    "tools/boot_cycle/format.h",
    "tools/boot_cycle/path.h",
    "bench/boot_cycle/volume.h",
    "bench/keep_file/source.h",
    PREFIX + "device.h",
)
INCLUDED = ("bench/keep_file/session.c", "bench/keep_file/file.c")


def files(names):
    return {name: (build_x86.ROOT / name).read_bytes() for name in names}


def owner():
    inputs = files(
        OWNER
        + tuple(
            PREFIX + s
            for s in ("protocol.h", "owner.c", "handoff.h", "usb.h", "verify.h")
        )
    )
    inputs["tools/boot_cycle/ble/seed.h"] = b'#include "../../../gate/x86/ble/seed.h"\n'
    return inputs


def editor(identity, child):
    return (
        base.sources(identity)
        | files(
            tuple(
                PREFIX + s
                for s in (
                    "protocol.h",
                    "keys.h",
                    "prompt.h",
                    "option.h",
                    "editor.c",
                    "bound.c",
                )
            )
        )
        | embedded("shutdown_image", child)
    )


def lines_in(units):
    return sum(
        kloc.native_lines(
            (k, v) for k, v in units.items() if k != "shutdown_image"
        ).values()
    )


def compile_app(units, entry, included=()):
    lines = lines_in(units)
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"{entry} exceeds budget at {lines} lines")
    binary = portable._compile(
        units, version=base.VERSION, entry=entry, included=included
    )
    return binary, {
        "lines": lines,
        "bytes": len(binary),
        "sha256": sha256(binary).hexdigest(),
        "sources": {name: sha256(data).hexdigest() for name, data in units.items()},
    }


def bundle(identity):
    child, manifest = compile_app(owner(), "sync_main")
    image, meta = compile_app(editor(identity, child), "file_main", INCLUDED)
    if image.count(child) != 1 or len(image) % 512:
        raise ValueError("Missing end-of-session owner or misaligned image")
    return image, dict(meta, volume_id=identity.hex(), owner=manifest)
