"""Recompute command startup and local activity on the USB station."""

from itertools import pairwise
from math import isfinite
from statistics import median

from bench.x86_ble import check
from harness.cockpit import mouse
from tools import usb_programs


def uploads(cycle, catalog, versions):
    """Compare both lengths with the exact catalog for this receiver."""
    programs = [catalog[str(v)] for v in versions]
    times = cycle["uploads_s"]
    check(
        cycle["versions"] == versions
        and cycle["staging"] == ["usb"] * len(versions)
        and cycle["signed_bytes"] == [usb_programs.HEADER + p["size"] for p in programs]
        and cycle["upload_bytes"]
        == [usb_programs.HEADER + p["width"] for p in programs]
        and len(times) == len(versions)
        and all(isfinite(t) and t > 0 for t in times)
        and round(sum(times), 3) == cycle["upload_s"],
        "Inconsistent USB staging",
    )
    return sum(cycle["upload_bytes"]), cycle["upload_s"]


def command_clock(row):
    """Host receipt times include launch, Bluetooth and the timing readback."""
    station = row["load"]["join"]
    events = row["progress_ms"]
    times = [0, *(e["ms"] for e in events), row["elapsed_ms"]]
    check(
        all(isfinite(b) and a <= b for a, b in pairwise(times))
        and row["elapsed_ms"] * 1000 >= station["elapsed_us"],
        "Inconsistent controller clock",
    )
    # A status command can occur at any prompt. It must never be
    # mistaken for the first completed batch or a second station.
    sequence = [e["event"] for e in events if e["event"] not in ("ready", "status")]
    expected = ["event", "station"]
    for i, batch in enumerate(station["batches"]):
        expected.extend(["input_sample"] * len(batch.get("input_samples", [])))
        expected.append("batch")
        if i == 0 and "live_edit" in station:
            expected.append("live_card")
    check(sequence == [*expected, "event"], "Missing or misplaced progress event")
    ready = next(e["ms"] for e in events if e["event"] == "station")
    first = next(e["ms"] for e in events if e["event"] == "batch")
    check(
        (first - ready) * 1000 >= station["batches"][0]["elapsed_us"],
        "First batch longer than controller interval",
    )
    return ready, first


def activity(station):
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
    earliest = station["opened"]["active_ms"]
    for batch in station["batches"]:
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


def summarize(record, rows):
    initial, final = record["initial"], record["reconnected"]
    check(
        all(
            initial[k] == final[k]
            for k in ("source", "generation", "digest", "enabled")
        )
        and not (initial["trial"] or initial["staged"]),
        "Different initial dashboard",
    )
    catalog = usb_programs.installed(record["receiver"])
    automatic, interactive = [], []
    for row in rows:
        stage = row["load"]
        station = stage["join"]
        init_bytes, init_s = uploads(row["calibration"], catalog, [20, 30, 31, 63, 28])
        size, seconds = uploads(row, catalog, [20, 30, stage["build"]["trial"], 28])
        ready, first = command_clock(row)
        if station["interactive"]:
            interactive.append(
                {"objects": station["service"]["completed"], **activity(station)}
            )
            continue
        # Automatic sessions always ask for a single object immediately.
        # An interactive operator can wait indefinitely or start with 64.
        automatic.append(
            {
                "upload_bytes": init_bytes + size,
                "upload_s": round(init_s + seconds, 3),
                "station_upload_bytes": row["upload_bytes"][2],
                "station_upload_s": row["uploads_s"][2],
                "station_ms": ready,
                "first_receipt_ms": first,
                "elapsed_ms": row["elapsed_ms"],
            }
        )
    return {
        "automatic": automatic,
        "median": {k: median(c[k] for c in automatic) for k in automatic[0]}
        if automatic
        else {},
        "interactive": interactive,
    }
