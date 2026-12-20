"""Build the V13.1 USB dashboard with the station's Wi-Fi program interface."""

import json
import tempfile
from hashlib import sha256
from pathlib import Path

from harness import x86_touch
from harness.cockpit import render, state
from tools import build_x86 as build
from tools import (
    mouse_bytes,
    touch_boot,
    touch_observer,
    touch_receiver,
    touch_startup,
    usb_programs,
    x86_media,
)

OUTPUT = build.OUTPUT / "desktop"
EXTRA = ("touch/devices.h", "touch/pointers.h")


def scene(pad, *, thinkpad=False):
    return b"".join(render.template(state.desktop(pad, thinkpad=thinkpad)))


def sources(tmp):
    boot = touch_boot.sources(tmp, 13, desktop=True)
    app = {
        name: (build.SOURCE / name).read_bytes()
        for name in (*touch_observer.observer_sources(13), *EXTRA)
    }
    return boot, app


def line_count():
    """Count the exact linked source set without keys, firmware or a compiler."""
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        touch_receiver.source_tree(tmp)
        touch_startup.configure(tmp, preload=True)
        return touch_boot.line_count(*sources(tmp))


def assemble(tmp, key):
    touch_receiver.rebuild(tmp)
    touch_startup.configure(tmp, preload=True)
    boot, app = sources(tmp)
    parts, programs = touch_startup.preload_parts(tmp, Path("/lib/firmware"))
    base = json.loads(usb_programs.MANIFEST.read_bytes())
    if programs != base["programs"] or any(
        sha256(parts[name]).hexdigest() != base["inputs"][name]
        for name in ("firmware", "catalog")
    ):
        raise ValueError("Station programs or firmware changed")
    for name in ("firmware", "catalog"):
        (tmp / name).write_bytes(parts[name])
    loader, record = touch_boot.link(
        tmp,
        key,
        base,
        boot,
        app,
        13,
        scene=scene,
        unit="touch/workspace.c",
        entry="positron",
        mouse=mouse_bytes.mouse_bytes(logitech=True),
    )
    record.update(
        efi_sha256=sha256(loader).hexdigest(),
        catalog_bytes=len(parts["catalog"]),
        firmware_bytes=len(parts["firmware"]),
        programs=programs,
    )
    record["line_counts"] = record["lines"]
    record["lines"] = record["line_counts"]["total"]
    return loader, record


def main():
    with tempfile.TemporaryDirectory() as tmp:
        loader, record = assemble(Path(tmp), x86_touch.key_path())
    path = OUTPUT / x86_media.PATH
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(loader)
    (OUTPUT / "manifest.json").write_text(json.dumps(record, indent=2) + "\n")
    print(
        json.dumps(
            {
                k: v
                for k, v in record.items()
                if k not in ("programs", "inputs", "runtime_sources")
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
