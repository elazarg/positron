"""Distinguish a firmware pointer service from a working pointer on disposable PCs."""

import argparse
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from bench.portable_boot.guest import BOARDS, guest
from bench.portable_boot.observe import CYAN, GREEN, WHITE, Screen, wait
from harness.x86_boot import OVMF
from tools import build_x86, kloc, portable, x86_media

MOUSE = ("usb-mouse,bus=usb.0",)
SECOND_BOARD = ("pc", "nec-usb-xhci", "virtio-vga")
DEVICES = {
    "none": (),
    "ps2": (),
    "usb-mouse": MOUSE,
    "nec-mouse": MOUSE,
    "without-driver": MOUSE,
    "hub-mouse": ("usb-hub,bus=usb.0,port=3", "usb-mouse,bus=usb.0,port=3.1"),
    "usb-tablet": ("usb-tablet,bus=usb.0",),
    "virtio-mouse": ("virtio-mouse-pci",),
    "virtio-tablet": ("virtio-tablet-pci",),
}
FIXTURES = {"absolute": (1024, 768), "absolute-scaled": (1280, 720)}


def fixture(source="absolute.c", *, mouse=b""):
    files = portable.workspace_units(portable.inputs())
    files["pins.c"] = portable._pins(mouse, b"")
    path = Path(__file__).with_name(source)
    files[path.relative_to(build_x86.ROOT).as_posix()] = path.read_bytes()
    lines = sum(kloc.native_lines(files.items()).values())
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError("Oversized fixture")
    app = portable._compile(
        files, entry="fixture_main", included=("gate/x86/portable/main.c",)
    )
    drivers = [(portable.MOUSE_FILE, mouse)] if mouse else []
    return x86_media.build(app, drivers=drivers), {
        "lines": lines,
        "source": sha256(path.read_bytes()).hexdigest(),
        "efi": sha256(app).hexdigest(),
    }


def card(screen):
    for label in (
        "INPUT SERVICE",
        "USB BOOT MOUSE",
        "USB ABSOLUTE",
        "INPUT RECEIVED",
        "NOT REPORTED",
    ):
        if screen.card(2, label):
            return label
    raise ValueError("Unreadable pointer card")


def stimulus(vm, absolute):
    if not absolute:
        vm.click(90, 110)
        return
    # QEMU absolute axes span 0..32767. This is inside Bluetooth with margins.
    for pressed in (True, False):
        events = [
            {"type": "abs", "data": {"axis": axis, "value": v}}
            for axis, v in (("x", 4096), ("y", 8192))
        ]
        events.append({"type": "btn", "data": {"button": "left", "down": pressed}})
        vm.qmp.execute("input-send-event", events=events)
        time.sleep(0.2)


def ink(screen, x, y, color):
    # A pixel inside the arrow, away from its outline.
    i = 3 * (
        (screen.top + (y + 4) * screen.scale) * screen.width
        + screen.left
        + (x + 1) * screen.scale
    )
    return screen.pixels[i : i + 3] == bytes.fromhex(color)


def absolute_sequence(vm, out):
    def press():
        vm.press("f5")
        wait(
            vm.capture,
            lambda s: ink(s, 310, 110, GREEN) and s.card(2, "INPUT RECEIVED"),
            "contact",
        )

    press()
    vm.press("f6")
    wait(
        vm.capture,
        lambda s: s.selected("PROCESSOR") and ink(s, 310, 110, WHITE),
        "same-position tap",
    )
    vm.press("0")
    wait(vm.capture, lambda s: s.selected("Ready offline"), "clear selection")
    press()
    vm.press("f7")
    wait(
        vm.capture,
        lambda s: s.selected("Ready offline") and ink(s, 0, 0, WHITE),
        "release at zero",
    )
    if out:
        vm.save(out / "origin.png")
    vm.press("r")
    wait(
        vm.capture,
        lambda s: s.home() and card(s) == "INPUT SERVICE" and not ink(s, 0, 0, WHITE),
        "refresh",
    )
    return {
        "same_position": "PROCESSOR",
        "zero_release": "origin without click",
        "refresh": "hidden",
    }


