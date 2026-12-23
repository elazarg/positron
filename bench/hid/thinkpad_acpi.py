"""Replay this ThinkPad's touchpad selection in ACPICA with simulated regions."""

import argparse
import json
import re
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

TABLE = "6174da95036e62a41dfc00bf2a1d89f952c702ab617a74965123fea23d71e162"
TARGET = r"\_SB.PC00.I2C0.TPD0"
CASES = ("2C2F:0028", "06CB:CFA8", "04F3:32B5", "FFEE:ABCD")
PIN = 0x55  # deliberately invented, never a physical pin assignment


def decode(log, name):
    marker = f"Evaluation of {name} returned object "
    if log.count(marker) != 1:
        raise ValueError(f"Expected one result for {name}")
    block = log.split(marker)[1].split("\n\n", 1)[0]
    if match := re.search(r"^\s*\[Integer\] = ([0-9A-F]{16})$", block, re.MULTILINE):
        return int(match[1], 16)
    if match := re.search(r'\[String\] Length \w+ = "([A-Z0-9]+)"', block):
        return match[1]
    if match := re.search(r"\[Buffer\] Length ([0-9A-F]+) =", block):
        data = bytearray()
        for line in block[match.end() :].splitlines():
            if not line.strip():
                continue
            offset, octets = line.split("//", 1)[0].split(":", 1)
            if int(offset, 16) != len(data):
                raise ValueError("Noncontiguous ACPICA dump")
            data.extend(bytes.fromhex(octets))
        if len(data) == int(match[1], 16):
            return data.hex()
    raise ValueError(f"Malformed result for {name}")


def evaluate(directory, identity):
    vendor, product = identity.split(":")
    calls = {
        "matched": rf"\PTST 0x{vendor} 0x{product} 0x{PIN:x}",
        "compatible": TARGET + "._CID",
        "device": TARGET + "._HID",
        "descriptor": r"\PREG",
        "resources": TARGET + "._CRS",
    }
    cmd = ";".join("evaluate " + name for name in calls.values())
    # Leave operation-region simulation enabled. Disable automatic _INI and
    # _STA. Use a fresh namespace even after a failed identity lookup.
    log = subprocess.check_output(
        ["acpiexec", "-di", "-to", "2", "-b", cmd, "dsdt.aml", "overlay.aml"],
        cwd=directory,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=12,
    )
    answer = {key: decode(log, name.split()[0]) for key, name in calls.items()}
    answer["startup_errors"] = log.split("Evaluating \\PTST")[0].count("ACPI Error:")
    return answer


def replay(table):
    if sha256(table).hexdigest() != TABLE:
        raise ValueError("This overlay is only for the recorded ThinkPad DSDT revision")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / "dsdt.aml").write_bytes(table)
        (directory / "overlay.asl").write_bytes(
            Path(__file__).with_suffix(".asl").read_bytes()
        )
        subprocess.check_output(
            ["iasl", "overlay.asl"], cwd=directory, stderr=subprocess.STDOUT, timeout=10
        )
        return {
            "dsdt_sha256": TABLE,
            "simulated_gpio_pin": PIN,
            "cases": {identity: evaluate(directory, identity) for identity in CASES},
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dsdt", type=Path)
    print(json.dumps(replay(parser.parse_args().dsdt.read_bytes()), indent=2))
