"""Can a fresh input module ask for a movement that separates two channels?"""

import argparse
import json
import subprocess
from pathlib import Path

from bench.portable_boot.guest import guest
from bench.portable_boot.observe import wait
from tools.build_x86 import ROOT

from . import build, check_link, fixture, run
from .replay import replay
from .wire import check

FIXED = "3d2c7904da5d1671250edce2a8563bddd4baf71a"
CASES = ("fixed", "distance-x", "distance-y", "mirror-x", "wrong-way")


def fixed_control():
    # Rebuild only the original allowlisted inputs. Both modules see the
    # same independent device, including its uninformative field names.
    snapshot = {
        p: subprocess.check_output(
            ["git", "cat-file", "blob", FIXED + ":" + p], cwd=ROOT
        )
        for p in build.INPUTS
    }
    files, info = build.assemble(snapshot, version="v0.13.15-lab")
    original = ROOT / "bench/results/input-lab/v0.13.15/control.json"
    expected = json.loads(original.read_text())["manifest"]
    check(info["inputs"] == expected["inputs"], "Changed control sources")
    return files, info


def check_reports(trial, case):
    data = replay(trial, reports=True)
    rows = data["decisions"]
    check([row["cue"] for row in rows[:3]] == ["rest", "right", "down"], "Initial cues")
    if case == "fixed":
        check(
            data["reason"] == "unclear axes" and len(rows) == 3, "Control did not stop"
        )
        return
    vertical = case == "distance-y"
    probe = "down and back" if vertical else "right and back"
    check(rows[2]["next"] == probe, "Wrong question")
    check(rows[2]["candidates"] == ([1, 2] if vertical else [2, 1]), "Initial tie")
    # Independent of the estimator. Check the fixture really did supply
    # two possible readings, then inspect both during the reversal.
    x, y = 2048, 2048
    distance = 0
    changes = []
    for item in data["reports"]:
        packet = bytes.fromhex(item["bytes"])
        check(len(packet) == 6, "Unexpected sample")
        raw = int.from_bytes(packet, "little")
        a, b, word = (raw >> 31) & 4095, (raw >> 19) & 4095, raw & 65535
        step = y - b if vertical else a - x
        distance += abs(step)
        check(word == (a if case == "mirror-x" else distance), "Wrong auxiliary field")
        if item["cue"] == probe:
            changes.append(step)
        x, y = a, b
    check(changes == [*run.STROKE, *(-v for v in run.STROKE)], "Missing reversal")
    if case == "mirror-x":
        check(data["reason"] == "unresolved sweep" and len(rows) == 4, "Accepted a tie")
        return
    check(rows[3]["candidates"] == [1, 1] and rows[3]["next"] == "click", "New axis")
    check(data["fields"] == [[31, 12, 1], [19, 12, -1], [16, 1, 1]], "Wrong assignment")
    frozen = rows[5]["choice"]
    check(all(r["choice"] == frozen for r in rows[6:]), "Refitted on a check")
    if case == "wrong-way":
        check(data["reason"] == "wrong direction", "Accepted a bad prediction")
    else:
        check(data["verdict"] == "passed", "No target click")


def exercise(vm, case, dest):
    fixed = case == "fixed"
    vertical = case == "distance-y"
    run.first_strokes(vm, pad=True)
    if fixed:
        vm.press("ret")
        run.rejected(vm, "No unique axes")
    else:
        run.next_step(vm, "Down and back" if vertical else "Right and back")
        run.label(vm, 40, 225, "Which field changes direction", run.CYAN)
        if case == "distance-x":
            vm.save(dest / "question.png")
        run.stroke(vm, "down" if vertical else "right")
        run.stroke(vm, "up" if vertical else "left")
        if case == "mirror-x":
            vm.press("ret")
            run.rejected(vm, "The return stroke")
        else:
            run.next_step(vm, "Click twice")
            run.click(vm)
            run.click(vm)
            run.next_step(vm, "Hold, then release")
            run.click(vm, held=True)
            if case == "wrong-way":
                run.next_step(vm, "Move left")
                run.stroke(vm, "right")
                vm.press("ret")
                run.rejected(vm, "The new movement disagreed")
            else:
                run.check_motion(vm)
                run.click(vm, held=True)
                run.label(vm, 40, 104, "Check passed", run.GREEN, 2)
    trial, result = check_link.optical(vm, dest, case)
    check_reports(trial, case)
    passed = case.startswith("distance-")
    check((result["verdict"] == "passed") == passed, "Wrong verdict")
    if passed:
        # The firmware fixture occupies the USB mouse. Only the new path
        # can report this movement to the portable workspace.
        vm.press("ret")
        wait(vm.capture, lambda s: s.home(build.VERSION), "portable map")
        for _ in range(3):
            vm.mouse(-40, -34)
        run.click(vm, held=True)
        wait(
            vm.capture,
            lambda s: s.selected("PROCESSOR") and s.card(2, "INPUT RECEIVED"),
            "live selection",
        )
    else:
        vm.press("esc")
        version = "v0.13.15-lab" if fixed else build.VERSION
        wait(vm.capture, lambda s: s.home(version), "keyboard fallback")
    vm.press("esc", "s", "u", "n")
    wait(vm.capture, lambda s: s.note("sun"), "keyboard after test")
    return {
        **check_link.summary(result),
        "cues": [row["cue"] for row in result["decisions"]],
        "selected": "processor" if passed else None,
        "edited": "sun",
        "trace_sha256": build.digest(trial.contents()),
    }


def one(files, case, accel, dest):
    field = "distance-x" if case in ("fixed", "wrong-way") else case
    image = fixture.image(files, auxiliary=field)
    with guest(image, accel, 1280, 800, mouse=True) as vm:
        try:
            run.label(vm, 20, 55, "Choose one input", size=2, timeout=35)
            initial = vm.drive_stats()
            result = exercise(vm, case, dest)
            vm.no_writes(image)
            final = vm.drive_stats()
            check(initial["internal"] == final["internal"], "Internal disk activity")
            return {
                "case": case,
                "auxiliary": field,
                "result": result,
                "image_sha256": build.digest(image),
                "qemu": vm.qmp.execute("query-version")["qemu"],
                "initial": initial,
                "drives": final,
            }
        except Exception:
            vm.save(dest / "failure.png")
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    fixed, old = fixed_control()
    files, _, _, manifest = build.distribution()
    rows = {}
    for accel in ("kvm", "tcg") if args.accel == "both" else (args.accel,):
        dest = args.output / accel
        dest.mkdir()
        rows[accel] = []
        for case in CASES:
            print(accel, case, flush=True)
            selected = fixed if case == "fixed" else files
            rows[accel].append(one(selected, case, accel, dest))
    report = {"baseline": FIXED, "fixed": old, "manifest": manifest, "runs": rows}
    (args.output / "checks.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