def driver_status(vm):
    vm.press("d")

    def label(screen):
        y = 97 + (screen.h - 360) // 5
        for name, color in (("Active", GREEN), ("Available", CYAN)):
            if screen.says(268, y, name, color, 2):
                return name
        return None

    visible = wait(vm.capture, label, "USB driver status")
    vm.press("esc")
    wait(vm.capture, Screen.home, "back from drivers")
    return label(visible)


def exercise(image, accel, name, out, *, firmware_pc=None, rom=None):
    keyboard = "i8042" if name == "ps2" else "usb"
    size = (1280, 800) if name == "nec-mouse" else FIXTURES.get(name, (1024, 768))
    board = SECOND_BOARD if name == "nec-mouse" else BOARDS["q35"]
    if firmware_pc:
        board, size = firmware_pc, (1280, 1024)
    with guest(
        image,
        accel,
        *size,
        board=board,
        rom=rom,
        keyboard=keyboard,
        pointing=DEVICES.get(name, ()),
    ) as vm:
        first = wait(vm.capture, Screen.home, "map", 35)
        if (first.width, first.height) != size:
            raise ValueError(
                f"{name} framebuffer {first.width}x{first.height}, expected {size}"
            )
        devices = vm.qmp.execute("query-mice")
        row = {
            "accelerator": accel,
            "profile": name,
            "screen": list(size),
            "keyboard": keyboard,
            "board": board,
            "initial": card(first),
        }
        if firmware_pc:
            row["firmware"] = "U-Boot" if rom else "OVMF"
            row["mouse_driver"] = driver_status(vm)
        vm.press("esc", "s", "u", "n", "esc")
        wait(vm.capture, Screen.home, "return from note")
        if name in FIXTURES:
            row.update(
                absolute_sequence(
                    vm, out if accel == "kvm" and name == "absolute-scaled" else None
                )
            )
        else:
            if name == "none":
                if devices:
                    raise ValueError("No-pointer control has a pointer")
                row["device"] = None
            else:
                if (
                    len(devices) != 1
                    or not devices[0]["current"]
                    or devices[0]["absolute"] != name.endswith("tablet")
                ):
                    raise ValueError(f"Unexpected QEMU pointer {devices}")
                row["device"] = devices[0]["name"]
                stimulus(vm, devices[0]["absolute"])
            time.sleep(0.5)
            end = Screen(vm.capture())
            if not end.home():
                raise ValueError("Lost the map")
            row.update(after=card(end), click=end.selected("BLUETOOTH"))
            if (
                rom is None
                and name in ("usb-mouse", "hub-mouse", "nec-mouse", "usb-tablet")
                and not row["click"]
            ):
                raise ValueError("Missing USB positive control")
        vm.press("r", "2")
        wait(vm.capture, lambda s: s.selected("PROCESSOR"), "keyboard fallback")
        vm.press("esc", *"rise")
        wait(vm.capture, lambda s: s.note("sunrise "), "draft survived")
        vm.no_writes(image)
        row.update(draft="sunrise", disk_writes_or_discards=0)
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    app, image, _, meta = portable.distribution()
    bare = x86_media.build(app)
    synthetic, info = fixture()
    variants = {name: synthetic for name in FIXTURES}
    variants["without-driver"] = bare
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [
            pool.submit(exercise, variants.get(n, image), a, n, args.out)
            for n in (*FIXTURES, *DEVICES)
            for a in ("kvm", "tcg")
        ]
        runs = [j.result() for j in jobs]
    record = {
        "qemu": subprocess.check_output(
            ["qemu-system-x86_64", "-version"], text=True
        ).splitlines()[0],
        "ovmf": sha256((OVMF / "OVMF_CODE_4M.fd").read_bytes()).hexdigest(),
        "without_driver": sha256(bare).hexdigest(),
        "portable": meta["efi_sha256"],
        "image": sha256(image).hexdigest(),
        "fixture": info,
        "origin": sha256((args.out / "origin.png").read_bytes()).hexdigest(),
        "runs": runs,
    }
    (args.out / "runs.json").write_text(json.dumps(record, indent=2) + "\n")
    for r in runs:
        print(
            r["accelerator"],
            r["profile"],
            r.get("after", r.get("zero_release")),
            r.get("click", ""),
        )


if __name__ == "__main__":
    main()
