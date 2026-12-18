"""Build a bootable Predator dashboard locally. Never write to a device."""

import json
import tempfile
from hashlib import sha256
from pathlib import Path

from harness import x86_touch
from harness.cockpit import render, state
from tools import build_x86 as build
from tools import kloc, live_x86, touch_observer, touch_receiver, x86_media

OUTPUT = build.OUTPUT / "dashboard"
STARTUP = ("touch/startup.c", "touch/pairing.c", "touch/challenge.c", "touch/bundle.S")
DRIVER_SHA = "4f253b0303dc4710706c92fc796af4162c02a6bc9afd8ff967297ddaae9ad801"


def scene(pad):
    """No saved snapshot, connection claim or invented clock on a new boot."""
    hardware = [
        state.item("ble", "Bluetooth", "F2 for recovery", "active"),
        state.item("cpu", "Processor", "Native x86-64", "active"),
        state.item("usb", "USB host", "xHCI / Bluetooth", "active"),
        state.item("keys", "Keyboard", "Esc for local pad", "detected"),
        state.item("display", "Display", "1920 x 1080 / UEFI", "active"),
        state.item("wifi", "Wi-Fi", "Awaiting report", "unknown"),
    ]
    if pad:
        hardware.extend(
            [
                state.item("i2c", "I2C host", "Bus 1 / Synaptics", "active"),
                state.item("pad", "Touchpad", "06CB CD41 / HID", "detected"),
            ]
        )
    return b"".join(
        render.template(
            {
                "target": "Predator",
                "model": "Acer PH315-52 / boot profile",
                "generation": 13,
                "hardware": hardware,
                "link": "idle",
                "operator": "Operator",
                "now": "Running from USB",
                "detail": "The dashboard works offline",
                "next": "Bluetooth ready / Tab for stats",
                "beliefs": [
                    {
                        "state": "confirmed",
                        "title": "Generation 13",
                        "detail": "Signed runtime loaded from USB",
                    },
                    (
                        {
                            "state": "confirmed",
                            "title": "Touchpad identified",
                            "detail": "Synaptics HID on I2C 1",
                        }
                        if pad
                        else {
                            "state": "uncertain",
                            "title": "No touchpad report",
                            "detail": "Use keys 1-8 to select a device",
                        }
                    ),
                ],
            }
        )
    )


def layout_symbols(path):
    """All USB symbols, including local helpers used by the measured mouse."""
    symbols = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 4 and (
            parts[-1] == "drive.c.obj"
            or parts[1]
            in {"plot", "boot", "info", "font", "health", "ticks_per_ms", "sha256"}
        ):
            symbols[parts[1]] = int(parts[2], 16)
    if (
        not {"scratch", "poll", "command_drive", "wait_ticks", "info", "health"}
        <= symbols.keys()
    ):
        raise ValueError("Incomplete receiver layout map")
    return symbols


def line_count(counts):
    """The archived receiver, the startup inputs and distinct runtime sources."""
    base = json.loads(touch_observer.MANIFEST.read_text())
    current = {*STARTUP, *touch_observer.observer_sources(), "touch/control.c"}
    extra = sum(
        counts[str(Path("gate/x86") / name)]
        for name in current
        if base["sources"].get(name)
        != sha256((build.SOURCE / name).read_bytes()).hexdigest()
    )
    mouse = (build.ROOT / "tools/mouse_bytes.py").read_text().splitlines()
    return base["lines"] + extra + len(mouse)


def assemble(tmp, key):
    original = touch_receiver.rebuild(tmp)
    parts = {"layout": scene(False), "with_pad": scene(True)}
    inputs = {"receiver": sha256(original).hexdigest()}
    # Only replace the initial call. The archived HCI loop still calls
    # rekey() for local takeover and explicit F2 recovery.
    console = tmp / "source/ble/console.c"
    boot = b"    rekey();\n    radio_loop();"
    source = console.read_bytes()
    if source.count(boot) != 1:
        raise ValueError("Unexpected boot key hook")
    console.write_bytes(source.replace(boot, boot.replace(b"rekey", b"first_key")))
    inputs["boot_console"] = sha256(console.read_bytes()).hexdigest()
    for unit in STARTUP:
        data = (build.SOURCE / unit).read_bytes()
        (tmp / "source" / unit).write_bytes(data)
        inputs[unit] = sha256(data).hexdigest()
    for name, generation, expected in (
        ("driver", 6, DRIVER_SHA),
        ("workspace", 13, touch_observer.GEN13_SHA),
    ):
        raw, _ = touch_observer.unsigned(generation)
        header = raw[: live_x86.HEADER.size]
        body = raw[len(header) :]
        magic, version, size, entry, reserved, digest = live_x86.HEADER.unpack(header)
        if (
            magic != b"POSLIVE1"
            or version != generation
            or reserved
            or not 0 <= entry < size == len(body) <= live_x86.BANK
            or sha256(body).digest() != digest
            or digest.hex() != expected
        ):
            raise ValueError(f"Unexpected generation {generation} build")
        inputs[name] = sha256(raw).hexdigest()
        parts[name] = header + live_x86.sign(key, header) + body
    for name in ("layout", "with_pad"):
        inputs[name] = sha256(parts[name]).hexdigest()
    source_id = build.source_id(inputs)
    if source_id != touch_observer.PAIRED_SOURCE:
        raise ValueError(f"Review new dashboard receiver inputs ({source_id})")
    lines = line_count(kloc.count_tree(str(build.SOURCE)))
    if lines > kloc.BUDGETS["stage2"]:
        raise ValueError(f"Dashboard boot exceeds 4,000 lines ({lines})")
    sizes = []
    for name, data in parts.items():
        (tmp / name).write_bytes(data)
        sizes.append(f"-D{name.upper()}_SIZE={len(data)}")
    touch_receiver.link(
        tmp,
        source_id,
        name="dashboard",
        overrides={
            "ble/hci.c": ("ble/hci.c", ["-Dkeyboard_step=desktop_step"]),
            "ble/console.c": ("touch/pairing.c", []),
            "ble/att.c": ("ble/att.c", ["-Dexchange=provisioned"]),
            "ble/tones.c": ("touch/challenge.c", []),
            "touch/session.c": ("touch/startup.c", sizes),
        },
        additional=("touch/bundle.S",),
    )
    if layout_symbols(tmp / "loader.map") != layout_symbols(tmp / "dashboard.map"):
        raise ValueError("Dashboard requires the measured receiver layout")
    loader = (tmp / "dashboard.efi").read_bytes()
    if any(loader.count(data) != 1 for data in parts.values()):
        raise ValueError("Missing or duplicated dashboard boot input")
    x86_media.verify(x86_media.build(loader))
    return loader, {
        "receiver": source_id,
        "inputs": inputs,
        "lines": lines,
        "generation": 13,
        "runtime_sha256": touch_observer.GEN13_SHA,
        "driver_sha256": DRIVER_SHA,
        "efi_bytes": len(loader),
        "efi_sha256": sha256(loader).hexdigest(),
    }


def main():
    with tempfile.TemporaryDirectory() as tmp:
        loader, record = assemble(Path(tmp), x86_touch.key_path())
    path = OUTPUT / x86_media.PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(loader)
    (OUTPUT / "manifest.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
