"""Exercise the signed trial through ordinary USB insertion, BLE cues and a map click."""

import asyncio
from io import BytesIO

from bench.input_lab import build, check_link, run
from bench.input_lab.monitor import Reader
from bench.input_lab.wire import Frame, check
from bench.portable_boot.observe import wait


async def exercise(vm, link, menu, output, *, drop_read=False, drop_map=False):
    check(await link.command(menu, "2"), "Plug request unconfirmed")
    pending = Frame.read(await link.read(None))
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
    link.link.drop = drop_read
    for stage, direction in (
        (0, None),
        (1, "right"),
        (2, "down"),
        (3, None),
        (5, "left"),
        (6, "up"),
    ):
        frame = Frame.read(await link.read(None))
        check(frame.cue == stage, "Wrong hotplug cue")
        if direction:
            run.stroke(vm, direction)
        elif stage == 3:
            run.click(vm)
            run.click(vm)
        check(await link.command(frame, "next"), "Cue unconfirmed")
    check(Frame.read(await link.read(None)).cue == 7, "No target")
    for _ in range(4):
        vm.mouse(46, 8)
    run.click(vm)
    wait(vm.capture, lambda s: s.says(40, 104, "Check passed", run.GREEN, 2), "pass")
    vm.save(output / "pass.png")
    raw = BytesIO()
    reader = Reader(output=raw)
    for _ in range(24):
        await link.collect(reader)
        if reader.finished:
            break
    check(reader.finished, "Missing final replay")
    (output / "plug.frames").write_bytes(raw.getvalue())
    result = reader.result
    check(
        result["verdict"] == "passed"
        and result["samples"] == 30
        and result["reply"]["operation"] == "PLUG CALLBACK"
        and result["selected_by"] == "Bluetooth",
        "Unexpected USB input",
    )
    vm.press("ret")
    wait(vm.capture, lambda s: s.home(build.VERSION), "learned map")
    await link.collect(reader)
    before = link.latest
    check(before.on_map and not before.last_card, "Wrong map state")
    vm.press("2")
    await link.collect(reader)
    check(not link.latest.last_card, "Keyboard was counted as a mouse")
    vm.press("0")
    for _ in range(3):
        vm.mouse(-20, -24)
    run.click(vm)
    wait(vm.capture, lambda s: s.selected("PROCESSOR"), "Processor click")
    vm.save(output / "processor.png")
    connections = link.link.connections
    link.link.drop = drop_map
    await link.collect(reader)
    current = link.latest
    check(current.on_map and current.last_card == 2, "Click not reported")
    check(current.map and current.map.frames >= 3, "Missing presentation receipt")
    evidence = {
        **check_link.summary(result),
        "selected_by": result["selected_by"],
        "access": result["reply"],
        "timing": result["timing"],
        "map_card": current.last_card,
        "map": current.public()["map"],
        "keyboard_counted": False,
    }
    if drop_map:
        check(link.link.connections > connections, "Map observation was not resumed")
        vm.press("r")
        wait(vm.capture, lambda s: s.says(20, 55, "Choose one input", size=2), "menu")
        await link.collect(reader)
        current = link.latest
        check(
            not reader.finished
            and reader.trial.latest.cue == current.cue == 10
            and reader.trial.latest.session == current.session
            and not current.on_map
            and current.last_card == 2
            and current.map.exit == "refresh",
            "Missing menu after map refresh",
        )
        evidence["after_refresh"] = current.public()
    return current, evidence
