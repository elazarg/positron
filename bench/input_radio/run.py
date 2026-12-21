"""Compare mouse data and learner decisions across the control and radio boots."""

import argparse
import asyncio
import json
import secrets
import time
from pathlib import Path

from bench.input_lab import build as lab
from bench.input_lab import check_link, peer, run
from bench.input_lab.replay import replay
from bench.input_lab.wire import FRAME, Frame, Trial, check, checksum
from bench.portable_boot.guest import guest
from bench.portable_boot.observe import wait
from bench.x86_ble import Peer
from harness import x86_ble as ble
from tools import x86_ble_kit

from . import build, burst, failures, fixture, provision
from .protocol import CONTROL, READ_FRAME, Monitor


def record(vm, initial, image):
    vm.no_writes(image)
    final = vm.drive_stats()
    check(initial["internal"] == final["internal"], "Internal disk activity")
    return {
        "qemu": vm.qmp.execute("query-version")["qemu"],
        "initial": initial,
        "drives": final,
        "unchanged": True,
    }


def save(trial, raw, dest, name):
    r = replay(trial, reports=True)
    if dest:
        (dest / (name + ".frames")).write_bytes(raw)
    check(r["verdict"] == "passed" and r["samples"] == 30, "Mouse assignment")
    return r


def same_learning(r):
    return {
        "reports": r["reports"],
        "decisions": [
            {k: row[k] for k in ("cue", "next", "reason", "choice", "total")}
            for row in r["decisions"]
        ],
        **check_link.summary(r),
    }


def control(files, accel, dest):
    image = lab.media(files)
    with guest(image, accel, 1280, 800, mouse=True) as vm:
        run.menu(vm)
        initial = vm.drive_stats()
        run.fit(vm)
        run.check_motion(vm)
        run.click(vm)
        run.label(vm, 40, 104, "Check passed", run.GREEN, 2)
        trial, _ = check_link.optical(vm, dest, "control")
        result = replay(trial, reports=True)
        check(result["selected_by"] == "keyboard", "Unexpected control source")
        rapid = burst.run_burst(vm, dest)
        return result, dict(record(vm, initial, image), burst=rapid)


async def controls(link, root):
    # The real ATT transaction is used for these controls too. Rejected
    # packets must not consume a sequence, submit a cue or leak a frame.
    monitor = await Monitor.open(link, root)
    packet = ble.encode(monitor.key, 0, READ_FRAME, data=bytes(8))
    damaged = packet[:-1] + bytes([packet[-1] ^ 1])
    for p in (
        damaged,
        ble.encode(monitor.key, 0, ble.SYNC),
        ble.encode(monitor.key, 0, CONTROL, data=b"abc"),
    ):
        check(await link.transfer(p) == b"", "Invalid request received a reply")
    first = Frame.read(await monitor.read())
    check(first.cue == 10 and not first.done, "Not at menu")
    check(await link.transfer(packet) == b"", "Duplicate request accepted")
    await link.reconnect()
    again = await Monitor.open(link, root)
    check(again.key != monitor.key, "Challenge reused")
    check(await link.transfer(packet) == b"", "Old connection accepted")
    menu = Frame.read(await again.read())
    check(menu.session == first.session and menu.cue == 10, "State changed")
    await again.command(menu, "2")
    f = Frame.read(await again.read())
    check(f.cue == 0 and f.session != menu.session, "Mouse did not open")
    outside = f.command("reset")[:11] + b"\x1b"
    await again.request(CONTROL, outside + checksum(outside))
    await again.command(menu, "reset")
    step = Frame.read(await again.read())
    check((step.cue, step.session) == (f.cue, f.session), "Control crossed a trial")
    await again.command(f, "next")
    await again.command(f, "next")
    check(Frame.read(await again.read()).cue == 1, "Control crossed a cue")
    return again


async def live(vm, radio, root, dest):
    link = Peer(radio)
    link.connect()
    monitor = await controls(link, root)
    run.label(vm, 404, 19, "BT MONITOR LIVE", run.CYAN)
    for stage, direction in (
        (1, "right"),
        (2, "down"),
        (3, None),
        (5, "left"),
        (6, "up"),
    ):
        frame = Frame.read(await monitor.read())
        check(frame.cue == stage, "Wrong cue")
        if direction:
            run.stroke(vm, direction)
        else:
            run.click(vm)
            run.click(vm)
        await monitor.command(frame, "next")
    check(Frame.read(await monitor.read()).cue == 7, "Target missing")
    run.label(vm, 40, 104, "Click the target", size=2)
    for _ in range(4):
        vm.mouse(46, 8)
    run.click(vm)
    run.label(vm, 40, 104, "Check passed", run.GREEN, 2)
    if dest:
        vm.save(dest / "live.png")
    trial = Trial()
    packets = bytearray()
    while not trial.complete() and len(packets) < 24 * FRAME:
        raw = await monitor.read(trial)
        trial.accept(Frame.read(raw))
        packets.extend(raw)
    r = save(trial, packets, dest, "radio")
    check(
        r["selected_by"] == "Bluetooth"
        and [d["cause"] for d in r["decisions"]] == ["Bluetooth"] * 6 + ["report"],
        "Provenance",
    )
    visible, _ = check_link.optical(vm, dest, "display")
    check(
        visible.contents() == trial.contents(), "Optical and radio observations differ"
    )
    await monitor.command(trial.latest, "reset")
    menu = Frame.read(await monitor.read())
    check(menu.cue == 10 and menu.session != trial.latest.session, "Remote reset")
    vm.press("b")
    run.label(vm, 404, 19, "BT OFF", run.AMBER)
    check(not radio.advertising and radio.commands[-1] == 0x0C03, "Missing HCI reset")
    stopped = (len(radio.commands), radio.stats["bulk"])
    run.menu(vm)
    vm.press("esc")
    wait(vm.capture, lambda s: s.home(lab.VERSION), "map after local stop")
    vm.press("r")
    run.menu(vm)
    run.label(vm, 404, 19, "BT OFF", run.AMBER)
    check(
        not radio.advertising and stopped == (len(radio.commands), radio.stats["bulk"]),
        "Commands or bulk after local stop",
    )
    return r, {
        "matching_bytes": len(trial.contents()),
        "rejected_requests": 5,
        "ignored_controls": 3,
        "connections": link.connections,
        "local_stop": True,
        "remote_reset": True,
    }


