"""Black-box rehearsals. The observer reads the guest's display and drive counters."""

import argparse
import json
import time
from pathlib import Path

from bench.portable_boot.guest import guest
from bench.portable_boot.observe import CYAN, DIM, GREEN, WHITE, wait
from tools import portable, x86_media

from . import build, check_link, fixture

AMBER = "ffca75"
MUTED = "91aabf"
STROKE = (8, 4, 6, 5, 5)
DIRECTIONS = {"right": (1, 0), "down": (0, 1), "left": (-1, 0), "up": (0, -1)}


def require(value, what):
    if not value:
        raise ValueError(what)


def label(vm, x, y, message, color=WHITE, size=1, timeout=5):
    # 1280 by 800 with 2x glyphs leaves 20 logical rows above the lab.
    return wait(
        vm.capture, lambda s: s.says(x, y + 20, message, color, size), message, timeout
    )


def menu(vm):
    label(vm, 20, 55, "Choose one input", size=2, timeout=35)
    label(vm, 500, 332, "ESC  OPEN MAP")
    label(vm, 156, 19, "INPUT LAB   /   " + build.VERSION.upper(), CYAN)


def next_step(vm, name, key="ret"):
    vm.press(key)
    label(vm, 40, 104, name, size=2)


def stroke(vm, direction):
    x, y = DIRECTIONS[direction]
    for v in STROKE:
        vm.mouse(x * v, y * v)


def click(vm, held=False):
    vm.mouse(0, 0, True)
    if held:
        time.sleep(0.8)
    vm.mouse(0, 0, False)


def first_strokes(vm, pad=False, swapped=False, *, key=None):
    next_step(vm, "Rest the pointer", key or ("1" if pad else "2"))
    label(vm, 20, 56, "HID I/O" if pad else "USB I/O", CYAN)
    next_step(vm, "Move right")
    stroke(vm, "down" if swapped else "right")
    next_step(vm, "Move down")
    stroke(vm, "right" if swapped else "down")


def fit(vm, pad=False, swapped=False, *, key=None):
    first_strokes(vm, pad, swapped, key=key)
    next_step(vm, "Click twice")
    click(vm)
    click(vm)


def rejected(vm, reason):
    label(vm, 40, 104, "No assignment", AMBER, 2)
    label(vm, 40, 138, reason)


def check_motion(vm):
    next_step(vm, "Move left")
    stroke(vm, "left")
    next_step(vm, "Move up")
    stroke(vm, "up")
    next_step(vm, "Click the target")
    for _ in range(4):
        vm.mouse(46, 8)


def outcome(vm, pad, dest):
    click(vm, held=pad)
    label(vm, 40, 104, "Check passed", GREEN, 2)
    # Check offsets, widths, polarity, intervention count and number of
    # reports in each window against the fixture, independently of its policy.
    slots = ["31 / 12", "19 / 12", "16 / 1"] if pad else ["8 / 8", "16 / 8", "0 / 1"]
    for x, value in zip((136, 326, 474), slots, strict=True):
        bit, width = value.split(" / ")
        label(vm, x, 199, bit + " ")
        label(vm, x + 6 * (len(bit) + 3), 199, width + " ")
    if pad:
        label(vm, 374, 199, "INV", CYAN)
    counts = [0, 5, 5, 4, 3 if pad else 0, 5, 5, 7 if pad else 6]
    for i, count in enumerate(counts):
        label(vm, 40 + 70 * i, 268, str(count) + " ")
    label(vm, 94, 171, str(sum(counts)) + " ")
    if dest:
        vm.save(dest / ("pad.png" if pad else "usb.png"))
    _, record = check_link.optical(vm, dest, "pad" if pad else "usb")
    require(
        record["verdict"] == "passed" and record["samples"] == sum(counts),
        "Recorded assignment",
    )
    require(
        [f"{bit} / {width}" for bit, width, _ in record["fields"]] == slots,
        "Recorded fields",
    )
    label(vm, 40, 104, "Check passed", GREEN, 2)
    vm.press("ret")
    wait(vm.capture, lambda s: s.home(build.VERSION), "portable map")
    for _ in range(3):
        vm.mouse(-40, -34)
    click(vm, held=pad)
    wait(
        vm.capture,
        lambda s: s.selected("PROCESSOR") and s.card(2, "INPUT RECEIVED"),
        "click with inferred mapping",
    )
    vm.press("esc", "d", "4", "2")
    wait(vm.capture, lambda s: s.note("d42"), "edit note")
    vm.press("esc", "r")
    menu(vm)
    vm.press("esc")
    wait(vm.capture, lambda s: s.home(build.VERSION), "return to map")
    vm.press("esc")
    wait(vm.capture, lambda s: s.note("d42"), "note after reset")
    return {
        "fields": slots,
        "trace": check_link.summary(record),
        "inverted_y": pad,
        "counts": counts,
        "selected": "PROCESSOR",
        "note_retained": True,
    }


