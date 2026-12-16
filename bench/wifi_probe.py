"""Match both laptops' recorded Wi-Fi identities to local firmware. No device I/O."""

import argparse
import json
from pathlib import Path
import struct

from tools import x86_radio

RESULTS = Path(__file__).resolve().parent / "results"
PREDATOR = ("iwlwifi-9000-pu-b0-jf-b0-46.ucode",
            "9a0c5d938646942f9798e6212579c25771e4bb44301cd409b82abe361ca2c3e0")


def inspect_ucode(data):
    """Walk four-byte aligned Intel TLVs, counting SEC_RT separators as records."""
    if len(data) < 88 or data[:8] != b"\0\0\0\0IWL\n":
        raise ValueError("Missing Intel ucode header")
    version = struct.unpack_from("<III", data, 72)
    pos, sections, versions = 88, 0, 0
    while pos < len(data):
        if len(data) - pos < 8:
            raise ValueError("Short TLV header")
        kind, size = struct.unpack_from("<II", data, pos)
        pos += 8
        end = pos + ((size + 3) & ~3)
        if end > len(data):
            raise ValueError("Truncated TLV")
        if kind == 19:
            if size < 4:
                raise ValueError("Short runtime record")
            sections += 1
        if kind == 36:
            if size != 12 or struct.unpack_from("<III", data, pos) != version:
                raise ValueError("Inconsistent version record")
            versions += 1
        pos = end
    if versions != 1 or not sections:
        raise ValueError("Expected a unique version and runtime records")
    return dict(api=version[0], build=f"{version[1]:08x}", runtime_records=sections)


def probe(firmware, results=RESULTS):
    predator = json.loads((results / "x86-ble/surface.json").read_text())
    words = predator["hardware"]["preflight"]["pci"][1]
    if words != ["A3708086", "02800010", "15521A56"]:
        raise ValueError("Unrecognized Predator radio")
    thinkpad = json.loads((results / "x86-link/radio.json").read_text())
    if (thinkpad["pci"], thinkpad["revision"], thinkpad["subsystem"]) != (
        "8086:7e40", "20", "8086:0090"
    ):
        raise ValueError("Unrecognized ThinkPad radio")
    report = dict(device_access=False, firmware_loaded=False, radio_traffic=False)
    for name, identity, (source, digest) in (
        ("predator", "8086:a370 rev 10 1a56:1552", PREDATOR),
        ("thinkpad", "8086:7e40 rev 20 8086:0090", x86_radio.FILES["WIFI.UC"]),
    ):
        data = x86_radio.checked_input(firmware, source, digest)
        report[name] = dict(identity=identity, source=source, size=len(data),
                            sha256=digest, **inspect_ucode(data))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware", type=Path, default=Path("/lib/firmware"))
    print(json.dumps(probe(parser.parse_args().firmware), indent=2))