def exercise(files, accel, blobs, revision, dest, *, boot=False):
    key = secrets.token_bytes(16)
    image = build.guest_image(files, key)
    with guest(image, accel, 1280, 800, mouse=True) as vm:
        if not boot:
            run.menu(vm)
            run.label(vm, 404, 19, "BT OFF", run.AMBER)
            vm.press("b")
            run.label(vm, 404, 19, "BT NO RADIO", run.AMBER)

        def create(sock):
            return fixture.Radio(sock, revision, blobs)

        with peer.plugged(vm, create) as radio:
            try:
                run.menu(vm)
                initial = vm.drive_stats()
                vm.press("t")
                run.label(vm, 264, 57, "Input trace", size=2)
                vm.press("t")
                run.menu(vm)
                check(
                    not radio.commands and not radio.interrupt,
                    "Radio started before request",
                )
                mode = "b" if boot else "a"
                if not boot:
                    time.sleep(0.3)
                vm.press(mode)
                run.label(vm, 404, 19, "BT ADVERTISING", run.CYAN, timeout=35)
                check(radio.advertising, "Advertising not active")
                if dest:
                    vm.save(dest / "advertising.png")
                count = radio.stats["resets"]
                if revision is not None:
                    check(
                        radio.loaded
                        and radio.fragments
                        and radio.ddc == blobs[radio.firmware + ".DDC"],
                        "Cold boot incomplete",
                    )
                else:
                    check(not radio.fragments and not radio.ddc, "Unexpected download")
                r, report = asyncio.run(live(vm, radio, key, dest))
                check(radio.stats["resets"] == count, "Unexpected USB reset")
                report.update(
                    record(vm, initial, image),
                    revision=revision,
                    activation=mode,
                    trace_before_start=True,
                    usb_redir_stream_after_stop=radio.interrupt,
                    fragments=radio.fragments,
                    radio_resets_during_trial=0,
                )
                return r, report
            except BaseException:
                if dest:
                    vm.save(dest / "failure.png")
                raise


def rehearse(files, control_files, empty, accel, blobs, dest):
    print(accel, "control", flush=True)
    clean, base = control(control_files, accel, dest)
    report = {"control": dict(base, timing=clean.get("timing"))}
    if blobs:
        cases = (("cold", 16), ("ready", None))
    else:
        cases = (("ready", None),)
    for name, rev in cases:
        print(accel, name, flush=True)
        main = name == cases[0][0]
        r, row = exercise(files, accel, blobs, rev, dest if main else None, boot=main)
        check(same_learning(r) == same_learning(clean), "Observing changed the result")
        row.update(
            timing=r.get("timing"),
            matched_reports=len(r["reports"]),
            matched_decisions=len(r["decisions"]),
            fields=r["fields"],
        )
        report[name] = row
    cases = ["no-key", "no-firmware", "other", "no-random", "removed"]
    if blobs:
        cases.append("split")
    for case in cases:
        print(accel, case, flush=True)
        subject = empty if case == "no-firmware" else files
        report[case] = failures.negative(subject, accel, dest, case, blobs=blobs)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    ap.add_argument("--firmware", type=Path)
    ap.add_argument(
        "--readback",
        type=Path,
        help="read the two public files from a provisioned study volume",
    )
    ap.add_argument(
        "--backup", type=Path, help="original private backup for verification"
    )
    ap.add_argument("--key-file", type=Path, default=provision.default_key())
    args = ap.parse_args()
    if bool(args.readback) != bool(args.backup) or (
        args.readback and not args.firmware
    ):
        ap.error("Readback needs --readback, --firmware and --backup together")
    files, manifest = build.bundle(args.firmware)
    controls, reference = lab.assemble(lab.snapshot())
    check(reference == manifest["control"], "Study changed")
    blobs = x86_ble_kit.inputs(args.firmware) if args.firmware else None
    if args.readback:
        files = provision.deploy(
            args.readback, args.backup, args.key_file, files, update=False
        )
    empty, reference = build.bundle() if args.firmware else (files, manifest)
    dest = args.output
    dest.mkdir(parents=True)
    results = {}
    for accel in ["kvm", "tcg"] if args.accel == "both" else [args.accel]:
        path = dest / accel
        path.mkdir()
        if args.readback:
            print(accel, "readback", flush=True)
            result, row = exercise(files, accel, blobs, 16, path, boot=True)
            results[accel] = {
                "cold": dict(
                    row, timing=result.get("timing"), **check_link.summary(result)
                )
            }
        else:
            results[accel] = rehearse(files, controls, empty, accel, blobs, path)
    (dest / "checks.json").write_text(
        json.dumps(
            {
                "source": "readback" if args.readback else "build",
                "manifest": manifest,
                "without_firmware": reference["observer"],
                "runs": results,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
