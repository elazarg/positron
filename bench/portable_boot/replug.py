"""Replace a mouse with a tablet and back while a draft stays open in RAM."""

import json
from hashlib import sha256

from bench.portable_boot.guest import guest
from bench.portable_boot.observe import Screen, wait
from bench.portable_boot.pointers import stimulus
from tools import portable


def swap(image, accel):
    steps = []
    with guest(image, accel, 1024, 768, keyboard="usb") as vm:
        wait(vm.capture, Screen.home, "map", 35)
        vm.press("esc", *"sun", "esc")
        wait(vm.capture, Screen.home, "back to map")
        for i, absolute in enumerate((False, True, False)):
            device = "usb-tablet" if absolute else "usb-mouse"
            label = "USB ABSOLUTE" if absolute else "USB BOOT MOUSE"
            target = "BLUETOOTH" if absolute else "PROCESSOR"
            vm.qmp.execute(
                "device_add", driver=device, id=f"p{i}", bus="usb.0", port="3"
            )
            wait(vm.capture, lambda s, name=label: s.card(2, name), "binding", 8)
            if absolute:
                stimulus(vm, True)
            else:
                vm.click(360, 110)
            wait(
                vm.capture,
                lambda s, name=target: s.selected(name) and s.card(2, "INPUT RECEIVED"),
                "selection",
            )
            vm.qmp.execute("device_del", id=f"p{i}")
            wait(
                vm.capture,
                lambda s, name=target: s.selected(name) and s.card(2, "INPUT SERVICE"),
                "release",
                8,
            )
            steps.append({"device": device, "bound": label, "selected": target})
        vm.press("esc", *"rise")
        wait(vm.capture, lambda s: s.note("sunrise "), "edit after replug")
        vm.no_writes(image)
    return {
        "accelerator": accel,
        "steps": steps,
        "draft": "sunrise",
        "writes_or_discards": 0,
    }


def main():
    _, image, _, meta = portable.distribution()
    record = {
        "version": meta["version"],
        "image": sha256(image).hexdigest(),
        "runs": [swap(image, a) for a in ("kvm", "tcg")],
    }
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
