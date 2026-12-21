"""Drive the existing QEMU mouse at a faster cadence than the human script."""

import time

from bench.input_lab import check_link, run
from bench.input_lab.replay import replay
from bench.input_lab.wire import check

STEPS = 128


def run_burst(vm, dest):
    vm.press("r")
    run.menu(vm)
    run.next_step(vm, "Rest the pointer", "2")
    elapsed = []
    for cue, axis in (("Move right", "x"), ("Move down", "y")):
        run.next_step(vm, cue)
        start = time.monotonic_ns()
        for _ in range(STEPS):
            vm.qmp.execute(
                "input-send-event",
                events=[{"type": "rel", "data": {"axis": axis, "value": 1}}],
            )
            time.sleep(0.002)
        elapsed.append(time.monotonic_ns() - start)
        time.sleep(0.24)
    run.next_step(vm, "Click twice")
    run.click(vm)
    run.click(vm)
    run.check_motion(vm)
    run.click(vm)
    run.label(vm, 40, 104, "Check passed", run.GREEN, 2)
    trial, _ = check_link.optical(vm, dest, "burst")
    r = replay(trial, reports=True)
    check(r["verdict"] == "passed" and r["timing"], "Lost burst")
    rows = []
    for i, cue in enumerate(("right", "down")):
        reports = [bytes.fromhex(p["bytes"]) for p in r["reports"] if p["cue"] == cue]
        check(
            all(
                len(p) == 4 and not p[2 - i] and not p[0] and not p[3] for p in reports
            ),
            "Unexpected burst motion",
        )
        distance = sum(p[i + 1] for p in reports)
        check(distance == STEPS, "Movement lost or duplicated")
        rows.append(
            {
                "cue": cue,
                "elapsed_ns": elapsed[i],
                "host_steps": STEPS,
                "device_reports": len(reports),
                "distance": distance,
            }
        )
    return {"strokes": rows, "timing": r["timing"], **check_link.summary(r)}
