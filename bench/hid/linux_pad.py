"""Identify published pad descriptions from Linux sysfs without opening any input device."""

import json
import platform
from hashlib import sha256
from pathlib import Path

from .pad import descriptor


def observe(device):
    raw = (device / "report_descriptor").read_bytes()
    match = next(
        (name for name in ("thinkpad", "predator") if descriptor(name) == raw), None
    )
    if not match:
        return None
    hid = device.resolve(strict=True)
    inputs = []
    for child in sorted((hid / "input").glob("input*")):
        kinds = {}
        for key in ("abs", "rel"):
            mask = (child / "capabilities" / key).read_text().split()[-1]
            kinds[key + "_xy"] = int(mask, 16) & 3 == 3
        inputs.append(kinds)
    return {
        "profile": match,
        "descriptor_bytes": len(raw),
        "descriptor": sha256(raw).hexdigest(),
        "transport": (hid.parent / "driver").resolve(strict=True).name,
        "hid": (hid / "driver").resolve(strict=True).name,
        "input_capabilities": inputs,
    }


def main():
    devices = Path("/sys/bus/hid/devices").glob("0018:*")
    records = [record for d in devices if (record := observe(d))]
    if not records:
        raise SystemExit("No matching I2C HID device found")
    print(json.dumps({"kernel": platform.release(), "devices": records}, indent=2))


if __name__ == "__main__":
    main()
