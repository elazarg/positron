"""Exercise the resident Ganglion prototype on the disconnected QEMU dashboard."""

import argparse
import asyncio
import itertools
import json
import resource
import struct
import sys
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from bench.cockpit_focus import inspect
from bench.cockpit_witness import DIM, WHITE, reader
from bench.touch_observer import dashboard
from bench.x86_ble import check, panel
from harness import x86_touch as touch
from harness.cockpit import render
from tools import build_x86, kloc, live_x86, touch_observer


def build():
    """Include the test workload in both the runtime and the handoff charge."""
    _, base = touch_observer.unsigned(13)
    if base["sha256"] != touch_observer.GEN13_SHA:
        raise ValueError("Expected the measured generation 13")
    inputs = {name: (build_x86.SOURCE / name).read_bytes() for name in base["sources"]}
    additions = {
        name: (Path(__file__).parent / "operator" / name).read_bytes()
        for name in ("ganglion.h", "ganglion_demo.c")
    }
    lines = {name: len(kloc.strip_c(data.decode())) for name, data in additions.items()}
    total = base["resident_lines"] + sum(lines.values())
    if total > kloc.BUDGETS["stage2"]:
        raise ValueError(f"Dashboard handoff exceeds budget: {total}")
    raw = touch_observer.link_dashboard(
        inputs | additions,
        "ganglion_demo.c",
        14,
        None,
        entry="ganglion_entry",
    )
    body = raw[live_x86.HEADER.size :]
    return raw, {
        "baseline": base["sha256"],
        "sources": {k: sha256(v).hexdigest() for k, v in additions.items()},
        "lines": lines,
        "handoff_lines": total,
        "body_bytes": len(body),
        "sha256": sha256(body).hexdigest(),
    }


ARMS = {"retained": "g", "cleared": "c", "fixed": "f"}
WARM, COUNT = 32, 240
COLUMNS = [
    "elapsed_ms",
    "draw_us",
    "latency_us",
    "poll_us",
    "samples",
    "age_ms",
    "setting",
    "result",
]
RESULTS = [
    "ok",
    "watch",
    "try",
    "recall",
    "kept",
    "probe",
    "refer",
    "unknown",
    "undo",
    "expired",
    "fixed",
    "input",
]
SUMMARY = [
    "arm",
    "committed",
    "changes",
    "probes",
    "stale",
    "replay_rejected",
    "peak_us",
    "notices",
]


def show_notice(event, message, detail, action):
    """The observation comes from pixels, never from the expected decisions."""
    print(
        f"Edit {event:3}  {message:<22}  {detail:<36}  {action}",
        file=sys.stderr,
        flush=True,
    )


