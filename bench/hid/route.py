"""Exercise a single separately loaded HID-over-I2C driver on simulated EFI buses."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from tools import kloc, portable, x86_media

from . import pad


def sources(name=None, driver=b""):
    files = portable.inputs()
    if name is None:
        units = {
            k: v
            for k, v in portable._mouse_units(files).items()
            if not k.endswith(("/mouse.c", "/hid.h"))
        }
        extra = [pad.CORE / f for f in ("layout.c", "pad.c", "binding.c")]
    else:
        units = portable.workspace_units(files)
        units["pins.c"] = portable._pins(driver, b"")
        units["bench/hid/packets.h"] = pad.header(name)
        extra = [pad.HERE / f for f in ("route_vm.c", "pad_model.h")]
    for path in [pad.CORE / "pad.h", pad.CORE / "route.h", *extra]:
        units[path.relative_to(pad.ROOT).as_posix()] = path.read_bytes()
    if pad.size(units) > kloc.BUDGETS["stage1"]:
        raise ValueError("EFI image exceeds the first stage budget")
    return units


def record(units, binary):
    return {
        "lines": pad.size(units),
        "source": sha256(
            b"".join(
                k.encode() + b"\0" + sha256(v).digest()
                for k, v in sorted(units.items())
            )
        ).hexdigest(),
        "efi": sha256(binary).hexdigest(),
        "bytes": len(binary),
    }


def exercise(files, driver, name, *, acpi=False):
    included = ("gate/x86/portable/main.c",)
    if acpi:
        included += ("bench/hid/route_vm.c",)
    app = portable._compile(
        files, entry="acpi_main" if acpi else "fixture_main", included=included
    )
    raw = x86_media.build(app, drivers=((portable.MOUSE_FILE, driver),))
    item = record(files, app)
    item["transactions_including_retry"] = len(pad.transcript(name)[1]) + 1
    item["runs"] = []
    for accel in ("kvm", "tcg"):
        print(name, accel, flush=True)
        item["runs"].append(pad.exercise(raw, accel, None))
    return item


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    args.out.mkdir()
    units = sources()
    driver = portable._compile(units, driver=True, entry="pad_main")
    results = {"driver": record(units, driver), "platforms": {}}
    for name in pad.PROFILES:
        files = sources(name, driver)
        results["platforms"][name] = exercise(files, driver, name)
    (args.out / "runs.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
