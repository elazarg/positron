"""Exercise local USB mouse handoff with and without the radio in QEMU."""

import argparse
import asyncio
import json
import secrets
from pathlib import Path

from bench.input_lab import build as lab
from bench.input_lab import check_link, fixture, peer, run
from bench.input_lab.replay import replay
from bench.input_lab.wire import FRAME, Frame, Trial, check, checksum
from bench.portable_boot.guest import guest
from bench.portable_boot.observe import wait
from bench.x86_ble import Peer

from . import build
from .fixture import Radio
from .protocol import CONTROL, Monitor
from .run import record, same_learning


def offer(vm):
    vm.press("2")
    run.label(vm, 20, 267, "OPEN BY DRIVER", run.AMBER)
    run.label(vm, 118, 267, "BOUND", run.CYAN)
    run.label(vm, 20, 291, "H  Borrow", run.AMBER)


def assignment(vm, mode, dest):
    run.fit(vm, key=mode)
    run.check_motion(vm)
    run.click(vm)
    run.label(vm, 40, 104, "Check passed", run.GREEN, 2)
    if dest:
        vm.save(dest / "passed.png")
    trial, result = check_link.optical(vm, dest, "screen")
    check(
        result["reply"]["operation"]
        == ("MOUSE POLLING" if mode == "h" else "MOUSE CALLBACK"),
        "Wrong mouse transport",
    )
    check(result["reply"]["owner"] == "BOUND", "Expected a bound mouse")
    check(
        result["samples"] == 30
        and result["fields"] == [[8, 8, 1], [16, 8, 1], [0, 1, 1]],
        "Wrong assignment",
    )
    check(result["selected_by"] == "keyboard", "Handoff requires a local key")
    return trial


def restored(vm, dest):
    run.menu(vm)
    run.label(vm, 20, 291, "Original mouse driver restored.", run.GREEN)
    if dest:
        vm.save(dest / "restored.png")
    # The independent pad fixture can only move when its original driver
    # has a live interrupt subscription on the mouse again.
    run.next_step(vm, "Rest the pointer", "1")
    run.next_step(vm, "Move right")
    run.stroke(vm, "right")
    run.label(vm, 94, 171, "5 ")
    run.next_step(vm, "Move down")
    if dest:
        vm.save(dest / "received.png")
    vm.press("r")
    run.menu(vm)
    offer(vm)


def control(vm, dest):
    offer(vm)
    if dest:
        vm.save(dest / "offer.png")
    trial = assignment(vm, "h", dest)
    vm.press("ret")
    wait(vm.capture, lambda s: s.home(lab.VERSION), "map after handoff")
    for _ in range(3):
        vm.mouse(-40, -34)
    run.click(vm)
    wait(
        vm.capture,
        lambda s: s.selected("PROCESSOR") and s.card(2, "INPUT RECEIVED"),
        "click with borrowed mouse",
    )
    vm.press("r")
    restored(vm, dest)
    return trial, {"selected": "PROCESSOR", "restored_reports": 5}


async def monitored(vm, radio, key, dest):
    vm.press("b")
    run.label(vm, 404, 19, "BT ADVERTISING", run.CYAN, timeout=35)
    link = Peer(radio)
    link.connect()
    monitor = await Monitor.open(link, key)
    menu = Frame.read(await monitor.read())
    await monitor.command(menu, "2")
    frame = Frame.read(await monitor.read())
    check(frame.cue == 10 and frame.done, "Unconfirmed refusal")
    run.label(vm, 20, 291, "H  Borrow", run.AMBER)
    for c in (b"h", b"H", b"j", b"J"):
        message = frame.command("reset")[:11] + c
        await monitor.request(CONTROL, message + checksum(message))
        current = Frame.read(await monitor.read())
        check(
            (frame.session, frame.cue) == (current.session, current.cue),
            "Remote handoff",
        )
    visible = assignment(vm, "j", dest)
    trial = Trial()
    raw = bytearray()
    while not trial.complete() and len(raw) < 24 * FRAME:
        data = await monitor.read(trial)
        raw.extend(data)
        trial.accept(Frame.read(data))
    check(visible.contents() == trial.contents(), "Trace disagreement")
    if dest:
        (dest / "radio.frames").write_bytes(raw)
    vm.press("esc")
    restored(vm, dest)
    after = Frame.read(await monitor.read())
    check(
        after.session != frame.session and after.done and after.cue == 10,
        "No observation after return",
    )
    vm.press("b")
    run.label(vm, 404, 19, "BT OFF", run.AMBER)
    return trial, {
        "restored_reports": 5,
        "matching_bytes": len(trial.contents()),
        "ignored_remote_keys": 4,
        "observed_after_return": True,
    }


def refused(vm, dest):
    # The ordinary portable driver only accepts its own explicit bind.
    # A firmware request to reconnect it should not count as a return.
    offer(vm)
    run.next_step(vm, "Rest the pointer", "h")
    vm.press("r")
    run.menu(vm)
    run.label(vm, 20, 291, "Driver return unconfirmed", run.AMBER)
    if dest:
        vm.save(dest / "warning.png")
    return None, {"driver_return": "unconfirmed"}


def exercise(image, case, accel, dest, key):
    dest.mkdir()
    with guest(image, accel, 1280, 800, mouse=True) as vm:
        try:
            run.menu(vm)
            initial = vm.drive_stats()
            if case == "monitor":
                with peer.plugged(vm, Radio) as radio:
                    trial, result = asyncio.run(monitored(vm, radio, key, dest))
            elif case == "control":
                trial, result = control(vm, dest)
            else:
                trial, result = refused(vm, dest)
            observation = replay(trial, reports=True) if trial else None
            if observation:
                result.update(
                    check_link.summary(observation),
                    access=observation["reply"],
                    timing=observation["timing"],
                )
            result.update(record(vm, initial, image))
            return result, observation
        except Exception:
            vm.save(dest / "failure.png")
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--firmware", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    clean, info = lab.assemble(lab.snapshot())
    assisted, manifest = build.bundle(args.firmware)
    check(info == manifest["control"], "Different control")
    args.output.mkdir(parents=True)
    results = {"manifest": manifest, "runs": {}}
    key = secrets.token_bytes(16)
    for case, files in (("control", clean), ("monitor", assisted), ("refused", clean)):
        image = fixture.image(
            files,
            restartable=case != "refused",
            trace_key=key if case == "monitor" else None,
        )
        for accel in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
            print(accel, case, flush=True)
            folder = args.output / accel
            folder.mkdir(exist_ok=True)
            r, seen = exercise(image, case, accel, folder / case, key)
            if case == "monitor":
                with (folder / "control" / "screen.frames").open("rb") as source:
                    base = Trial()
                    while raw := source.read(FRAME):
                        base.accept(Frame.read(raw))
                check(
                    same_learning(replay(base, reports=True)) == same_learning(seen),
                    "Decisions differ",
                )
            results["runs"].setdefault(accel, {})[case] = r
    (args.output / "checks.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
