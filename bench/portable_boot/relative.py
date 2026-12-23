"""Check firmware motion in map pixels and actual selections in disposable guests."""

import json

from tools import portable

from .guest import guest
from .observe import GREEN, WHITE, Screen, wait
from .pointers import fixture, ink


def exercise(raw, accel):
    with guest(raw, accel, 1024, 768, keyboard="usb") as vm:
        wait(vm.capture, Screen.home, "map", 35)
        steps = []
        for key, x, y, down, selected in (
            ("f5", 526, 304, False, "Ready offline"),
            ("f6", 310, 110, False, "Ready offline"),
            ("f7", 316, 110, True, "Ready offline"),
            ("f8", 316, 110, False, "PROCESSOR"),
            ("f9", 91, 110, False, "PROCESSOR"),
            ("f10", 81, 108, True, "PROCESSOR"),
            ("f8", 81, 108, False, "BLUETOOTH"),
        ):
            vm.press(key)
            wait(
                vm.capture,
                lambda s, x=x, y=y, down=down, label=selected: (
                    ink(s, x, y, GREEN if down else WHITE) and s.selected(label)
                ),
                f"{key} at {x},{y} with {selected}",
            )
            steps.append([key, x, y, down, selected])
        vm.no_writes(raw)
        return {"accelerator": accel, "steps": steps, "writes_or_discards": 0}


def main():
    raw, info = fixture("relative.c")
    result = {
        "version": portable.VERSION,
        "fixture": info,
        "assumed_counts_per_mm": [65536, 65536],
        "runs": [exercise(raw, accel) for accel in ("kvm", "tcg")],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
