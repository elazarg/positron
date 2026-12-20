"""Build the measured Predator receiver and verify its fixed service layout."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path

from tools import build_x86 as build
from tools import touch_observer

RECEIVER = "db35776351f267945e61929603cb639f5584fa1b"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def archived(revision, name, digest):
    data = subprocess.check_output(
        ["git", "show", f"{revision}:gate/x86/{name}"], cwd=build.ROOT
    )
    check(sha256(data).hexdigest() == digest, "Source archive mismatch")
    return data


def source_tree(tmp):
    """Extract and verify the pinned first receiver into a temporary tree."""
    record = json.loads(touch_observer.MANIFEST.read_text())
    source = tmp / "source"
    for name, digest in record["sources"].items():
        data = archived(RECEIVER, name, digest)
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return record


def rebuild(tmp):
    """Rebuild the pinned first receiver without changing the current checkout."""
    record = source_tree(tmp)
    link(tmp, build.source_id(record["sources"]))
    loader = (tmp / "loader.efi").read_bytes()
    check(
        sha256(loader).hexdigest() == record["media"]["efi_sha256"],
        "Use the original compiler and linker",
    )
    symbols = {}
    for line in (tmp / "loader.map").read_text().splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] in {
            "plot",
            "boot",
            "info",
            "font",
            "health",
            "scratch",
            "sha256",
            "usb_caps",
        }:
            symbols[fields[1]] = int(fields[2], 16) - 0x140000000
    check(
        symbols
        == {
            "scratch": 0x2F9000,
            "sha256": 0x81A0,
            "usb_caps": 0x2E7058,
            "plot": 0x6220,
            "boot": 0x120F0,
            "info": 0x2DC9B8,
            "font": 0x110F0,
            "health": 0x12068,
        },
        "Layout mismatch",
    )
    return loader


def link(
    tmp, source_id, *, name="loader", overrides=None, additional=(), session_slot=False
):
    overrides = overrides or {}
    source = tmp / "source"
    flags = (
        *build.FLAGS,
        "-DTOUCH_BOOT",
        "-DPOS_VERSION=1",
        "-DBLE_BOOT",
        f'-DBLE_SOURCE_ID="{source_id}"',
    )
    objects = []
    for unit in (*build.TOUCH_UNITS, *additional):
        objects.append(Path(unit).name + ".obj")
        extra = ["-Oz"] if unit == "touch/control.c" else []
        if unit in overrides:
            unit, extra = overrides[unit]
        if session_slot and unit == "touch/startup.c":
            # Assemble the compiler output in the original session slot.
            subprocess.run(
                [
                    build.compiler(),
                    *flags,
                    *extra,
                    "-S",
                    str(source / unit),
                    "-o",
                    "session.s",
                ],
                cwd=tmp,
                check=True,
            )
            unit, extra = "touch/slot.S", []
        subprocess.run(
            [
                build.compiler(),
                *flags,
                *extra,
                "-c",
                str(source / unit),
                "-o",
                objects[-1],
            ],
            cwd=tmp,
            check=True,
        )
    subprocess.run(
        [
            *build.linker(),
            f"/map:{name}.map",
            "/subsystem:efi_application",
            "/entry:efi_main",
            "/nodefaultlib",
            "/machine:x64",
            "/timestamp:0",
            f"/out:{name}.efi",
            *objects,
        ],
        cwd=tmp,
        check=True,
    )