def check_records(vm, dest):
    # A second driver owns the test mouse. We must leave it in place.
    vm.press("2")
    label(vm, 20, 267, "OPEN BY DRIVER", AMBER)
    label(vm, 118, 267, "BOUND", CYAN)
    label(vm, 186, 267, "800000000000000F")
    _, record = check_link.optical(vm, dest, "bound")
    require(
        record["reply"]["operation"] == "OPEN BY DRIVER"
        and record["reply"]["owner"] == "BOUND"
        and record["reply"]["efi"] == "800000000000000F",
        "Recorded rejection",
    )
    vm.press("i")
    label(vm, 20, 54, "Firmware records", size=2)
    label(vm, 20, 293, "OPEN BY DRIVER", AMBER)
    for row, idx, addr in [(0, "00000007", "00000042"), (1, "00000008", "00000063")]:
        y = 105 + 89 * row
        label(vm, 314, y + 12, idx)
        label(vm, 110, y + 35, "10203040")
        label(vm, 276, y + 59, addr)
    if dest:
        vm.save(dest / "records.png")
    vm.press("i")
    menu(vm)


def positive(vm, pad, dest):
    menu(vm)
    label(vm, 231, 148, "REPORTED" if pad else "UNAVAILABLE", CYAN if pad else MUTED)
    if dest and not pad:
        vm.save(dest / "menu.png")
    if pad:
        check_records(vm, dest)
        fit(vm, True)
        next_step(vm, "Hold, then release")
        click(vm)
        click(vm)
        vm.press("ret")
        rejected(vm, "Button unclear")
        vm.press("r")
        menu(vm)
    fit(vm, pad)
    if pad:
        next_step(vm, "Hold, then release")
        click(vm, held=True)
    check_motion(vm)
    res = outcome(vm, pad, dest)
    if pad:
        res.update(
            repeated_quick_clicks="rejected",
            longer_hold="passed",
            owned_usb="open_denied",
            matched_catalog_records=2,
        )
    return res


def add_mouse(vm, n):
    vm.qmp.execute(
        "device_add",
        driver="usb-mouse",
        id="mouse" + str(n),
        bus="usb.0",
        port=str(n + 1),
    )
    time.sleep(1.0)
    vm.press("r")
    menu(vm)


def controls(vm, dest):
    menu(vm)
    label(vm, 231, 148, "UNAVAILABLE", MUTED)
    label(vm, 536, 148, "UNAVAILABLE", MUTED)
    vm.press("1")
    label(vm, 20, 291, "Unavailable", AMBER)
    vm.press("2")
    label(vm, 20, 291, "Unavailable", AMBER)
    for key in ("3", "4"):
        next_step(vm, "Rest the pointer", key)
        label(vm, 20, 56, "FIRMWARE", CYAN)
        vm.press("ret", "ret")
        label(vm, 40, 104, "No assignment", AMBER, 2)
        _, record = check_link.optical(vm, dest, "silent" + key)
        require(
            record["reason"] == "silent" and record["samples"] == 0,
            "Empty firmware control",
        )
        vm.press("r")
        menu(vm)
    add_mouse(vm, 1)
    label(vm, 536, 148, "REPORTED", CYAN)
    add_mouse(vm, 2)
    label(vm, 536, 148, "MULTIPLE", CYAN)
    vm.press("2")
    label(vm, 20, 291, "Multiple matches", AMBER)
    vm.qmp.execute("device_del", id="mouse2")
    time.sleep(1)
    vm.press("r")
    menu(vm)
    fit(vm, swapped=True)
    next_step(vm, "Move left")
    stroke(vm, "left")
    vm.press("ret")
    rejected(vm, "The new movement disagreed")
    _, record = check_link.optical(vm, dest, "swapped")
    require(record["reason"] == "wrong direction", "Swapped trial")
    vm.press("r")
    menu(vm)
    fit(vm)
    check_motion(vm)
    vm.mouse(0, 0, True)
    label(vm, 458, 255, "RELEASE")
    vm.qmp.execute("device_del", id="mouse1")
    rejected(vm, "Source lost")
    _, record = check_link.optical(vm, dest, "lost")
    require(record["reason"] == "source or format changed", "Lost source")
    vm.press("esc")
    wait(vm.capture, lambda s: s.home(build.VERSION), "map with no mouse")
    vm.press("d")
    wait(
        vm.capture,
        lambda s: s.says(268, 170, "Not installed", DIM, 2),
        "empty native pin",
    )
    return {
        "missing": "unavailable",
        "empty_firmware_controls": 2,
        "two_mice": "rejected",
        "swapped": "rejected",
        "removed_while_pressed": "rejected",
        "native": "absent",
    }


