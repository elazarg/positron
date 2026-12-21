"""Measure the learned pointer on the map with a connected, idle observer."""

import time

from bench.input_lab import run
from bench.input_lab.wire import check
from bench.portable_boot.observe import Screen, wait


def select_processor(vm, version, output):
    def cue(message, key="ret"):
        vm.press(key)
        wait(vm.capture, lambda s: s.says(40, 104, message, size=2), message)

    vm.press("w")
    wait(vm.capture, lambda s: s.says(20, 55, "Plug in one USB mouse", size=2), "plug")
    vm.qmp.execute(
        "device_add", driver="usb-mouse", id="pointer", bus="xhci.0", port="3"
    )
    wait(vm.capture, lambda s: s.says(40, 104, "Rest the pointer", size=2), "rest", 12)
    for direction in ("right", "down"):
        cue("Move " + direction)
        run.stroke(vm, direction)
    cue("Click twice")
    run.click(vm)
    run.click(vm)
    for direction in ("left", "up"):
        cue("Move " + direction)
        run.stroke(vm, direction)
    cue("Click the target")
    for _ in range(4):
        vm.mouse(46, 8)
    run.click(vm)
    wait(vm.capture, lambda s: s.says(40, 104, "Check passed", run.GREEN, 2), "pass")
    vm.press("ret")
    wait(vm.capture, lambda s: s.home(version), "learned map")
    for _ in range(3):
        vm.mouse(-20, -24)
    run.click(vm)
    wait(vm.capture, lambda s: s.selected("PROCESSOR"), "first click")
    vm.save(output / "before.png")


def exercise(vm, version, output):
    select_processor(vm, version, output)
    # Remain within the first card row. The net horizontal displacement
    # should be zero, even if the emulated device groups adjacent steps.
    steps = 512
    started = time.monotonic()
    for i in range(steps):
        delta = -1 if i % 64 < 32 else 1
        vm.qmp.execute(
            "input-send-event",
            events=[{"type": "rel", "data": {"axis": "x", "value": delta}}],
        )
        time.sleep(0.008)
    elapsed = time.monotonic() - started
    for _ in range(2):
        vm.mouse(-80, 0)
    run.click(vm)
    time.sleep(0.4)
    screen = Screen(vm.capture())
    result = {
        "first_card": "PROCESSOR",
        "motion_steps": steps,
        "elapsed_ms": round(1000 * elapsed),
        "map_visible": screen.home(version),
        "second_click": screen.selected("BLUETOOTH"),
        "back_at_menu": screen.says(20, 55, "Choose one input", size=2),
    }
    vm.save(output / "after.png")
    if not result["back_at_menu"]:
        vm.press("r")
    wait(
        vm.capture,
        lambda s: s.says(20, 55, "Choose one input", size=2),
        "return to menu",
        8,
    )
    check(result["map_visible"] or result["back_at_menu"], "Unexpected view")
    return result
