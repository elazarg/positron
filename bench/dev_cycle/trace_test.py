"""Exercise the development map and its pointer view in disposable guests."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from bench.portable_boot.guest import guest
from bench.portable_boot.observe import CYAN, WHITE, Screen, wait
from bench.portable_boot.pointers import ink, stimulus
from tools import build_x86, kloc, portable, touch_media, x86_media

from . import startup


def fixture(name="trace_fixture.c"):
    units = portable.workspace_units(portable.inputs())
    units["pins.c"] = portable._pins(b"", b"")
    for path in (Path(__file__).with_name(name), *startup.TRACE):
        units[path.relative_to(build_x86.ROOT).as_posix()] = path.read_bytes()
    lines = sum(kloc.native_lines(units.items()).values())
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError("Oversized fixture")
    app = portable._compile(units, entry="fixture_main", included=startup.INCLUDED)
    return x86_media.build(app), {"lines": lines, "efi": sha256(app).hexdigest()}


def trace(screen):
    return screen.says(184, 16, "POINTER TRACE", CYAN)


def exercise(raw, accel, out, synthetic):
    pointing = () if synthetic else ("usb-tablet,bus=usb.0",)
    with guest(raw, accel, 1024, 768, keyboard="usb", pointing=pointing) as vm:
        wait(vm.capture, Screen.home, "map", 35)
        vm.press("esc", "t", "esc")
        wait(vm.capture, Screen.home, "map after note")
        result = {
            "accelerator": accel,
            "source": "fixture" if synthetic else "usb-tablet",
        }
        if synthetic:
            locations = [(0, 0), (479, 0), (0, 299), (479, 299), (0, 0)]
            for index, (x, y) in enumerate(locations):
                vm.press("f" + str(5 + index))
                wait(
                    vm.capture, lambda s, x=x, y=y: ink(s, x, y, WHITE), "map location"
                )
            result["positions"] = locations
        vm.press("0")
        wait(vm.capture, lambda s: s.selected("Ready offline"), "clear map selection")
        vm.press("t")
        wait(vm.capture, trace, "trace")
        if synthetic:
            vm.press("f5", "f6", "f7", "f8", "f9", "f10")

            def four(s):
                return (
                    s.says(370, 49, "65536   32768")
                    and s.says(326, 308, "2000   2000")
                    and s.says(74, 111, "0   0")
                    and s.says(386, 111, "-17   23")
                    and s.says(106, 280, "2")
                    and s.says(160, 280, "2")
                    and all(
                        s.says(x, 385 + 53 * i, pair)
                        for x in (320, 640)
                        for i, pair in enumerate(
                            ("1000   1000", "0   1000", "1000   0", "0   0")
                        )
                    )
                )

            wait(vm.capture, four, "four matching pairs and relative motion")
            result["motion"] = [-17, 23]
            result["counts_per_mm"] = [65536, 32768]
        else:
            stimulus(vm, True)
            wait(vm.capture, lambda s: s.says(16, 385, "USB DRIVER"), "USB click")
        vm.press("spc")
        wait(vm.capture, lambda s: s.says(886, 16, "HELD", "ffca75"), "hold")
        vm.press("i")
        wait(
            vm.capture,
            lambda s: (
                s.says(184, 16, "I2C INVENTORY", CYAN)
                and s.says(16, 52, "Endpoints  0")
            ),
            "empty inventory",
        )
        vm.press("i")
        wait(
            vm.capture,
            lambda s: s.says(886, 16, "HELD", "ffca75"),
            "held after inventory",
        )
        result["no_endpoints"] = True
        if synthetic:
            vm.press("f11")
            wait(vm.capture, four, "held frame")
            if accel == "kvm":
                vm.save(out / "held.png")
        vm.press("r")
        wait(
            vm.capture,
            lambda s: s.says(16, 353, "Waiting for a primary press.", "91b1c3"),
            "clear",
        )
        if synthetic:
            vm.press("f11")
            wait(
                vm.capture,
                lambda s: s.says(320, 385, "1345   1678") and s.says(640, 385, "0   0"),
                "zero release",
            )
            result["zero_release"] = [[1345, 1678], [0, 0]]
        vm.press("esc")
        wait(
            vm.capture,
            lambda s: s.home() and s.selected("Ready offline"),
            "return without selection",
        )
        vm.press("esc")
        wait(vm.capture, lambda s: s.note("t "), "retained note")
        vm.no_writes(raw)
        return result | {
            "hold_clear_return": True,
            "draft": "t",
            "writes_or_discards": 0,
        }


def inventory(raw, accel, out):
    with guest(raw, accel, 1024, 768, keyboard="usb") as vm:
        wait(vm.capture, Screen.home, "inventory map", 35)
        vm.press("t", "i")

        def recorded(s):
            return (
                s.says(184, 16, "I2C INVENTORY", CYAN)
                and s.says(16, 52, "Endpoints  1")
                and s.says(95, 120, "0x2C")
                and s.says(350, 120, "BOUND")
                and s.says(16, 354, "0000:00:15.0")
                and s.says(210, 354, "1234:5678")
                and s.says(490, 354, "1")
            )

        wait(
            vm.capture,
            lambda s: recorded(s) and s.says(350, 354, "D3hot"),
            "suspended controller",
        )
        if accel == "kvm":
            vm.save(out / "inventory.png")
        vm.press("r")
        wait(
            vm.capture,
            lambda s: recorded(s) and s.says(350, 354, "D0"),
            "updated power",
        )
        vm.press("esc")
        wait(vm.capture, Screen.home, "back to map")
        vm.no_writes(raw)
        return {
            "accelerator": accel,
            "address": 44,
            "ownership": "BOUND",
            "pci_power": ["D3hot", "D0"],
            "writes_or_discards": 0,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--candidate", action="store_true")
    source.add_argument("--readback", type=Path)
    parser.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args()
    from . import medium

    args.out.mkdir()
    if args.candidate:
        _, _, public, entry = medium.prepared(args.backup.resolve())
    else:
        public, _, entry = medium.run(args.readback, args.backup, "check")
    raw = x86_media.build(
        public[touch_media.BOOT],
        drivers=[
            (portable.MOUSE_FILE, public[portable.MOUSE]),
            (portable.NATIVE_FILE, public[portable.NATIVE]),
        ],
    )
    fake, meta = fixture()
    bus, bus_meta = fixture("i2c_fixture.c")
    data = {
        "entry": entry["sha256"],
        "fixture": meta,
        "bus_fixture": bus_meta,
        "inventory": [inventory(bus, a, args.out) for a in ("kvm", "tcg")],
        "runs": [
            exercise(image, accel, args.out, synthetic)
            for image, synthetic in ((fake, True), (raw, False))
            for accel in ("kvm", "tcg")
        ],
    }
    data["inventory_picture"] = sha256(
        (args.out / "inventory.png").read_bytes()
    ).hexdigest()
    data["picture"] = sha256((args.out / "held.png").read_bytes()).hexdigest()
    (args.out / "runs.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
