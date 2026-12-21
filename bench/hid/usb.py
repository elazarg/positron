"""Hold out an independently implemented USB mouse on portable POSITRON."""

from __future__ import annotations

import argparse
import json
import struct
from hashlib import sha256

from bench.hid import binding, models
from bench.hid.firmware import BUTTON, FRAMES, STRIDE, X, Y

# No supplied button positions or order. Test all byte-aligned signed axes
# and every individual bit in the four-byte interrupt response.
FIELDS = tuple((i, width) for width in (8, 1) for i in range(0, 32, width))


def actions():
    for axis in (0, 1):
        for delta in (5, -5, 12, -12, 9, -9, 7, -7, 4, -4, 2, -2):
            yield (delta if axis == 0 else 0, delta if axis == 1 else 0, False)
    for i in range(12):
        yield (0, 0, i % 2 == 0)
    for _ in range(12):
        yield (0, 0, False)
    # Finish on Processor after moving 160 pixels from Bluetooth.
    for x, y in [
        (20, 6),
        (20, -6),
        (-5, 9),
        (20, -9),
        (25, 5),
        (20, -5),
        (-2, 9),
        (32, -9),
        (-14, 10),
        (12, -10),
        (8, 12),
        (-6, -12),
        (20, 6),
        (10, -6),
    ]:
        yield (x, y, False)
    yield (0, 0, True)
    yield (0, 0, False)


def responses(data):
    """Only completed interrupt reads from the disposable usb-mouse model."""
    if (
        len(data) < 24
        or data[:4] != bytes.fromhex("d4c3b2a1")
        or int.from_bytes(data[20:24], "little") != 220
    ):
        raise ValueError("Expected a little-endian QEMU USB capture")
    start = 24
    while start < len(data):
        if start + 16 > len(data):
            raise ValueError("Incomplete USB record")
        size, total = struct.unpack_from("<II", data, start + 8)
        start += 16
        record = data[start : start + size]
        if size < 64 or size != len(record) or size != total:
            raise ValueError("Incomplete USB payload")
        if record[8:11] == b"C\x01\x81":
            if struct.unpack_from("<iII", record, 28) != (0, 4, 68) or size != 68:
                raise ValueError("Unexpected mouse response")
            yield record[64:]
        start += size


def collect(accel):
    from bench.portable_boot.guest import guest
    from bench.portable_boot.observe import Screen, wait
    from tools import portable

    _, image, _, info = portable.distribution()
    with guest(image, accel, 1280, 800) as vm:
        wait(vm.capture, Screen.home, "portable startup", 35)
        path = vm.work / "mouse.pcap"
        vm.qmp.execute(
            "device_add",
            driver="usb-mouse",
            id="pointer",
            bus="usb.0",
            port="2",
            pcap=path.name,
        )
        wait(vm.capture, lambda s: s.card(2, "USB BOOT MOUSE"), "mouse discovery", 8)
        vm.click(90, 115)
        wait(vm.capture, lambda s: s.selected("BLUETOOTH"), "initial selection")
        before = list(responses(path.read_bytes()))
        for event in actions():
            vm.mouse(*event)
        wait(
            vm.capture,
            lambda s: s.selected("PROCESSOR") and s.card(2, "INPUT RECEIVED"),
            "final selection",
        )
        frames = list(responses(path.read_bytes()))[len(before) :]
        vm.no_writes(image)
        version = vm.qmp.execute("query-version")["qemu"]
    if len(frames) != FRAMES:
        raise ValueError(f"Expected 64 reports, received {len(frames)}")
    return {
        "accelerator": accel,
        "qemu": version,
        "efi_sha256": info["efi_sha256"],
        "mouse_sha256": info["drivers"][portable.MOUSE]["sha256"],
        "portable": info["version"],
        "start": "BLUETOOTH",
        "finish": "PROCESSOR",
        "disks_unchanged": True,
        "events": list(actions()),
        "reports": [p.hex() for p in frames],
    }


def load(raw):
    doc = json.loads(raw)
    frames = [bytes.fromhex(p) for p in doc["reports"]]
    if (
        len(frames) != FRAMES
        or any(len(p) != 4 for p in frames)
        or list(map(tuple, doc["events"])) != list(actions())
        or doc["start"] != "BLUETOOTH"
        or doc["finish"] != "PROCESSOR"
        or doc["disks_unchanged"] is not True
    ):
        raise ValueError("Invalid independent mouse trial")
    data = b"".join(p.ljust(STRIDE, b"\0") for p in frames[: models.CALIBRATE])
    return (
        sha256(raw).hexdigest(),
        tuple(models.observations(FIELDS, data)),
        frames[models.CALIBRATE :],
    )


def grade(trial, learner):
    digest, observations, future = trial
    guesses = []
    for (_, width), counts in zip(FIELDS, observations, strict=True):
        role = learner(counts)
        guesses.append(role if role in ((X, Y) if width == 8 else (BUTTON,)) else None)
    selection = binding.unique(guesses)
    if selection is None:
        return {"record_sha256": digest, "offsets": None, "future_matches": 0}
    x, y, b = (FIELDS[i][0] for i in selection)

    def decode(p):
        dx, dy = (struct.unpack_from("b", p, k // 8)[0] for k in (x, y))
        return (dx, dy, bool(p[b // 8] & (1 << (b % 8))))

    wanted = list(actions())[models.CALIBRATE :]
    matches = sum(decode(p) == target for p, target in zip(future, wanted, strict=True))
    return {"record_sha256": digest, "offsets": [x, y, b], "future_matches": matches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["kvm", "tcg"], required=True)
    args = parser.parse_args()
    print(json.dumps(collect(args.accel), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
