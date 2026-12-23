"""Check relative input transfer on two displays using one guest fixture."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import product

from tools import portable

from .guest import guest
from .observe import GREEN, WHITE, Screen, wait
from .pointers import fixture, ink


def edge(vm, before, x, y):
    """Check the bottom right against the same empty margin, then back away."""
    vm.press("f4")
    wait(
        vm.capture,
        lambda s: s.selected("PROCESSOR") and not ink(s, x, y, WHITE),
        "leaving the card",
    )
    # Allow the display to finish drawing the lower rows.
    time.sleep(0.2)
    corner = Screen(vm.capture())
    size = 16 * corner.scale
    end = corner.top + corner.h * corner.scale
    right = corner.left + corner.w * corner.scale
    changed = 0
    for row in range(end - size, end):
        for col in range(right - size, right):
            offset = (row * corner.width + col) * 3
            changed += (
                before.pixels[offset : offset + 3] != corner.pixels[offset : offset + 3]
            )
    vm.press("f3")
    back = [corner.w - 81, corner.h - 81]
    wait(vm.capture, lambda s: ink(s, *back, WHITE), "return from bottom right")
    return {"corner_pixels_changed": changed, "return_position": back}


def run(raw, accel, size):
    row = {"accelerator": accel, "display": size, "strokes": []}
    with guest(raw, accel, *size, keyboard="usb") as vm:
        first = wait(vm.capture, Screen.home, "map", 35)
        if (first.width, first.height) != size:
            raise ValueError("Unexpected display size")
        target = (first.w // 2 - 104, first.h // 2 - 168)
        for f in range(5, 11):
            vm.press("0", "r")
            wait(
                vm.capture,
                lambda s: s.selected("Ready offline") and s.card(2, "INPUT SERVICE"),
                "reset",
            )
            vm.press(f"f{f}")
            x, y = target if f <= 8 else (0 if f == 9 else target[0], 0)
            wait(
                vm.capture,
                lambda s, x=x, y=y: ink(s, x, y, WHITE) and s.card(2, "INPUT RECEIVED"),
                "stroke",
            )
            time.sleep(0.2)
            if not ink(Screen(vm.capture()), x, y, WHITE):
                raise ValueError("Pointer lost at rest")
            vm.press("f11")
            wait(vm.capture, lambda s, x=x, y=y: ink(s, x, y, GREEN), "button held")
            vm.press("f12")
            label = "PROCESSOR" if f <= 8 else "Ready offline"
            final = wait(
                vm.capture,
                lambda s, x=x, y=y, label=label: (
                    ink(s, x, y, WHITE) and s.selected(label)
                ),
                "button released",
            )
            row["strokes"].append([f, x, y, label])
            if f == 5:
                row["edge"] = edge(vm, final, x, y)
        vm.no_writes(raw)
        row["writes_or_discards"] = 0
    return row


def main():
    raw, info = fixture("motion.c")
    with ThreadPoolExecutor(max_workers=4) as pool:
        trials = [
            pool.submit(run, raw, accel, size)
            for accel, size in product(("kvm", "tcg"), ((1024, 768), (1600, 1200)))
        ]
    result = {
        "version": portable.VERSION,
        "fixture": info,
        "runs": [t.result() for t in trials],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
