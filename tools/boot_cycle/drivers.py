"""Install or verify portable startup on an existing managed POSITRON USB."""

import argparse
import json
import os
from pathlib import Path

from harness import x86_touch
from tools import portable, touch_observer
from tools import touch_media as media
from tools.boot_cycle import build, release

GUIDE, SUMS = "START-HERE.txt", "SHA256SUMS"
# Keep the boot entry last. Until the switch, the old selector can still run.
CHANGES = (portable.MOUSE, portable.NATIVE, GUIDE, SUMS, media.BOOT)


def guide():
    native = release.guide().decode()
    return (
        f"""POSITRON   /   PORTABLE {portable.VERSION.upper()}

Keep this paired stick private. Boot one computer at a time. On an x64
machine whose UEFI accepts this build, choose the SanDisk in the one-time
boot menu (F12 on the two laptops). Leave it in place while using drivers.

The map starts locally, even on a known laptop. No pairing is needed.
1-8 or arrows inspect cards, 0 clears, Tab shows devices, R refreshes.
Esc opens a 4096-character ASCII scratchpad. Esc again returns. This is
RAM only. Copy anything you need before switching sessions or powering off.

D shows drivers. MOUSE.DRV supports one free USB mouse or compatible
absolute pointer. On matching hardware NATIVE.DRV offers the native
dashboard. Press Enter and then Y
to leave the workspace, or Esc to go back. Check for other low-speed USB
devices before switching. Reboot from the stick to get back to portable.

NATIVE DASHBOARD ONLY

The selector uses the signed slots and then the base dashboard. Reboots
always start portable, including during an update. Select the dashboard
again to try an update or return to a confirmed version. Esc at the early
selector prompt requests the base dashboard. Do not move the stick during
an update. POSBOOT.UPD can change and is excluded from SHA256SUMS.

"""
        + native[native.index("The Predator uses") :]
    ).encode()


def contents(old, seal):
    """Keep the selector and all hardware matching outside the startup app."""
    pack = build.selector(old[build.RESCUE], old[media.PUBLIC], seal, driver=True)
    files, _ = portable.bundle(pack=pack)
    public = old | files | {GUIDE: guide()}
    public.pop(SUMS, None)
    public[SUMS] = "".join(
        f"{build.digest(data).hex()}  {name}\n" for name, data in sorted(public.items())
    ).encode()
    return public


def confirmed(arena):
    """Migrate the reviewed v0.13.4 layout only, never a pending trial."""
    key = x86_touch.key_path()
    for slot, receiver in enumerate((touch_observer.PREVIEW_SOURCE, release.TARGET)):
        image = release.checked(receiver)
        header = build.record(key, image, slot + 1, slot, build.KEEP).ljust(512, b"\0")
        pos, start = 512 * (slot + 1), build.payload(slot)
        media.check(
            arena[pos : pos + 512] == header
            and arena[start : start + len(image)] == image,
            "Expected the confirmed v0.13.4 slots. Leave this volume intact.",
        )


def prepare(root):
    media.mounted(root)
    seal = release.current_seal(root)
    old = release.contents(seal)
    files = contents(old, seal)
    arena = media.readback(root / build.UPDATE)
    media.check(arena[:512] == seal == arena[-512:], "USB label changed")
    confirmed(arena)
    media.check(media.PRIVATE not in files, "Private file in public set")
    return old, files, arena


def preflight(root, old, files):
    """Recognize an interrupted copy, but never replace an unknown file."""
    actual = dict(old)
    for name in CHANGES:
        path = root / name
        if name not in old and not path.exists():
            continue
        data = media.readback(path)
        media.check(data in (old.get(name), files[name]), f"Unexpected {name}")
        actual[name] = data
    media.verify(root, actual)


def install(root, old, files, arena):
    media.check(not media.mounted(root), "Read-only volume")
    media.check(media.readback(root / build.UPDATE) == arena, "Slots changed")
    preflight(root, old, files)
    for name in CHANGES:
        media.check(not media.mounted(root), "USB mount changed")
        if name == media.BOOT:
            for dep in CHANGES[:-1]:
                media.check(media.readback(root / dep) == files[dep], f"Changed {dep}")
            media.check(media.readback(root / build.UPDATE) == arena, "Slots changed")
        media.replace(root / name, files[name])
        fd = os.open((root / name).parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def verify_public(root, files):
    """Verify static files independently of later dashboard slot updates."""
    media.mounted(root)
    return media.verify(root, files) | {
        "portable": portable.VERSION,
        "driver_files": [portable.MOUSE, portable.NATIVE],
    }


def verify(root, files, arena):
    report = verify_public(root, files)
    media.check(media.readback(root / build.UPDATE) == arena, "Unexpected slot change")
    return report | {
        "dashboard": release.version(release.TARGET),
        "confirmed_slots": 2,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    root = (args.install or args.verify).resolve(strict=True)
    readonly = media.mounted(root)
    old, files, arena = prepare(root)
    if args.install:
        install(root, old, files, arena)
    print(json.dumps(verify(root, files, arena) | {"read_only": readonly}, indent=2))


if __name__ == "__main__":
    main()
