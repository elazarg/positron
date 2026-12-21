"""Provision existing, already paired POSITRON removable media once."""

import json
import secrets

from harness import x86_touch
from tools import build_x86, live_x86, touch_media, touch_observer, usb_programs
from tools.boot_cycle import build

OUTPUT = build_x86.OUTPUT / "boot-cycle"
BASE = touch_observer.RESCUE_SOURCE
# Keep historical trials pinned to their recorded version.
TARGET = touch_observer.MANAGED_SOURCE
PORTABLE = touch_observer.PORTABLE_SOURCE
check = touch_media.check


def file_name(receiver):
    return OUTPUT / f"{version(receiver)}.bin"


def version(receiver):
    return touch_observer.MANAGED_BUILDS[receiver][0]


def summary(record):
    return {
        k: record[k]
        for k in (
            "version",
            "receiver",
            "runtime_sha256",
            "efi_sha256",
            "efi_bytes",
            "lines",
            "line_counts",
        )
    }


def checked(receiver):
    data = file_name(receiver).read_bytes()
    known = json.loads(usb_programs.CATALOGS[receiver].read_text())
    check(
        known["receiver"] == receiver
        and known["version"] == version(receiver)
        and len(data) == known["efi_bytes"]
        and build.digest(data).hex() == known["efi_sha256"],
        "Rebuild the reviewed USB payload",
    )
    return data


def rebuild():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    known = {}
    for receiver in touch_observer.MANAGED_BUILDS:
        data, record = build.desktop(x86_touch.key_path(), receiver)
        check(
            record == json.loads(usb_programs.CATALOGS[receiver].read_text()),
            "Review the new receiver before installing",
        )
        known[receiver] = summary(record) | {"boot_lines": build.footprint(record)}
        file_name(receiver).write_bytes(data)
    return known


def guide():
    original = (build_x86.SOURCE / "touch/START-HERE.txt").read_text()
    start = original.index("3. Wait for the hardware map")
    end = original.index("The Predator uses", start)
    return (
        original[:start]
        + """3. Wait for the hardware map. The base copy is RUNTIME V13.3.

During a USB update, leave the stick in the same socket. The wired mouse
pauses briefly. Keyboard and touchpad remain available. A new image gets
one boot to reconnect and be confirmed. If it hangs, power off and boot
the SanDisk again. To skip even a confirmed image, press Esc while the
early POSITRON prompt is visible. That selects the base copy for this boot.
F12 still selects the stick if the firmware changes its startup order.

POSBOOT.UPD holds both update slots. Leave it in place. Its contents can
change after installation and are excluded from the public SHA256SUMS.

"""
        + original[end:]
    ).encode()


def contents(seal):
    files = touch_media.public_files()
    files[build.RESCUE] = checked(BASE)
    files[touch_media.BOOT] = build.selector(
        files[build.RESCUE], files[touch_media.PUBLIC], seal
    )
    files["START-HERE.txt"] = guide()
    del files["SHA256SUMS"]
    files["SHA256SUMS"] = "".join(
        f"{build.digest(data).hex()}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    return files


def current_seal(root):
    path = root / build.UPDATE
    check(
        path.is_file() and path.stat().st_size == build.FILE_SIZE,
        "Wrong update file size",
    )
    arena = touch_media.readback(path)
    check(len(arena) == build.FILE_SIZE, "Wrong update file size")
    check(arena[:512] == arena[-512:], "Update volume markers differ")
    return arena[:512]


def prepare():
    """Generate one public random volume label for pre-installation tests."""
    pub = live_x86.public(x86_touch.key_path())
    path = OUTPUT / "marker"
    if not path.exists():
        with path.open("xb") as f:
            f.write(build.marker(pub, secrets.token_bytes(32)))
    seal = path.read_bytes()
    check(seal == build.marker(pub, seal[16:48]), "Prepared label mismatch")
    return seal


def verify(root, files):
    report = touch_media.verify(root, files)
    seal = current_seal(root)
    check(
        files[touch_media.BOOT]
        == build.selector(files[build.RESCUE], files[touch_media.PUBLIC], seal),
        "Selector and volume labels differ",
    )
    return report | {
        "recovery_sha256": build.digest(files[build.RESCUE]).hex(),
        "arena_bytes": build.FILE_SIZE,
        "markers_match": True,
    }


def install(root, seal):
    files = contents(seal)
    arena = root / build.UPDATE
    if touch_media.readback(root / touch_media.BOOT) == files[touch_media.BOOT]:
        return verify(root, files)  # Never reset pending or confirmed slots.
    original = touch_media.public_files()
    # A stopped first installation can be resumed only with the same files.
    for name in ("START-HERE.txt", "SHA256SUMS"):
        if touch_media.readback(root / name) == files[name]:
            original[name] = files[name]
    touch_media.verify(root, original)
    # Only create ordinary files. Read back every byte before switching the
    # removable entry. Pairing, the public key and radio inputs stay in place.
    empty = build.blank(seal)
    for name, expected in ((build.UPDATE, empty), (build.RESCUE, files[build.RESCUE])):
        path = root / name
        if path.exists():
            check(
                path.stat().st_size == len(expected)
                and touch_media.readback(path) == expected,
                "Existing update files, inspect first",
            )
    touch_media.replace(arena, empty)
    touch_media.replace(root / build.RESCUE, files[build.RESCUE])
    check(
        touch_media.readback(arena) == empty
        and touch_media.readback(root / build.RESCUE) == files[build.RESCUE],
        "Staging readback differs",
    )
    for name in ("START-HERE.txt", "SHA256SUMS", touch_media.BOOT):
        touch_media.replace(root / name, files[name])
    return verify(root, files)
