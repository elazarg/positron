"""Build a bootable dashboard for Predator and ThinkPad. Never write to a device."""

import argparse
import json
import tempfile
from hashlib import sha256
from pathlib import Path

from harness import x86_touch
from harness.cockpit import render, state
from tools import build_x86 as build
from tools import (
    kloc,
    live_x86,
    mouse_bytes,
    touch_observer,
    touch_receiver,
    usb_programs,
    x86_media,
)

OUTPUT = build.OUTPUT / "dashboard"
PRELOAD_OUTPUT = build.OUTPUT / "dashboard-preload"
PAIRED_REV = "a1ec337b2e84bc7cb4589acdd37598b1066c613e"
PRELOAD_REV = "d87a543427f13718821a77ff3d0e7867ce7963c7"
PAIRED_MANIFEST = touch_observer.MANIFEST.parent / "dashboard-pairing.json"
PAIRED = ("touch/startup.c", "touch/pairing.c", "touch/challenge.c", "touch/bundle.S")
STARTUP = (
    *PAIRED,
    "touch/preload.h",
    "touch/slot.S",
    "touch/transition.h",
    "touch/session.c",
)
DRIVER_SHA = "4f253b0303dc4710706c92fc796af4162c02a6bc9afd8ff967297ddaae9ad801"


