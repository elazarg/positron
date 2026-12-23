"""Exercise evaluated ACPI resources at the guest platform boundary."""

import argparse
import json
from pathlib import Path

from tools import kloc, portable

from . import pad, route

RESULTS = pad.ROOT / "bench/results/hid-transfer/i2c-v3"

# Independent expectations for the simulated bus. Only the first device
# is installed. Alternate firmware rows exercise routing with invented HID.
MODELS = {
    "2C2F:0028": ("thinkpad", 0x2C, 1),
    "06CB:CFA8": ("packed", 0x2C, 0x20),
    "04F3:32B5": ("packed", 0x15, 1),
}


def firmware():
    return json.loads((RESULTS / "firmware.json").read_text())


def data(identity):
    record = firmware()["cases"][identity]
    if record["matched"] != 1 or record["compatible"] != "PNP0C50":
        raise ValueError("Firmware did not select a HID-over-I2C device")
    crs = bytes.fromhex(record["resources"])
    dsm = record["descriptor"]
    if not isinstance(dsm, int) or not 0 < dsm < 65536:
        raise ValueError("Missing HID descriptor address")
    return (
        f'static const char compatible[] = "{record["compatible"]}";\n'
        f"static const u8 resources[] = {{{','.join(map(str, crs))}}};\n"
        f"static const u64 descriptor_result = {dsm};\n"
        f"static const u32 model_address = {MODELS[identity][1]};\n"
    ).encode()


def sources(identity, driver=b""):
    name, _, reg = MODELS[identity]
    units = route.sources(name, driver)
    units["bench/hid/packets.h"] = pad.header(name, descriptor_register=reg)
    units["bench/hid/resources_data.h"] = data(identity)
    for path in (pad.CORE / "resources.h", pad.HERE / "acpi_vm.c"):
        units[path.relative_to(pad.ROOT).as_posix()] = path.read_bytes()
    if pad.size(units) > kloc.BUDGETS["stage1"]:
        raise ValueError("ACPI guest over budget")
    return units


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    units = route.sources()
    driver = portable._compile(units, driver=True, entry="pad_main")
    results = {"driver": route.record(units, driver), "platforms": {}}
    for identity, (name, _, _) in MODELS.items():
        print(identity, flush=True)
        item = route.exercise(sources(identity, driver), driver, name, acpi=True)
        item["reports"] = name
        results["platforms"][identity] = item
    (args.out / "runs.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
