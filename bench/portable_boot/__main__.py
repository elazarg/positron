"""Rehearse portable removable media on disposable PCs and read the screen."""

import argparse
import json
import time
from pathlib import Path

from bench.portable_boot import kit
from bench.portable_boot.guest import BOARDS, guest
from bench.portable_boot.observe import CYAN, DIM, GREEN, Screen, wait
from tools import portable

# No radios or network. Vary display, keyboard, mouse and CPU features.
PROFILES = {
    "minimum": (640, 480, "i8042", False, False),
    "keyboard": (1024, 768, "usb", False, True),
    "mouse": (1280, 800, "usb", True, False),
    "wide": (1920, 1080, "i8042", False, True),
    "tall": (1920, 1200, "usb", False, True),
    "pointer-only": (1280, 800, None, True, False),
    "i440fx-uhci": (1280, 720, "usb", True, False),
    "i440fx-ehci": (1280, 800, "usb", True, False),
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def text_console(vm, image):
    """No VGA adapter. Only check synthetic text in the disposable console."""
    log = vm.work / "console.log"

    def shown(value, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if log.exists() and value in log.read_bytes().split(b"\x1b[2J")[-1]:
                return
            time.sleep(0.05)
        raise ValueError("No visible response on the text console")

    shown(b"TEXT CONSOLE", 35)
    vm.press("d")
    shown(b"Needs graphics")
    shown(b"Not installed")
    vm.press("esc")
    shown(b"TEXT CONSOLE")
    vm.press("2")
    shown(b"PROCESSOR   x86-64")
    vm.press("esc", "r", "a", "m")
    shown(b"\r\nram\r\n")
    vm.press("esc", "tab")
    shown(b"DEVICE LIST")
    vm.press("r", "esc")
    shown(b"\r\nram\r\n")
    vm.no_writes(image)
    return {
        "profile": "text",
        "keyboard": "usb",
        "vga": False,
        "drivers_view": True,
        "edit_retained": True,
        "nvme_unchanged": True,
        "usb_unchanged": True,
        "write_or_discard_attempts": 0,
    }


def exercise(vm, name, image, screens=None):
    width, height, keyboard, mouse, rdrand = PROFILES[name]
    ready = wait(vm.capture, Screen.home, "portable overview", 35)
    check((ready.width, ready.height) == (width, height), "Unexpected framebuffer")
    check(
        ready.card(0, "NOT REPORTED") and ready.card(5, "NOT REPORTED"),
        "Invented a radio or NIC",
    )
    check(ready.card(4, f"{width} x {height}"), "Display size")
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
        vm.save(screens / f"{name}-map.png")
    if keyboard:
        vm.press("d")
    else:
        vm.click(ready.w - 375, 55)
    y = 82 + (ready.h - 360) // 5
    wait(
        vm.capture,
        lambda s: (
            s.says(16, 52, "Drivers", size=2)
            and s.says(
                268,
                y + 15,
                "Active" if mouse else "Available",
                GREEN if mouse else CYAN,
                2,
            )
            and s.says(268, y + 80, "Not installed", DIM, 2)
        ),
        "driver files",
    )
    if screens:
        vm.save(screens / f"{name}-drivers.png")
    if keyboard:
        vm.press("esc")
    else:
        vm.click(ready.w - 35, 55)
    wait(vm.capture, Screen.home, "back from drivers")
    if mouse:
        vm.click(90, 110)
        wait(
            vm.capture,
            lambda s: s.selected("BLUETOOTH") and s.card(2, "INPUT RECEIVED"),
            "USB click",
        )
        if not keyboard:
            vm.click(480, 57)
            wait(
                vm.capture,
                lambda s: (
                    s.says(16, 52, "Device list", size=2)
                    and s.says(16, s.h - 32, "1")
                    and s.says(22, s.h - 32, "-", "91b1c3")
                ),
                "list with pointer",
            )
            vm.click(580, 367)
            wait(
                vm.capture,
                lambda s: s.says(16, s.h - 32, "13") and s.says(29, 119, "PCI "),
                "second page",
            )
            vm.click(480, 57)
            wait(
                vm.capture,
                lambda s: (
                    s.home()
                    and s.selected("BLUETOOTH")
                    and not s.card(3, "KEY RECEIVED")
                ),
                "map without keyboard",
            )
            vm.no_writes(image)
            return {
                "profile": name,
                "width": width,
                "height": height,
                "keyboard": None,
                "usb_click": True,
                "rdrand": rdrand,
                "offline_map": True,
                "list": True,
                "paged": True,
                "drivers_view": True,
                "selection_retained": True,
                "nvme_unchanged": True,
                "usb_unchanged": True,
                "write_or_discard_attempts": 0,
            }
        vm.mouse(110, 80)
        vm.mouse(110, 80)
        vm.mouse(110, 80)
    vm.press("2")
    wait(
        vm.capture,
        lambda s: s.selected("PROCESSOR") and s.card(3, "KEY RECEIVED"),
        "card selection",
    )
    vm.press("esc", "c", "a", "d", "left", "backspace", "o", "right", "e")
    wait(vm.capture, lambda s: s.note("code"), "insert and navigation")
    vm.press("esc")
    wait(vm.capture, lambda s: s.selected("PROCESSOR"), "selection after editing")
    vm.press("tab")
    wait(
        vm.capture,
        lambda s: (
            s.says(16, 52, "Device list", size=2)
            and s.says(29, 119, "PCI ", size=2 if s.w >= 820 else 1)
            and s.says(s.w - 74, s.h - 32, "PG DOWN", "61ddeb")
        ),
        "firmware inventory",
    )
    if screens:
        vm.save(screens / f"{name}-devices.png")
    vm.press("r", "esc")
    wait(vm.capture, lambda s: s.note("code"), "edit after discovery")
    vm.press("esc")
    wait(
        vm.capture,
        lambda s: s.says(16, 52, "Device list", size=2),
        "list after editing",
    )
    vm.press("tab", "0")
    wait(vm.capture, lambda s: s.home() and s.selected("Ready offline"), "clear")
    vm.no_writes(image)
    return {
        "profile": name,
        "width": width,
        "height": height,
        "keyboard": keyboard,
        "rdrand": rdrand,
        "usb_click": mouse,
        "drivers_view": True,
        "offline_map": True,
        "list": True,
        "edit_retained": True,
        "selection_retained": True,
        "nvme_unchanged": True,
        "usb_unchanged": True,
        "write_or_discard_attempts": 0,
    }


def replace_mouse(vm, image, board):
    """Attach after boot, remove, then test a fresh click without pressing R."""
    first = wait(vm.capture, Screen.home, "overview before attachment", 35)
    check(first.card(6, "1 INTERFACE"), "Unexpected initial USB inventory")
    vm.press("esc", "4", "2", "esc")
    # PIIX3 exposes two sockets, of which the first holds the USB image.
    ports = (2, 2 if board == "i440fx-uhci" else 3)
    for i, port in enumerate(ports):
        vm.qmp.execute(
            "device_add",
            driver="usb-mouse",
            id=f"pointer{i}",
            bus="usb.0",
            port=str(port),
        )
        wait(
            vm.capture,
            lambda s: s.card(6, "2 INTERFACES") and s.card(2, "USB BOOT MOUSE"),
            "mouse discovery",
            8,
        )
        vm.click(250 if i else 90, 115)
        wait(
            vm.capture,
            lambda s, target="PROCESSOR" if i else "BLUETOOTH": (
                s.selected(target) and s.card(2, "INPUT RECEIVED")
            ),
            "fresh click",
        )
        if not i:
            vm.qmp.execute("device_del", id="pointer0")
            wait(
                vm.capture,
                lambda s: (
                    s.card(6, "1 INTERFACE")
                    and s.selected("BLUETOOTH")
                    and not s.card(2, "INPUT RECEIVED")
                ),
                "removal and selection",
                8,
            )
    vm.press("esc")
    wait(vm.capture, lambda s: s.note("42"), "draft after replacement")
    vm.no_writes(image)
    return {
        "usb_controller": BOARDS[board][1],
        "ports": ports,
        "clicks": 2,
        "selection_retained": True,
        "edit_retained": True,
        "manual_refresh": False,
        "usb_unchanged": True,
        "nvme_unchanged": True,
        "write_or_discard_attempts": 0,
    }


def rehearse(accel, image, screens=None):
    results = []
    for name, (width, height, keyboard, mouse, rdrand) in PROFILES.items():
        board = name if name in BOARDS else "q35"
        with guest(
            image,
            accel,
            width,
            height,
            keyboard=keyboard,
            mouse=mouse,
            rdrand=rdrand,
            extra=20 if not keyboard else 0,
            board=board,
        ) as vm:
            result = exercise(vm, name, image, screens)
            result["chipset"], result["usb_controller"], result["graphics"] = BOARDS[
                board
            ]
            results.append(result)
    with guest(image, accel, 0, 0, keyboard="usb") as vm:
        results.append(text_console(vm, image))
    hotplug = []
    for board in BOARDS:
        with guest(image, accel, 1280, 800, board=board) as vm:
            hotplug.append(replace_mouse(vm, image, board))
    return {"accelerator": accel, "boots": results, "replacement": hotplug}


def copied_kit(accels, screens):
    files, record = kit.read()
    record["runs"] = []
    width, height, keyboard, _, _ = PROFILES["keyboard"]
    for layout, first in kit.LAYOUTS.items():
        image = kit.volume(files, layout)
        for accel in accels:
            with guest(image, accel, width, height, keyboard=keyboard) as vm:
                folder = screens / accel / layout if screens else None
                boot = exercise(vm, "keyboard", image, folder)
                record["runs"].append(
                    dict(
                        boot, accelerator=accel, layout=layout, fat32_first_sector=first
                    )
                )
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--screens", type=Path, help="Save synthetic QEMU screenshots")
    parser.add_argument(
        "--kit",
        action="store_true",
        help="Boot the built ZIP copied onto two blank FAT32 images with mtools",
    )
    args = parser.parse_args()
    accels = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    if args.kit:
        record = copied_kit(accels, args.screens)
    else:
        _, image, _, record = portable.distribution()
        record["runs"] = [
            rehearse(accel, image, args.screens / accel if args.screens else None)
            for accel in accels
        ]
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
