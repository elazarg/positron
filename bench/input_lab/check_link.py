"""Collect evidence from a display or a simulated USB peer outside the guest."""

import time

from bench.portable_boot.observe import Screen

from . import peer
from .replay import replay
from .wire import Frame, Trial, check, checksum, screen_frame


def collect(source, dest, name):
    trial = Trial()
    pages = {}
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        raw = source()
        if not raw:
            continue
        f = Frame.read(raw)
        if f.done != 1:
            continue
        trial.accept(f)
        pages[f.offset] = raw
        if trial.complete():
            break
    result = replay(trial)
    if dest:
        (dest / (name + ".frames")).write_bytes(
            b"".join(pages[i] for i in sorted(pages))
        )
    return trial, result


def optical(vm, dest, name):
    def read():
        time.sleep(0.04)
        try:
            return screen_frame(Screen(vm.capture()))
        except ValueError:
            return None  # screen drawn row by row

    vm.press("t")
    trial, result = collect(read, dest, name)
    if dest and name in ("usb", "bound"):
        vm.save(dest / (name + "-trace.png"))
    vm.press("t")
    return trial, result


def summary(record):
    return {k: record[k] for k in ("verdict", "reason", "fields", "samples", "replay")}


def test_usb(vm, dest):
    from . import run

    # Start without a link. The local operator has to turn it on.
    vm.press("t", "l")
    run.label(vm, 401, 19, "Need one USB debug interface.", run.AMBER)
    vm.press("t")
    run.menu(vm)
    with peer.plugged(vm) as p:
        vm.press("r", "t")
        run.label(vm, 264, 57, "Input trace", size=2)
        check(p.sent == 0, "USB active before local opt-in")
        vm.press("l")
        run.label(vm, 442, 19, "USB CONTROL ON", run.AMBER)
        first, _ = p.read()
        check(first.cue == 10 and first.data[19] == 1, "Missing USB peer")
        p.send_command(first, "2")
        active, _ = p.read(lambda f: f.cue == 0)
        check(active.session != first.session, "Reused trial")
        # Wrong phase, a damaged check, a partial frame, an action outside
        # the vocabulary. None can choose a service or open the map.
        next_cue = active.command("next")
        bad = active.command("reset")[:11] + b"\x1b"
        for packet in (
            first.command("reset"),
            next_cue[:-1] + bytes([next_cue[-1] ^ 1]),
            next_cue[:8],
            bad + checksum(bad),
        ):
            p.pending.put(packet)
        p.send_command(active, "next")
        right, _ = p.read(lambda f: f.cue == 1)
        check(
            right.session == active.session and p.commands == 6,
            "Unexpected control accepted",
        )
        p.pending.put(next_cue)
        run.label(vm, 264, 88, "USB mouse", run.CYAN)
        vm.press("t")
        run.label(vm, 40, 104, "Move right", size=2)
        for stage, direction in (
            (1, "right"),
            (2, "down"),
            (3, None),
            (5, "left"),
            (6, "up"),
        ):
            f, _ = p.read(lambda f, stage=stage: f.cue == stage)
            if direction:
                run.stroke(vm, direction)
            else:
                run.click(vm)
                run.click(vm)
            p.send_command(f, "next")
        p.read(lambda f: f.cue == 7)
        run.label(vm, 40, 104, "Click the target", size=2)
        for _ in range(4):
            vm.mouse(46, 8)
        run.click(vm)
        run.label(vm, 40, 104, "Check passed", run.GREEN, 2)
        via_usb, result = collect(lambda: p.read()[1], dest, "peer")
        via_screen, observed = optical(vm, dest, "peer-qr")
        check(
            via_usb.latest.session == via_screen.latest.session
            and via_usb.contents() == via_screen.contents()
            and result == observed,
            "USB and QR disagree",
        )
        check(
            result["verdict"] == "passed" and result["samples"] == 30,
            "Unexpected assignment",
        )
        check(
            result["selected_by"] == "USB"
            and all(step["cause"] == "USB" for step in result["decisions"][:-1]),
            "Missing remote cue labels",
        )
        p.send_command(via_usb.latest, "reset")
        p.read(lambda f: f.cue == 10 and f.session != via_usb.latest.session)
        run.menu(vm)
        vm.press("l")
        run.label(vm, 494, 19, "UNTRAINED", run.GREEN)
        count = p.sent
        time.sleep(0.25)
        check(p.sent == count, "Frames after stop")
        vm.press("t", "l")
        run.label(vm, 442, 19, "USB CONTROL ON", run.AMBER)
        p.unplugging = True
        vm.qmp.execute("device_del", id="peer")
        run.label(vm, 401, 19, "USB link lost", run.AMBER, timeout=8)
        vm.press("t", "r")
        run.menu(vm)
        return dict(
            summary(result),
            matched_bytes=via_usb.latest.size,
            opt_in=True,
            local_stop=True,
            unplug="recovered",
            bad_commands=5,
            timeouts=p.cancelled,
            frames=p.sent,
        )