async def run(tmp, accel, arm, monitor=False):
    raw, metadata = build()
    async with dashboard(tmp, accel, 13) as (radio, op, capture, press, _, _, state):
        header = raw[: live_x86.HEADER.size]
        signed = header + live_x86.sign(tmp / "test.pem", header) + raw[len(header) :]
        await touch.connect(op, signed)
        state["generation"] = 14
        state["beliefs"][0]["title"] = "QEMU / Ganglion"
        await render.render(op, state)
        press("2")
        radio.disconnect()
        writes = op.transport.writes

        def pad():
            read = panel(capture())[0]
            return read(268, 186, 3) == "789"

        press("esc")
        for key in "789":
            press(key)
        check(pad(), "Local edit not visible")
        press("esc")
        await asyncio.sleep(1.3)
        check(inspect(capture())["outlines"] == [2], "Lost pin before test")
        visible, notices = [], []
        images = 0
        started = time.monotonic()
        press(ARMS[arm])
        while True:
            await asyncio.sleep(0.075)
            shot = capture()
            images += 1
            read = reader(shot)
            counter = read(885, 68, 4, WHITE)
            elapsed = time.monotonic() - started
            check(elapsed < 110 and (visible or elapsed < 6), "No progress")
            if not counter or not counter.strip().isdigit():
                continue
            event = int(counter)
            if not visible or event != visible[-1]:
                visible.append(event)
            message = read(660, 85, 22, WHITE, 2)
            detail = read(660, 126, 44, DIM)
            action = read(660, 178, 22, WHITE, 2)
            if (
                message
                and detail
                and action
                and (not notices or message != notices[-1][1])
            ):
                notices.append([event, message, detail, action])
                if monitor:
                    show_notice(*notices[-1])
            if event == WARM + COUNT and message == "DEMO FINISHED":
                break
        view = inspect(shot)
        press("esc")
        preserved = pad()
        press("esc")
        untouched = radio.advertising and op.transport.writes == writes
        op.transport.connect()
        info = (await op.request(offset=24)).data
        report = dict(zip(SUMMARY, struct.unpack("<8I", info), strict=True))
        trace = []
        for page in range((WARM + COUNT) // 4):
            block = (await op.request(offset=30 + page)).data
            trace.extend(list(r) for r in struct.iter_unpack("<8I", block))
        return {
            "images": images,
            "platform": accel,
            "arm": arm,
            "build": metadata,
            "detached_s": round(elapsed, 3),
            "detached": untouched,
            "pad_preserved": preserved,
            "view": view,
            "visible": visible,
            "progress": notices,
            "report": report,
            "columns": COLUMNS,
            "results": RESULTS,
            "trace": trace,
        }


def score(run):
    """Recompute timing and check effects, decisions and screen separately."""
    arm = run["arm"]
    report = run["report"]
    check(
        run["columns"] == COLUMNS and run["results"] == RESULTS, "Unknown trace format"
    )
    check(report["arm"] == ord(ARMS[arm]), "Wrong arm")
    check(len(run["trace"]) == WARM + COUNT, "Incomplete trace")
    rows = [dict(zip(COLUMNS, record, strict=True)) for record in run["trace"]]
    previous = samples = 0
    for row in rows:
        check(all(type(v) is int and v >= 0 for v in row.values()), "Bad counter")
        check(
            row["elapsed_ms"] > previous and row["samples"] >= samples, "Time reversed"
        )
        check(
            row["draw_us"] <= row["latency_us"]
            and row["poll_us"] <= row["latency_us"] - row["draw_us"] + 1,
            "Bad interval",
        )
        check(row["setting"] <= 2 and row["result"] < len(RESULTS), "Bad decision")
        previous, samples = row["elapsed_ms"], row["samples"]
    trial = rows[WARM:]
    decisions = [RESULTS[r["result"]] for r in trial]
    settings = [r["setting"] for r in trial]
    latencies = [r["latency_us"] for r in trial]
    p95 = sorted(latencies)[(95 * COUNT + 99) // 100 - 1]
    healthy = range(24)
    affected = range(26, 34)
    observed = {msg for event, msg, _, _ in run["progress"] if event > WARM}
    probes = sum(d == "probe" for d in decisions)
    changes = sum(a != b for a, b in itertools.pairwise(settings))
    warm = rows[:WARM]
    warm_changes = sum(
        a["setting"] != b["setting"] for a, b in itertools.pairwise(warm)
    )
    warm_probes = sum(RESULTS[r["result"]] == "probe" for r in warm)
    view = run["view"]
    required = {"DEMO FINISHED"}
    if arm == "fixed":
        required.add("FIXED SETTING")
        correct = (
            all(x == "fixed" for x in decisions)
            and set(settings) == {2}
            and all(latencies[i] >= 50000 for i in affected)
        )
    else:
        required.update(
            {
                "INPUT STILL LATE",
                "INPUT DELAY",
                "REUSING SETTING" if arm == "retained" else "REDUCING REDRAWS",
            }
        )
        step = 2 if arm == "retained" else 1
        correct = (
            all(decisions[i] == "ok" and settings[i] == 0 for i in healthy)
            and decisions[24:26] == ["watch", "recall" if step == 2 else "try"]
            and trial[26]["draw_us"] < trial[25]["draw_us"] * 0.8
            and all(settings[i] == step and latencies[i] >= 50000 for i in affected)
            and decisions[26:28] == ["probe", "input"]
            and trial[27]["poll_us"] >= 50000
            and "undo" not in decisions
            and settings[-1] == 2
        )
    # A heartbeat and an independently observed pin each establish only
    # part of the graph claim. Count distinct samples in the timed interval.
    new_samples = trial[-1]["samples"] - rows[WARM - 1]["samples"]
    worst_age = max(r["age_ms"] for r in trial)
    # Recover the first observed timestamp for each distinct reading.
    stamps = {}
    for row in trial:
        stamps.setdefault(row["samples"], row["elapsed_ms"] - row["age_ms"])
    buckets = {(t - WARM * 250) // 1000 for t in stamps.values()}
    covered = len(set(range(60)) & buckets)
    checks = {
        "detached": run["detached"] and run["detached_s"] >= 60,
        "handoff": report["committed"] == WARM + COUNT
        and report["stale"] == report["replay_rejected"] == 1,
        "counters": report["changes"] == changes + warm_changes
        and report["probes"] == probes + warm_probes,
        "edits_visible": run["visible"] == list(range(1, WARM + COUNT + 1)),
        "local_text": run["pad_preserved"],
        "pin": view["view"] == "map"
        and view["outlines"] == [2]
        and view["pin"] == "2"
        and not view["stale"]
        and view["chart"].strip().isdigit(),
        "progress_visible": required <= observed,
        "decision": correct,
        "graph": new_samples >= 60 and covered == 60 and worst_age <= 1500,
        "latency": p95 < 50000,
    }
    last_late = max((i for i, us in enumerate(latencies) if us >= 50000), default=-1)
    recovery = None
    if last_late + 1 < COUNT and last_late >= 24:
        recovery = trial[last_late + 1]["elapsed_ms"] - (WARM + 25) * 250
    return {
        "checks": checks,
        "p95_us": p95,
        "worst_us": max(latencies),
        "late": sum(us >= 50000 for us in latencies),
        "recovery_ms": recovery,
        "samples": new_samples,
        "seconds_covered": covered,
        "max_age_ms": worst_age,
        "draw_us": sum(r["draw_us"] for r in trial),
        "probes": probes,
        "changes": changes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["kvm", "tcg"], default="kvm")
    parser.add_argument("--arm", choices=ARMS, default="retained")
    parser.add_argument(
        "--monitor",
        action="store_true",
        help="Show the dashboard messages read from pixels on standard error",
    )
    parser.add_argument(
        "--verify", type=Path, nargs="+", help="Rescore recordings offline"
    )
    args = parser.parse_args()
    if args.verify:
        ok = True
        for path in args.verify:
            result = json.loads(path.read_text())
            summary = score(result)
            if args.monitor:
                print(path, file=sys.stderr)
                for notice in result["progress"]:
                    show_notice(*notice)
            print(path, json.dumps(summary))
            ok &= all(summary["checks"].values())
        raise SystemExit(0 if ok else 1)
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        result = asyncio.run(run(Path(tmp), args.accel, args.arm, args.monitor))
    result["wall_s"] = round(time.monotonic() - started, 3)
    for name, who in [
        ("witness", resource.RUSAGE_SELF),
        ("children", resource.RUSAGE_CHILDREN),
    ]:
        times = resource.getrusage(who)
        result[name + "_cpu_s"] = round(times.ru_utime + times.ru_stime, 3)
    print(json.dumps(result, indent=2))
    if not all(score(result)["checks"].values()):
        raise SystemExit("Failed checks. Use --verify on the saved trace.")


if __name__ == "__main__":
    main()
