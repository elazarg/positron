"""Build the USB dashboards with the station's Wi-Fi program interface."""

import json
import tempfile
from hashlib import sha256
from pathlib import Path

from harness import x86_touch
from harness.cockpit import render, state
from tools import build_x86 as build
from tools import (
    mouse_bytes,
    portable,
    touch_boot,
    touch_observer,
    touch_receiver,
    touch_startup,
    usb_programs,
    x86_media,
)

OUTPUT = build.OUTPUT / "desktop"
EXTRA = ("touch/devices.h", "touch/pointers.h")
REPORT_PREVIEW = "v0.13.5-dev"


# Reproduce the exact signed images already on the stick. Only those
# archived templates have the old label. Live redraws use the release tag.
ARCHIVED_LABELS = {"v0.13.2": "V13.2", "v0.13.3": "V13.3", "v0.13.4-rc.1": "V13.4"}


def scene(pad, *, thinkpad=False, version="v0.13.2"):
    view = state.desktop(
        pad, thinkpad=thinkpad, version=ARCHIVED_LABELS.get(version, version)
    )
    return b"".join(render.template(view))


def portable_handoff(boot, original):
    """Adapt the pinned dashboard without changing its published service layout.

    Load the independent workspace through firmware. Move the two startup-only
    functions out of the measured service area to fit the recovery pad.
    """
    boot["touch/portable.h"] = (touch_boot.ROOT / "portable.h").read_bytes()
    boot["touch/bundle.S"] += (touch_boot.ROOT / "portable.S").read_bytes()
    boot["touch/local.h"] = (touch_boot.ROOT / "local.h").read_bytes()
    # Keep only the used fields of the panel in the measured data slot.
    boot["draw.h"] = touch_boot.once(
        boot["draw.h"].decode(),
        "static void box(",
        "static __attribute__((always_inline)) void box(",
    ).encode()
    console = touch_boot.once(
        boot["ble/console.c"].decode(),
        "_Noreturn void stop(u32 code) {",
        '#include "../touch/local.h"\n__attribute__((section(".startup"))) _Noreturn void stop(u32 code) {',
    )
    console = touch_boot.once(
        console,
        "_Noreturn void bootstrap(",
        '__attribute__((section(".startup"))) _Noreturn void bootstrap(',
    )
    console = touch_boot.once(
        console,
        "trial_check(TRIAL_LINK);",
        "trial_check(TRIAL_LINK);\n    box(&surface,0,0,surface.width,height+16,BG);",
    )
    boot["ble/console.c"] = touch_boot.once(
        console,
        """    for (;;) {
        if (keyboard_step()) local_pause();
        wait_ticks(ticks_per_ms / 2);
    }""",
        "    local_input();",
    ).encode()
    return touch_boot.once(
        original,
        "void *protocols_and_images[9];",
        """void *protocols[5];
    u64 (*load)(u8,void *,const u8 *,void *,u64,void **);
    u64 (*start)(void *,u64 *,u16 **);
    void *rest[2];""",
    )


def sources(tmp, *, managed=False, sequenced=False, with_portable=False):
    boot = touch_boot.sources(tmp, 13, desktop=True)
    if sequenced:
        # Rebuild every published desktop from its measured PAD1 input.
        # Only the named guest preview picks up the current receiver.
        session = "touch/session.c"
        boot[session] = (build.SOURCE / session).read_bytes()
    if managed:
        boot["touch/handoff.h"] = (touch_boot.ROOT / "handoff.h").read_bytes()
        original = touch_boot.once(
            boot["efi.c"].decode(), "u64 efi_main(", "u64 desktop_main("
        )
        header = "portable" if with_portable else "handoff"
        if with_portable:
            original = portable_handoff(boot, original)
        boot["efi.c"] = original.encode() + f'\n#include "touch/{header}.h"\n'.encode()
    app = {
        name: (build.SOURCE / name).read_bytes()
        for name in (*touch_observer.observer_sources(13), *EXTRA)
    }
    return boot, app


def line_count(*, managed=False, with_portable=False):
    """Count the exact linked source set without keys, firmware or a compiler."""
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        touch_receiver.source_tree(tmp)
        touch_startup.configure(tmp, preload=True)
        return touch_boot.line_count(
            *sources(tmp, managed=managed, with_portable=with_portable)
        )


def assemble(tmp, key, *, managed_version=None):
    touch_receiver.rebuild(tmp)
    touch_startup.configure(tmp, preload=True)
    with_portable = managed_version == portable.VERSION
    boot, app = sources(
        tmp,
        managed=managed_version is not None,
        sequenced=managed_version == REPORT_PREVIEW,
        with_portable=with_portable,
    )
    parts, programs = touch_startup.preload_parts(tmp, Path("/lib/firmware"))
    base = json.loads(usb_programs.MANIFEST.read_bytes())
    if programs != base["programs"] or any(
        sha256(parts[name]).hexdigest() != base["inputs"][name]
        for name in ("firmware", "catalog")
    ):
        raise ValueError("Station programs or firmware changed")
    for name in ("firmware", "catalog"):
        (tmp / name).write_bytes(parts[name])

    def managed_scene(pad, *, thinkpad=False):
        return scene(pad, thinkpad=thinkpad, version=managed_version)

    extra = {}
    if with_portable:
        extra["portable"], local = portable.assemble(laptops=True)
    loader, record = touch_boot.link(
        tmp,
        key,
        base,
        boot,
        app,
        13,
        scene=scene if managed_version is None else managed_scene,
        unit="touch/workspace.c",
        entry="positron",
        mouse=mouse_bytes.mouse_bytes(any_port=True),
        extra=extra,
    )
    if with_portable:
        record["portable"] = local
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
