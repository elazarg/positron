"""Check study sizes or compare two builds of each x86 CI image."""

import argparse
import tempfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from tools import build_x86, kloc, portable


def study_lines():
    """Run the actual builders without signing, provisioning or booting anything."""
    from bench.dev_cycle import build as cycle
    from bench.dev_cycle import startup
    from bench.input_radio import build as observer
    from bench.keep_file import build as notebook
    from bench.keep_file.active import build as active
    from bench.keep_file.local import build as local
    from bench.keep_file.power import build as power
    from bench.keep_media import build as offline
    from bench.keep_radio import build as copy

    # The observer and one-use trial both embed the standalone Input Lab.
    _, observed = observer.bundle()
    _, trial = cycle.bundle()
    if observed["control"] != trial["control"]:
        raise ValueError("Different Input Lab builds in the observer and trial")
    lab = observed["control"]["lines"]
    _, editor = copy.bundle()
    files, kit = portable.bundle()
    _, _, direct = offline.build()
    _, _, firmware = offline.build(direct=False)
    _, single = notebook.bundle(bytes(range(16)))
    _, terminal = power.bundle(bytes(range(16)))
    driver = sha256(files[portable.MOUSE]).hexdigest()
    if any(image["mouse"]["sha256"] != driver for image in (direct, firmware)):
        raise ValueError("Offline editor and portable kit use different mouse drivers")
    # Only the generated fingerprint changes with the paired dashboard.
    default, entry = startup.entry({**files, portable.NATIVE: b""})
    _, chooser = local.bundle(bytes(range(16)), default, bytes(range(32)))
    _, resident = active.bundle(bytes(range(16)), default, bytes(range(32)))
    _, large = active.bundle(bytes(range(16)), default, bytes(range(32)), large=True)
    if large["editor"] != resident["editor"] or large["sha256"] == resident["sha256"]:
        raise ValueError(
            "The large QEMU disk requires a different chooser and the same editor"
        )
    return {
        "portable kit": kit["lines"],
        "development entry": entry["lines"],
        "lab workspace": lab["workspace"],
        "lab panel": lab["lab"],
        "lab provider": lab["provider"],
        "lab observer": observed["observer"]["lines"],
        "lab host": trial["host"]["lines"],
        "lab trial": trial["trial"]["lines"],
        "copy workspace": editor["workspace"]["lines"],
        "copy trial": editor["trial"]["lines"],
        "offline direct USB": direct["lines"],
        "offline firmware control": firmware["lines"],
        "offline mouse": direct["mouse"]["lines"],
        "boot USB notebook": single["lines"],
        "boot USB power menu": terminal["lines"],
        "boot USB sync": terminal["owner"]["lines"],
        "local USB chooser": chooser["lines"],
        "local USB editor": chooser["editor"]["lines"],
        "local USB sync": chooser["editor"]["owner"]["lines"],
        "resident USB chooser": resident["lines"],
        "large QEMU USB chooser": large["lines"],
        "resident USB editor": resident["editor"]["lines"],
    }


def check_studies():
    limit = kloc.BUDGETS["stage1"]
    for name, lines in study_lines().items():
        print(f"{name}: {lines} / {limit} lines")
        if not 0 < lines <= limit:
            raise ValueError(f"Invalid size for {name}: {lines} lines")


def build_twice(name, flags):
    original = build_x86.build(**flags)
    media = build_x86.verified_image(**flags)
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(build_x86, "OUTPUT", Path(tmp)),
    ):
        rebuilt = build_x86.build(**flags)
        comparison = build_x86.verified_image(**flags)
    if original != rebuilt or media != comparison:
        raise ValueError(f"{name} builds differ")
    return sha256(media).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--studies",
        action="store_true",
        help="Check the portable and study images only",
    )
    if parser.parse_args().studies:
        check_studies()
        return
    first = portable.distribution()
    if first != portable.distribution():
        raise ValueError("Portable builds differ")
    print("portable", first[-1]["media"]["image_sha256"], flush=True)
    del first
    for mode in ("uefi", "link", "ble", "touch"):
        print(
            mode, build_twice(mode, {} if mode == "uefi" else {mode: True}), flush=True
        )


if __name__ == "__main__":
    main()
