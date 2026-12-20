"""Qualify the keyboard operator on a standalone boot with two disposable writable disks.

Two questions are answered separately. `behaviour`: did the screen say the
gate did each requested kind of operation, refuse an invalid code and stay
parked. `storage`: did either disk see a write or discard. Neither result
stands in for the other, and a missing measurement fails its own result.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from bench.x86_link import read_screen, shown
from harness.rig.qmp import QmpClient
from harness.x86_boot import OVMF, _argv
from harness.x86_operator import code, expected
from tools import build_x86, x86_media, x86_radio


def add_radio(work, directory, lba):
    # Only mtools sees this partition offset. Its destination is a fresh local file.
    image = f"usb.img@@{lba*512}"
    subprocess.run(["mmd", "-i", image, "::/EFI/POSITRON"], cwd=work, check=True)
    for name, (_, digest) in x86_radio.FILES.items():
        with (directory/name).open("rb") as source:
            data = source.read(2*1024*1024)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected {name}")
        (work/name).write_bytes(data)
        subprocess.run(["mcopy", "-i", image, name, "::/EFI/POSITRON/"], cwd=work, check=True)


def snapshot(work, monitor):
    fields = ("wr_operations", "wr_bytes", "failed_wr_operations", "invalid_wr_operations",
              "unmap_operations", "failed_unmap_operations", "invalid_unmap_operations")
    devices = {row["device"]: row["stats"] for row in monitor.execute("query-blockstats")}
    names = ("stick", "internal")
    return dict(writes={d: {k: devices[d][k] for k in fields} for d in names},
                reads={d: devices[d]["rd_bytes"] for d in names},
                vars_sha256=sha256((work/"vars.fd").read_bytes()).hexdigest())


ACTIONS = ("load x dup mul 3 add", "set 99", "fault", "spin", "add 1", "xor 1", "xor 1", "run",
           "set 8", "run", "load x 8 lt x 1 add x if",
           "set 5", "run", "set 7", "run", "set 8", "run", "set 13", "run", "park")


def commands(work, monitor, *, pause=.075, boot=20, patience=4, settle=1):
    """Type every action and return (behaviour, storage).

    After each Enter the whole screen must match the controller's model:
    session, NEXT, VALUE, the operation the gate names and the outcome it
    reports. The right number after the wrong kind of operation fails. Two
    codes that must be refused are typed along the way, and one more after
    Park, which must change nothing.
    """
    steps = []
    behaviour = dict(passed=False, failure=None, steps=steps)
    points = {}

    def measure(name):
        try:
            points[name] = snapshot(work, monitor)
        except Exception as exc:  # a counter that cannot be read is a missing measurement
            points[name] = None
            points.setdefault("error", f"{type(exc).__name__}: {exc}")

    def look():
        monitor.execute("screendump", filename="screen.ppm")
        return (work/"screen.ppm").read_bytes()

    def wait_for(wanted, seconds, *, pending_program=False):
        """The first screen that satisfies `wanted`, else the last readable one, else None."""
        end = time.monotonic() + seconds
        seen = None
        while True:
            try:
                seen = read_screen(look(), pending_program=pending_program)
                if wanted(seen):
                    return seen
            except ValueError:
                pass
            if time.monotonic() >= end:
                return seen
            time.sleep(min(.1, seconds/4))

    def record(check, command, wanted, seen, extra=True):
        passed = seen == wanted and extra
        public = lambda screen: screen and {k: v for k, v in screen.items() if k != "session"}
        steps.append(dict(check=check, command=command, expected=public(wanted), observed=public(seen),
                          same_session=bool(seen) and seen["session"] == wanted["session"], passed=passed))
        if not passed and check == "entry":
            raise ValueError(f"Missing or different program entry before submitting {command}")
        if seen is None:
            raise TimeoutError(f"No readable screen after {command}")
        if not passed:
            raise ValueError(f"After {command} the screen showed {seen['state']} {seen['last']} "
                             f"NEXT {seen['next']} VALUE {seen['value']}, expected {wanted['state']} "
                             f"{wanted['last']} NEXT {wanted['next']} VALUE {wanted['value']}"
                             + ("" if extra else " and no change after Park"))

    def type_code(digits, *, load=None):
        def send(key):
            monitor.execute("send-key", keys=[dict(type="qcode", data=key)], **{"hold-time": 25})
            time.sleep(pause)
        for key in digits:
            send(key)
        if load is not None:
            wanted = dict(shown(model), prompt=None, entry=load[5:])
            record("entry", load, wanted, wait_for(wanted.__eq__, patience, pending_program=True))
        send("ret")

    def refuse(digits, why, model):
        """An invalid code must show CODE REJECTED and leave every other field alone."""
        type_code(digits)
        wanted = shown(dict(model, state="rejected"))
        record("rejection", why, wanted, wait_for(wanted.__eq__, patience))
        model["state"] = "rejected"

    try:
        first = wait_for(lambda screen: True, boot)
        if first is None:
            raise TimeoutError("No readable screen at boot")
        model = dict(session=first["session"], next=1, last="boot", state="ready", value=43)
        record("boot", "boot", shown(model), first)
        measure("ready")
        refuse(code(model["session"], 1, "run"), "run with no program loaded", model)
        for text in ACTIONS:
            digits = code(model["session"], model["next"], text)
            type_code(digits, load=text if text.startswith("load ") else None)
            model = expected(model, text)
            wanted = shown(model)
            record("command", text, wanted, wait_for(wanted.__eq__, patience))
            if text == "set 99":
                refuse(digits, "repeat of the accepted code for set 99", model)
        # A parked gate has halted. A correct code for the next sequence must do nothing at all.
        frame = look()
        type_code(code(model["session"], model["next"], "add 1"))
        time.sleep(settle)
        after = look()
        try:
            seen = read_screen(after)
        except ValueError:
            seen = None
        record("terminal", "add 1 after park", shown(model), seen, after == frame)
        behaviour["passed"] = True
    except (ValueError, TimeoutError) as exc:
        behaviour["failure"] = str(exc)
    finally:
        if "ready" not in points:
            measure("ready")
        monitor.execute("stop")
        measure("parked")
    return behaviour, storage(points.get("ready"), points.get("parked"), points.get("error"))


def storage(ready, parked, error=None):
    """Judge the disk counters on their own. `ready` and `parked` are the two snapshots."""
    failure = None
    if ready is None or parked is None:
        failure = f"No counters for both disks at both points. {error}"
    elif not all(ready["reads"].values()):
        failure = "Expected both disks to be visible to firmware"
    elif ready["vars_sha256"] != parked["vars_sha256"]:
        failure = "Firmware variable file changed during operator actions"
    else:
        active = sorted({name for point in (ready, parked) for name, stats in point["writes"].items()
                         if any(stats.values())})
        if active:
            failure = "Write or discard activity on " + " and ".join(active)
    return dict(passed=failure is None, failure=failure, ready=ready, parked=parked)


def verdict(report):
    """Every reason the run is not qualified. Empty only when both results are present and passed."""
    problems = []
    for name in ("behaviour", "storage"):
        result = report.get(name)
        if not result or result.get("passed") is not True:
            problems.append(f"{name}: {result['failure'] if result else 'no result'}")
    return problems


def _with_parent(args):
    if sys.platform != "linux":
        return args
    helper = Path(__file__).resolve().parents[1] / "harness/rig/with_parent.py"
    return [sys.executable, str(helper), str(os.getpid()), *args]


def trial(accel, radio=None):
    with tempfile.TemporaryDirectory() as path:
        work = Path(path)
        usb = build_x86.verified_image(link=True)
        media = x86_media.verify(usb)
        (work/"usb.img").write_bytes(usb)
        if radio:
            add_radio(work, radio, media["esp_first_lba"])
        # Use another valid EFI filesystem as the simulated internal disk.
        (work/"internal.img").write_bytes(build_x86.verified_image())
        for name in ("code", "vars"):
            shutil.copyfile(OVMF/f"OVMF_{name.upper()}_4M.fd", work/f"{name}.fd")

        def digests():
            return {name: sha256((work/name).read_bytes()).hexdigest()
                    for name in ("usb.img", "internal.img")}

        before = digests()
        args = _argv(accel, standalone=True)
        usb_index = args.index("if=none,id=stick,format=raw,readonly=on,file=usb.img")
        args[usb_index] = "if=none,id=stick,format=raw,readonly=off,file=usb.img"
        args += ["-drive", "if=none,id=internal,format=raw,readonly=off,file=internal.img",
                 "-device", "nvme,drive=internal,serial=TEST0001,bootindex=2"]
        with subprocess.Popen(_with_parent(args), cwd=work, stdin=subprocess.DEVNULL) as process:
            try:
                sock = str(work/"qmp.sock")
                QmpClient.wait_for_socket(sock, time.monotonic()+8)
                with QmpClient(sock, timeout=5) as monitor:
                    blocks = {b["device"]: b["inserted"] for b in monitor.execute("query-block")
                              if b["device"] in ("stick", "internal")}
                    if any(blocks[d]["ro"] for d in ("stick", "internal")):
                        raise RuntimeError("Test requires both disks to be writable")
                    behaviour, disks = commands(work, monitor)
                    monitor.execute("quit")
                    if process.wait(timeout=5):
                        raise RuntimeError("Unexpected emulator exit")
            finally:
                if process.poll() is None:
                    process.kill()
        after = digests()
        disks.update(before=before, after=after)
        if disks["passed"] and before != after:
            disks.update(passed=False, failure="A disk image differs after the run")
        return dict(accel=accel, efi_sha256=media["efi_sha256"], radio_files=bool(radio),
                    behaviour=behaviour, storage=disks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["tcg", "kvm"], default="tcg")
    parser.add_argument("--radio", type=Path, help="copy verified radio inputs with mtools")
    options = parser.parse_args()
    report = trial(options.accel, options.radio)
    print(json.dumps(report, indent=2))
    problems = verdict(report)
    if problems:
        raise SystemExit("Not qualified. " + " | ".join(problems))
