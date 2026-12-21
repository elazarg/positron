"""Exercise the signed trial through ordinary USB insertion, BLE cues and a map click."""

import asyncio

from bench.input_lab import build, check_link, run
from bench.input_lab.replay import replay
from bench.input_lab.wire import FRAME, Frame, Trial, check
from bench.portable_boot.observe import wait

from . import protocol


async def exercise(vm, link, menu, output):
    await link.command(menu, "2")
    pending = Frame.read(await link.read())
    check(
        pending.cue == 10 and pending.session != menu.session and not pending.done,
        "No plug request",
    )
    wait(
        vm.capture,
        lambda s: s.says(20, 55, "Plug in one USB mouse", size=2),
        "plug request",
    )
    vm.save(output / "plug.png")
    # Let the emulated controller deliver its last HCI completion before
    # USB enumeration. A real user also needs time to insert the device.
    await asyncio.sleep(0.35)
    vm.qmp.execute(
        "device_add", driver="usb-mouse", id="pointer", bus="xhci.0", port="3"
    )
    wait(
        vm.capture,
        lambda s: s.says(40, 104, "Rest the pointer", size=2),
        "new mouse",
        12,
    )
    for stage, direction in (
        (0, None),
        (1, "right"),
        (2, "down"),
        (3, None),
        (5, "left"),
        (6, "up"),
    ):
        frame = Frame.read(await link.read())
        check(frame.cue == stage, "Wrong hotplug cue")
        if direction:
            run.stroke(vm, direction)
        elif stage == 3:
            run.click(vm)
            run.click(vm)
        await link.command(frame, "next")
    check(Frame.read(await link.read()).cue == 7, "No target")
    for _ in range(4):
        vm.mouse(46, 8)
    run.click(vm)
    wait(vm.capture, lambda s: s.says(40, 104, "Check passed", run.GREEN, 2), "pass")
    vm.save(output / "pass.png")
    t = Trial()
    raw = bytearray()
    while not t.complete() and len(raw) < 24 * FRAME:
        block = await link.read(t)
        t.accept(Frame.read(block))
        raw.extend(block)
    (output / "plug.frames").write_bytes(raw)
    result = replay(t)
    check(
        result["verdict"] == "passed"
        and result["samples"] == 30
        and result["reply"]["operation"] == "PLUG CALLBACK"
        and result["selected_by"] == "Bluetooth",
        "Unexpected USB input",
    )
    vm.press("ret")
    wait(vm.capture, lambda s: s.home(build.VERSION), "learned map")
    before = await protocol.identify(link)
    check(before.on_map and not before.last_card, "Wrong map state")
    vm.press("2")
    check(
        not (await protocol.identify(link)).last_card, "Keyboard was counted as a mouse"
    )
    vm.press("0")
    for _ in range(3):
        vm.mouse(-20, -24)
    run.click(vm)
    wait(vm.capture, lambda s: s.selected("PROCESSOR"), "Processor click")
    vm.save(output / "processor.png")
    current = await protocol.identify(link)
    check(current.on_map and current.last_card == 2, "Click not reported")
    return current, {
        **check_link.summary(result),
        "selected_by": result["selected_by"],
        "access": result["reply"],
        "timing": result["timing"],
        "map_card": current.last_card,
        "keyboard_counted": False,
    }
