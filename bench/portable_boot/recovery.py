"""Check the shipped USB driver through an OVMF interface with scripted faults."""

import argparse
import json
import subprocess
from hashlib import sha256

from tools import build_x86, portable

from .guest import guest
from .observe import CYAN, GREEN, WHITE, Screen, wait
from .pointers import fixture, ink


def exercise(raw, accel, control):
    with guest(raw, accel, 1024, 768, keyboard="usb") as vm:
        wait(vm.capture, Screen.home, "map", 35)
        wait(vm.capture, lambda s: s.card(2, "USB BOOT MOUSE"), "driver binding")
        vm.press("esc", *"sun", "esc")
        wait(vm.capture, Screen.home, "return from draft")
        steps = []

        def step(key, x, down, selected="Ready offline"):
            vm.press(key)
            wait(
                vm.capture,
                lambda s: (
                    ink(s, x, 110, GREEN if down else WHITE) and s.selected(selected)
                ),
                f"{key} at {x} with {selected}",
            )
            steps.append([key, x, down, selected])

        labels = []

        def status(label, color):
            wait(
                vm.capture,
                lambda s: s.says(268, 97 + (s.h - 360) // 5, label, color, 2),
                label,
            )
            labels.append(label)

        step("f5", 320, False)
        step("f6", 328, True)
        step("f7", 328, False)  # Timeout in the middle of a press.
        if control:
            # Each number key is a positive screen barrier after the preceding motion.
            vm.press("f6", "2")
            wait(
                vm.capture,
                lambda s: s.selected("PROCESSOR") and ink(s, 328, 110, WHITE),
                "keyboard works, but the cursor has not moved",
            )
            steps.append(["f6+2", 328, False, "PROCESSOR"])
            vm.press("d")
            status("Active", GREEN)
            vm.press("r", "d")
            wait(vm.capture, Screen.home, "refresh")
            vm.press("f12", "1")
            wait(
                vm.capture,
                lambda s: s.selected("BLUETOOTH") and s.card(2, "USB BOOT MOUSE"),
                "still waiting for input after refresh",
            )
            steps.append(["f12+1", None, False, "BLUETOOTH"])
        else:
            step("f6", 336, False)  # Still down, keep the motion only.
            step("f8", 344, False)
            step("f6", 352, True)
            step("f8", 360, False, "PROCESSOR")
            step("f6", 368, True, "PROCESSOR")
            step("f9", 368, False, "PROCESSOR")  # Stall. Requires clearing halt.
            step("f8", 376, False, "PROCESSOR")
            vm.press("d")
            status("Active", GREEN)
            vm.press("f10")  # Stall again, with persistent submission failure.
            status("Available", CYAN)
            vm.press("f11", "r")  # Allow requests again, then refresh.
            status("Active", GREEN)
            vm.press("d")
            wait(vm.capture, Screen.home, "return from drivers")
            step("f12", 88, False, "PROCESSOR")
            step("f6", 96, True, "PROCESSOR")
            step("f8", 104, False, "BLUETOOTH")
        vm.press("esc", *"rise")
        wait(vm.capture, lambda s: s.note("sunrise "), "edit after fault")
        vm.no_writes(raw)
    return {
        "accelerator": accel,
        "steps": steps,
        "status": labels,
        "draft": "sunrise",
        "writes_or_discards": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", action="store_true", help="Use the v0.13.8 driver")
    args = parser.parse_args()
    units = portable._mouse_units(portable.inputs())
    if args.control:
        name = "gate/x86/portable/mouse.c"
        units[name] = subprocess.check_output(
            ["git", "show", f"e8368fb76e7f838d56f0194c1455c2146324b5ab:{name}"],
            cwd=build_x86.ROOT,
        )
    mouse = portable._compile(units, driver=True)
    if args.control:
        path = build_x86.ROOT / "bench/results/portable-boot/v0.13.8/portable.json"
        previous = json.loads(path.read_text())["drivers"][portable.MOUSE]
        if previous["sha256"] != sha256(mouse).hexdigest():
            raise ValueError("Control requires the recorded v0.13.8 driver")

    raw, info = fixture("recovery.c", mouse=mouse)
    result = {
        "workspace": portable.VERSION,
        "control": args.control,
        "fixture": info,
        "driver": sha256(mouse).hexdigest(),
        "runs": [exercise(raw, accel, args.control) for accel in ("kvm", "tcg")],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
