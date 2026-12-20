"""Recompute command startup and local activity on the USB station."""

from itertools import pairwise
from math import isfinite
from statistics import median

from bench import wifi_input
from bench.x86_ble import check
from tools import usb_programs


def uploads(cycle, catalog, versions, *, full=None):
    """Check USB bindings and any separately pinned full program bodies."""
    full = full or {}
    programs = [
        {"size": full[v], "width": full[v]} if v in full else catalog[str(v)]
        for v in versions
    ]
    times = cycle["uploads_s"]
    check(
        cycle["versions"] == versions
        and cycle["staging"] == ["full" if v in full else "usb" for v in versions]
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
    sequence = [
        e["event"] for e in events if e["event"] not in ("ready", "status", "blocked")
    ]
    starts = set()
    ends = {}
    previous = 0
    batches = station["batches"]
    for window in station.get("input_checks", ()):
        first = window["first_batch"]
        limit = first + window["batches"]
        check(
            station["interactive"]
            and previous <= first < limit <= len(batches)
            and window["batches"] <= wifi_input.CHECK_BATCHES,
            "Invalid input check range",
        )
        earliest = (
            batches[first - 1]["end_ms"] if first else station["opened"]["active_ms"]
        )
        check(
            window["activity"] == wifi_input.activity(batches[first:limit], earliest),
            "Wrong input check result",
        )
        starts.add(first)
        ends[limit - 1] = "end" in window
        previous = limit
    expected = ["event", "station"]
    for i, batch in enumerate(batches):
        if i in starts:
            expected.append("input_cue")
        expected.extend(["input_sample"] * len(batch.get("input_samples", [])))
        expected.append("batch")
        if i in ends:
            expected.append("input_result")
            if ends[i]:
                expected.append("input_cue")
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
                {
                    "objects": station["service"]["completed"],
                    **wifi_input.activity(
                        station["batches"], station["opened"]["active_ms"]
                    ),
                }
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