def scene(pad, *, preload=False, thinkpad=False, generation=13):
    """No saved snapshot, connection claim or invented clock on a new boot."""
    if thinkpad and pad:
        raise ValueError("No Predator touchpad on the ThinkPad profile")
    if generation not in (13, 16, 17):
        raise ValueError("Unknown boot dashboard")
    notebook = generation != 13
    display = "1080-row viewport" if thinkpad else "1920 x 1080 / UEFI"
    wifi = "Awaiting report"
    if preload:
        wifi = "Intel CNVi / offline" if thinkpad else "9560 FW on USB / offline"
    hardware = [
        state.item("ble", "Bluetooth", "F2 for recovery", "active"),
        state.item("cpu", "Processor", "Native x86-64", "active"),
        state.item("usb", "USB host", "xHCI / Bluetooth", "active"),
        state.item(
            "keys",
            "Keyboard",
            "N note / Esc pad" if notebook else "Esc for local pad",
            "detected",
        ),
        state.item("display", "Display", display, "active"),
        state.item("wifi", "Wi-Fi", wifi, "unknown"),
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
                "target": "ThinkPad" if thinkpad else "Predator",
                "model": "X1 Carbon Gen 12 / USB boot"
                if thinkpad
                else "Acer PH315-52 / boot profile",
                "generation": generation,
                "hardware": hardware,
                "link": "idle",
                "operator": "Operator",
                "now": "Running from USB",
                "detail": "The dashboard works offline",
                "next": "N for a note / Tab for stats"
                if notebook
                else "Bluetooth ready / Tab for stats",
                "beliefs": [
                    {
                        "state": "confirmed",
                        "title": f"Generation {generation}",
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
                            "title": "No touchpad driver"
                            if thinkpad
                            else "No touchpad report",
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
            in {
                "plot",
                "boot",
                "info",
                "font",
                "health",
                "ticks_per_ms",
                "sha256",
                "usb_caps",
            }
        ):
            symbols[parts[1]] = int(parts[2], 16)
    if (
        not {"scratch", "poll", "command_drive", "wait_ticks", "info", "health"}
        <= symbols.keys()
    ):
        raise ValueError("Incomplete receiver layout map")
    return symbols


def release_inputs(preload):
    if preload:
        record = json.loads(usb_programs.MANIFEST.read_bytes())
        expected = touch_observer.PRELOAD_SOURCE
    else:
        record = json.loads(PAIRED_MANIFEST.read_bytes())["build"]
        expected = touch_observer.PAIRED_SOURCE
    inputs = record["inputs"]
    if record["receiver"] != expected or build.source_id(inputs) != expected:
        raise ValueError("Unexpected dashboard release inputs")
    return inputs


def prepared_inventory(tmp, *, preload):
    """Count each distinct (path, bytes) once across the configured images."""
    base = json.loads(touch_observer.MANIFEST.read_bytes())["sources"]
    inputs = release_inputs(preload)
    startup = STARTUP if preload else PAIRED
    expected = base | {name: inputs[name] for name in startup}
    expected["ble/console.c"] = inputs["boot_console"]
    root = tmp / "source"
    boot = {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }
    if {name: sha256(data).hexdigest() for name, data in boot.items()} != expected:
        raise ValueError("Unexpected configured boot sources")

    # The embedded generation 6 driver has a different control.c from
    # the receiver. Its remaining inputs are shared with the receiver.
    observations = json.loads(
        touch_observer.MANIFEST.with_name("predator.json").read_bytes()
    )
    (driver_record,) = (
        row for row in observations["updates"] if row["generation"] == 6
    )
    driver = touch_observer.driver_sources()
    driver_pins = {name: base[name] for name in touch_observer.DRIVER_UNITS}
    driver_pins["touch/control.c"] = driver_record["control_source_sha256"]
    if (
        driver_record["body_sha256"] != DRIVER_SHA
        or {name: sha256(data).hexdigest() for name, data in driver.items()}
        != driver_pins
    ):
        raise ValueError("Unexpected embedded driver inputs")

    runtime = touch_observer.measured_sources(13)
    record = json.loads(
        touch_observer.MANIFEST.with_name("physical13.json").read_bytes()
    )["build"]
    if (
        runtime.keys() != record["sources"].keys()
        or sha256(mouse_bytes.mouse_bytes()).hexdigest() != record["mouse_sha256"]
    ):
        raise ValueError("Unexpected generation 13 sources or mouse")
    groups = {
        "receiver": kloc.native_lines(boot.items()),
        "driver": kloc.native_lines(driver.items() - boot.items()),
        "runtime": kloc.native_lines(runtime.items() - boot.items() - driver.items()),
        "mouse": {
            "tools/mouse_bytes.py": len(
                Path(mouse_bytes.__file__).read_bytes().splitlines()
            )
        },
    }
    return groups | {"total": sum(sum(files.values()) for files in groups.values())}


def line_inventory(*, preload=True):
    """Recreate the link inputs without a compiler, signing key or firmware."""
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        touch_receiver.source_tree(tmp)
        configure(tmp, preload=preload)
        return prepared_inventory(tmp, preload=preload)


def sources(preload):
    inputs = release_inputs(preload)
    if preload:
        # This is also the basis of the installed desktop images. A change
        # to today's receiver must not rewrite their measured session ABI.
        for unit in STARTUP:
            path = build.SOURCE / unit
            data = path.read_bytes() if path.is_file() else None
            if data is None or sha256(data).hexdigest() != inputs[unit]:
                data = touch_receiver.archived(PRELOAD_REV, unit, inputs[unit])
            yield unit, data
    else:
        # Reproduce the original, firmware-independent guest without keeping
        # a second copy of its sources or EFI in the tree.
        for unit in PAIRED:
            yield unit, touch_receiver.archived(PAIRED_REV, unit, inputs[unit])


def preload_parts(tmp, firmware):
    from bench.wifi_probe import PREDATOR
    from tools import x86_radio

    image = x86_radio.checked_input(firmware, *PREDATOR)
    work = tmp / "programs"
    work.mkdir()
    catalog, programs = usb_programs.pack(usb_programs.templates(work, image))
    return {
        "thinkpad": scene(False, preload=True, thinkpad=True),
        "firmware": image,
        "catalog": catalog,
    }, programs


def configure(tmp, *, preload):
    """Prepare the same receiver sources for linking and independent line checks."""
    # Only replace the initial call. The archived HCI loop still calls
    # rekey() for local takeover and explicit F2 recovery.
    console = tmp / "source/ble/console.c"
    boot = b"    rekey();\n    radio_loop();"
    source = console.read_bytes()
    if source.count(boot) != 1:
        raise ValueError("Unexpected boot key hook")
    console.write_bytes(source.replace(boot, boot.replace(b"rekey", b"first_key")))
    inputs = {"boot_console": sha256(console.read_bytes()).hexdigest()}
    for unit, data in sources(preload):
        (tmp / "source" / unit).write_bytes(data)
        inputs[unit] = sha256(data).hexdigest()
    return inputs


def assemble(tmp, key, *, preload=False, firmware=Path("/lib/firmware")):
    original = touch_receiver.rebuild(tmp)
    parts = {
        "layout": scene(False, preload=preload),
        "with_pad": scene(True, preload=preload),
    }
    extra = {}
    if preload:
        additions, programs = preload_parts(tmp, firmware)
        parts.update(additions)
        extra = {
            "programs": programs,
            "catalog_bytes": len(parts["catalog"]),
            "firmware_bytes": len(parts["firmware"]),
        }
    inputs = {"receiver": sha256(original).hexdigest()}
    inputs.update(configure(tmp, preload=preload))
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
    for name, data in parts.items():
        if name not in inputs:
            inputs[name] = sha256(data).hexdigest()
    source_id = build.source_id(inputs)
    expected = (
        touch_observer.PRELOAD_SOURCE if preload else touch_observer.PAIRED_SOURCE
    )
    if source_id != expected:
        raise ValueError(f"Review new dashboard receiver inputs ({source_id})")
    lines = prepared_inventory(tmp, preload=preload)["total"]
    if lines > kloc.BUDGETS["stage2"]:
        raise ValueError(f"Dashboard boot exceeds 4,000 lines ({lines})")
    loader = link(tmp, source_id, parts, programs if preload else None)
    return loader, {
        **extra,
        "receiver": source_id,
        "inputs": inputs,
        "lines": lines,
        "generation": 13,
        "runtime_sha256": touch_observer.GEN13_SHA,
        "driver_sha256": DRIVER_SHA,
        "efi_bytes": len(loader),
        "efi_sha256": sha256(loader).hexdigest(),
    }


def link(tmp, source_id, parts, programs, *, control=None, console="touch/pairing.c"):
    """Keep the measured loader, placement and media checks for both boots."""
    preload = programs is not None
    sizes = []
    if preload:
        sizes.append(f"-DCATALOG_COUNT={max(map(int, programs)) + 1}")
    for name, data in parts.items():
        (tmp / name).write_bytes(data)
        sizes.append(f"-D{name.upper()}_SIZE={len(data)}")
    touch_receiver.link(
        tmp,
        source_id,
        name="dashboard",
        overrides={
            "ble/hci.c": ("ble/hci.c", ["-Dkeyboard_step=desktop_step"]),
            "ble/console.c": (console, []),
            "ble/att.c": ("ble/att.c", ["-Dexchange=provisioned"]),
            "ble/tones.c": ("touch/challenge.c", []),
            "touch/session.c": ("touch/startup.c", sizes),
            **({"touch/control.c": (control, [])} if control else {}),
        },
        additional=("touch/bundle.S",),
        session_slot=preload,
    )
    if layout_symbols(tmp / "loader.map") != layout_symbols(tmp / "dashboard.map"):
        raise ValueError("Dashboard requires the measured receiver layout")
    # Version 72 verifies the read-only firmware copy at this RVA on
    # the service receiver before it enables a writable paging workspace.
    if preload:
        addresses = [
            int(fields[2], 16)
            for line in (tmp / "dashboard.map").read_text().splitlines()
            if len(fields := line.split()) >= 3 and fields[1] == "firmware"
        ]
        if addresses != [0x1407078FC]:
            raise ValueError("Unexpected firmware location in the service receiver")
    loader = (tmp / "dashboard.efi").read_bytes()
    if any(loader.count(data) != 1 for data in parts.values()):
        raise ValueError("Missing or duplicated dashboard boot input")
    x86_media.verify(x86_media.build(loader))
    return loader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preload",
        action="store_true",
        help="include both laptop profiles, 9560 firmware and unsigned program templates",
    )
    parser.add_argument("--firmware", type=Path, default=Path("/lib/firmware"))
    args = parser.parse_args()
    output = PRELOAD_OUTPUT if args.preload else OUTPUT
    with tempfile.TemporaryDirectory() as tmp:
        loader, record = assemble(
            Path(tmp),
            x86_touch.key_path(),
            preload=args.preload,
            firmware=args.firmware,
        )
    path = output / x86_media.PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(loader)
    (output / "manifest.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