def fallback(vm, case):
    vm.press("d")
    status = "Not installed" if case == "absent" else "File check failed"
    wait(vm.capture, lambda s: s.says(268, 97, status, CYAN, 2), "driver status")
    wait(
        vm.capture, lambda s: s.says(268, 162, "Not installed", DIM, 2), "native status"
    )
    vm.press("esc", "esc", "o", "k")
    wait(vm.capture, lambda s: s.note("ok"), "note without a driver")
    return {"driver": status, "native": "absent", "edit": "ok"}


def previous_control(root):
    """Check the old build against the published control before mixing files."""
    record = Path(__file__).parents[1] / "results/input-radio/v0.13.14/portable.json"
    expected = json.loads(record.read_text())["manifest"]
    files, _, _, actual = build.distribution(root, version=expected["version"])
    require(actual == expected, "Expected the archived v0.13.14-lab control")
    return files, actual


def rehearse(files, accel, dest=None, *, short=False, previous=None):
    runs = []
    disk = build.media(files)
    cases = ["usb", "synthetic-pad", "controls", "absent", "damaged", "monitor"]
    if previous:
        cases = ["old-module", "old-workspace"]
    elif short:
        cases = ["usb"]
    for case in cases:
        print(accel, case, flush=True)
        pad = case == "synthetic-pad"
        image = fixture.image(files) if pad else disk
        version = build.VERSION
        optional = case in ("absent", "damaged", "old-module", "old-workspace")
        if previous:
            old, manifest = previous
            name = portable.MOUSE if case == "old-module" else x86_media.PATH
            if name == x86_media.PATH:
                version = manifest["version"]
            image = build.media({**files, name: old[name]})
        if case == "absent":
            image = x86_media.build(files[x86_media.PATH])
        if case == "damaged":
            damaged = bytearray(files[portable.MOUSE])
            damaged[-1] ^= 1
            image = x86_media.build(
                files[x86_media.PATH],
                drivers=[
                    (portable.MOUSE_FILE, bytes(damaged)),
                    (portable.NATIVE_FILE, files[x86_media.PATH]),
                ],
            )
        w, h = (1920, 1080) if optional else (1280, 800)
        with guest(image, accel, w, h, mouse=case != "controls") as vm:
            try:
                if optional:
                    wait(
                        vm.capture,
                        lambda s, version=version: s.home(version),
                        "map without lab",
                        35,
                    )
                else:
                    menu(vm)
                initial = vm.drive_stats()
                if case == "monitor":
                    result = check_link.test_usb(vm, dest)
                elif optional:
                    result = fallback(vm, case)
                else:
                    result = (
                        controls(vm, dest)
                        if case == "controls"
                        else positive(vm, pad, dest)
                    )
                vm.no_writes(image)
                final = vm.drive_stats()
                if final["internal"] != initial["internal"]:
                    raise ValueError("Internal disk activity during interaction")
                runs.append(
                    {
                        "case": case,
                        "result": result,
                        "image_sha256": build.digest(image),
                        "qemu": vm.qmp.execute("query-version")["qemu"],
                        "mode": [w, h],
                        "initial": initial,
                        "drives": final,
                        "unchanged": True,
                    }
                )
            except Exception:
                if dest:
                    vm.save(dest / "failure.png")
                raise
    return runs


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    source = ap.add_mutually_exclusive_group()
    source.add_argument(
        "--readback", type=Path, help="Compare the mounted study volume before replay"
    )
    source.add_argument(
        "--mix-with",
        type=Path,
        help="Test mismatched files against the v0.13.14-lab source tree",
    )
    args = ap.parse_args()
    files, _, _, manifest = build.distribution()
    if args.readback:
        from .volume import read_study

        files = read_study(args.readback, files)
    args.output.mkdir(exist_ok=False, parents=True)
    results = {
        "source": "readback" if args.readback else "build",
        "manifest": manifest,
        "runs": {},
    }
    previous = previous_control(args.mix_with) if args.mix_with else None
    if previous:
        results["previous"] = previous[1]
    for accel in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
        results["runs"][accel] = rehearse(
            files,
            accel,
            args.output if not results["runs"] else None,
            short=bool(args.readback),
            previous=previous,
        )
    (args.output / "checks.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
