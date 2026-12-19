"""Aggregate dashboard input during transfers and signal a local check."""

from itertools import pairwise

from bench.x86_ble import check
from harness.cockpit import mouse, render

CHECK_BATCHES = 10


async def start(writer):
    """Put the instruction in the title visible on the map."""
    return await writer.report(
        "Wi-Fi",
        "running",
        "Tab twice + touchpad",
        "Wi-Fi input check",
        "Stop at INPUT DONE",
    )


async def finish(writer, result):
    detail = (
        f"{result['flips']} flips. {result['pad_reports']} pad reports"
        if result["intervals"]
        else "No paired readings"
    )
    return await writer.report("Wi-Fi", "running", "Input done", detail, "Wi-Fi open")


async def counters(op):
    """Only aggregate counters and draw times. Leave local input untouched."""
    view = await render.details(op)
    device = await mouse.inspect(op)
    return {
        "flips": view["flips"],
        "map_us": view["map_us"],
        "stats_us": view["stats_us"],
        "pad_reports": view["precision_reports"],
        "mouse_phase": device["phase"],
        "mouse_reports": device["reports"],
    }


def activity(batches, earliest):
    """Compare successive reads only within a batch that made progress."""
    result = {
        "samples": 0,
        "intervals": 0,
        "flips": 0,
        "pad_reports": 0,
        "mouse_reports": 0,
    }
    redraws = []
    phases = set()
    for batch in batches:
        samples = batch["input_samples"]
        result["samples"] += len(samples)
        check(batch["status_reads"] >= 2 * len(samples) + 1, "Missing station reads")
        completed = batch["completed"] - batch["objects"]
        for s in samples:
            check(
                all(type(v) is int and 0 <= v < 2**32 for v in s.values())
                and earliest <= s["start_ms"] <= s["end_ms"] <= batch["end_ms"]
                and completed <= s["before"] <= s["after"] < batch["completed"]
                and s["mouse_phase"] < len(mouse.PHASES),
                "Input read outside running batch",
            )
            phases.add(s["mouse_phase"])
            earliest, completed = s["end_ms"], s["after"]
        earliest = batch["end_ms"]
        for a, b in pairwise(samples):
            if a["after"] == b["before"]:
                continue
            result["intervals"] += 1
            for field in ("flips", "pad_reports", "mouse_reports"):
                check(b[field] >= a[field], "Input counter reset")
                result[field] += b[field] - a[field]
            # Each page remembers only its most recent redraw. A repeated
            # duration or several flips leave no unambiguous individual time.
            if b["flips"] == a["flips"] + 1:
                changed = [b[k] for k in ("map_us", "stats_us") if b[k] != a[k]]
                if len(changed) == 1:
                    redraws.extend(changed)
    return dict(result, redraws_us=redraws, mouse_phases=sorted(phases))
