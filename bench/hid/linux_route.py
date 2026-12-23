"""Read Linux's existing ACPI and interrupt associations for known I2C pads."""

import json
from pathlib import Path

from .linux_pad import observe


def interrupt_sources(client, root):
    matches = []
    for entry in sorted(root.glob("[0-9]*")):
        try:
            names = (entry / "actions").read_text().strip().split(",")
            if client not in {name.strip() for name in names}:
                continue
            matches.append(
                {
                    "chip": (entry / "chip_name").read_text().strip(),
                    "hardware_irq": int((entry / "hwirq").read_text()),
                    "trigger": (entry / "type").read_text().strip(),
                    "shared": len(names) != 1,
                }
            )
        except (OSError, ValueError):
            # IRQ registrations can disappear between reads.
            continue
    return matches


def association(device, root):
    record = observe(device)
    if not record:
        return None
    client = device.resolve(strict=True).parent
    firmware = (client / "firmware_node").resolve(strict=True)
    if (firmware / "physical_node").resolve(strict=True) != client:
        raise ValueError("Inconsistent I2C client association")
    controller = (client.parent / "firmware_node").resolve(strict=True)
    pci = next(
        (
            p
            for p in client.parents
            if (p / "subsystem").resolve().name == "pci"
            and (p / "firmware_node").resolve() == controller
        ),
        None,
    )
    return {
        "descriptor": record["descriptor"],
        "controller": (controller / "path").read_text().strip(),
        "pci": pci.name if pci else None,
        "device": (firmware / "path").read_text().strip(),
        "compatible": (firmware / "cid").read_text().split(),
        "interrupts": interrupt_sources((client / "name").read_text().strip(), root),
    }


def main():
    devices = Path("/sys/bus/hid/devices").glob("0018:*")
    records = [
        record for d in devices if (record := association(d, Path("/sys/kernel/irq")))
    ]
    if not records:
        raise SystemExit("No matching I2C HID device found")
    print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
