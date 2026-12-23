"""Correlate a known pad's Linux interrupt count with controller power. No input reads."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from .linux_route import association


def text(path):
    return path.read_text().strip()


def locate(sys=Path("/sys")):
    root = sys / "kernel/irq"
    devices = sys / "bus/hid/devices"
    found = []
    for hid in devices.glob("0018:*"):
        record = association(hid, root)
        if not record or not record["pci"] or len(record["interrupts"]) != 1:
            continue
        signal = record["interrupts"][0]
        if signal["shared"] or signal["trigger"] != "level":
            continue
        client = text(hid.resolve().parent / "name")
        (irq,) = [
            i
            for i in root.glob("[0-9]*")
            if (i / "actions").is_file() and text(i / "actions") == client
        ]
        if int(text(irq / "hwirq")) != signal["hardware_irq"]:
            raise ValueError("Interrupt assignment changed")
        found.append((record, irq, client))
    if len(found) != 1:
        raise ValueError("Need one known I2C pad with a dedicated level IRQ")
    record, irq, client = found[0]
    chips = list((sys / "bus/gpio/devices").glob("gpiochip*"))
    if len(chips) == 1:
        chip = chips[0]
        node = chip / "firmware_node"
        record["gpio"] = {
            "path": text(node / "path"),
            "id": text(node / "hid"),
            "driver": (chip.resolve().parent / "driver").resolve(strict=True).name,
            "lines": int(
                text(
                    sys / "class/gpio" / chip.name.replace("gpiochip", "chip") / "ngpio"
                )
            ),
        }
    return record, irq, client, sys / "bus/pci/devices" / record["pci"]


def sample(irq, pci):
    count = sum(int(v) for v in text(irq / "per_cpu_count").split(","))
    return count, text(pci / "power_state"), text(pci / "power/runtime_status")


def measure(stop):
    record, irq, client, pci = locate()
    start = time.monotonic()
    first = previous = sample(irq, pci)
    states = Counter()
    active = Counter()
    changed = Counter()
    while not stop(time.monotonic() - start):
        time.sleep(0.04)
        current = sample(irq, pci)
        delta = current[0] - previous[0]
        if delta < 0:
            raise ValueError("IRQ count reset")
        if delta:
            changed[current[1]] += 1
        states[current[1]] += 1
        active[current[2]] += 1
        previous = current
    if (
        text(irq / "actions") != client
        or int(text(irq / "hwirq")) != record["interrupts"][0]["hardware_irq"]
    ):
        raise ValueError("Interrupt assignment changed")
    return {
        "source": record,
        "sample": {
            "duration_ms": round((time.monotonic() - start) * 1000),
            "interrupts": previous[0] - first[0],
            "controller_pci_samples": dict(states),
            "controller_runtime_samples": dict(active),
            "irq_change_intervals_by_end_state": dict(changed),
            "start": first[1],
            "end": previous[1],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=int, choices=range(1, 121), metavar="SECONDS")
    args = parser.parse_args()
    print(json.dumps(measure(lambda elapsed: elapsed >= args.seconds), indent=2))


if __name__ == "__main__":
    main()
