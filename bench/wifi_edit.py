"""Compare verified Wi-Fi card edits with the radio inactive on generation 13."""

import asyncio
import json
import time
from statistics import median

from bench import wifi_board as board
from bench import wifi_handbook as book
from bench import wifi_join as join
from bench import wifi_programs, wifi_reports
from bench.operator import progress
from bench.x86_ble import check
from harness.cockpit import render

# Reverse order on successive pairs to share any connection warmup or drift.
ORDER = ("full", "compact", "compact", "full") * 3
PAGES = {
    "full": [0, 1, 13, 14, 15, 22, 19, 17],
    "compact": [1, 13, 14, 22, 17],
}


def edit_calls(pages):
    snapshot = [[0, page] for page in pages]
    return [[0, 22], *snapshot, [12, 17], [0, 23], *snapshot]


def valid_calls(calls, expected, ack_ms, elapsed_us):
    """The write timer wraps the recorded request and rounds to 0.01 ms."""
    return (
        [call[:2] for call in calls] == expected
        and all(isinstance(t, int) and t > 0 for _, _, t in calls)
        and sum(t for _, _, t in calls) <= elapsed_us + 1
        and calls[expected.index([12, 17])][2] - 5 <= ack_ms * 1000 <= elapsed_us + 5
    )


class Timed:
    """Record only the operation, report number and elapsed time."""

    def __init__(self, operator):
        self.operator = operator
        self.calls = []

    def __getattr__(self, name):
        return getattr(self.operator, name)

    async def request(self, op=0, offset=0, data=b""):
        start = time.monotonic_ns()
        result = await self.operator.request(op, offset, data)
        self.calls.append([op, offset, (time.monotonic_ns() - start) // 1000])
        return result


async def edit(op, identity, number, mode):
    timed = Timed(op)
    at = time.time()
    event = {
        "v": 1,
        "seq": number,
        "source": "Wi-Fi",
        "state": "running",
        "now": "Testing dashboard",
        "evidence": f"Edit {number:02d}. Wi-Fi offline",
        "next": "Check readback",
    }
    data = progress.encode(event, at)
    wifi = {k: event[k].upper() for k in ("now", "state", "evidence")}
    wifi["utc"] = time.strftime("%H:%M:%S", time.gmtime(at))
    start = time.monotonic_ns()
    check(await render.keyboard(timed) == "dashboard", "Dashboard not in focus")
    verified = await progress.deliver(
        timed, data, wifi=wifi, companion=identity, full_sample=mode == "full"
    )
    return {
        "mode": mode,
        "elapsed_us": (time.monotonic_ns() - start) // 1000,
        "calls": timed.calls,
        "bytes": len(data),
        **verified,
    }


def summarize(rows):
    check(len({r["bytes"] for r in rows}) == 1, "Unequal edit sizes")
    result = {}
    for n, (row, mode) in enumerate(zip(rows, ORDER, strict=True), 1):
        check(
            row["mode"] == mode
            and valid_calls(
                row["calls"], edit_calls(PAGES[mode]), row["ack_ms"], row["elapsed_us"]
            )
            and row["generation"] == 13
            and row["effect"] == "applied"
            and row["wifi_card"]["evidence"] == f"EDIT {n:02d}. WI-FI OFFLINE"
            and row["frames"] == rows[0]["frames"]
            and row["edits"] == rows[0]["edits"] + n - 1
            and not row["retries"],
            "Inconsistent dashboard measurement",
        )
    for mode in PAGES:
        samples = [r for r in rows if r["mode"] == mode]
        result[mode] = {
            "edits": len(samples),
            "calls": len(samples[0]["calls"]),
            "median_ms": median(r["elapsed_us"] for r in samples) / 1000,
            "median_write_ms": round(median(r["ack_ms"] for r in samples), 3),
        }
    return result


def live_summary(deliveries):
    """Check the sequence after the last receipt, including all seven guide reads."""
    guides = [[0, 64 + i] for i in book.PROBES] + [[0, 39], [0, 40]]
    expected = {
        mode: guides + edit_calls(pages if mode == "full" else pages[1:])
        for mode, pages in PAGES.items()
    }
    groups = {mode: [] for mode in PAGES}
    for i, row in enumerate(deliveries):
        report = row.get("after_receipt", {})
        mode = ORDER[i % len(ORDER)]
        check(
            report.get("mode") == mode and "calls" in report and "live_edit" in row,
            "Missing edit timing",
        )
        # The opening card already verified the build for this connection.
        calls = report["calls"]
        elapsed = row["ready_ms"] - row["attempts"][-1]["request_ms"]
        check(
            valid_calls(
                calls,
                expected[mode],
                row["live_edit"]["ack_ms"],
                elapsed * 1000,
            )
            and row["live_edit"]["retries"] == 0
            and row["live_edit"]["effect"] == "applied",
            "Unexpected post-receipt operations",
        )
        reads = sum(t for _, _, t in calls[: len(guides)])
        updates = sum(t for _, _, t in calls[len(guides) :])
        groups[mode].append(
            {
                "publication_ms": row["batch_us"] / 1000,
                "receipt_ms": row["attempts"][-1]["request_ms"],
                "samples_ms": sum(t for _, _, t in calls[: len(book.PROBES)]) / 1000,
                "guide_reads_ms": reads / 1000,
                "dashboard_ms": updates / 1000,
                "after_receipt_ms": elapsed,
                "ready_ms": row["ready_ms"],
            }
        )
    return {
        mode: {
            "guides": len(samples),
            "calls": len(expected[mode]),
            "min_after_receipt_ms": min(
                round(r["after_receipt_ms"], 3) for r in samples
            ),
            "max_after_receipt_ms": max(
                round(r["after_receipt_ms"], 3) for r in samples
            ),
            **{key: round(median(r[key] for r in samples), 3) for key in samples[0]},
        }
        for mode, samples in groups.items()
        if samples
    }


async def measure(tmp, op, key, platform):
    prior = await board.ready(op)
    check(prior["generation"] == 13, "Need generation 13")
    translation = []

    async def verify_off():
        survey = await board.observe(tmp, op, key, platform)
        translation.append(survey["survey"]["translation"])
        check(translation[-1] == 1, "Need translation off")

    if platform == "physical":
        await verify_off()
    raw, meta = wifi_programs.loader("library").build(tmp, prior)
    # No group, no radio start and no DMA setup. Use the guest binding.
    bound, _ = join.bind(raw, None, "library")
    release = board.signed(key, bound)
    identity = (meta["trial"], release[24:56].hex())
    before = await board.state(op)
    stages = []

    async def collect(op):
        async def inactive():
            state = wifi_reports.load((await op.request(offset=24)).data)
            stages.append(state["stage"])
            check(state["stage"] == 0, "Unexpected loader activity")

        await inactive()
        rows = [await edit(op, identity, i, mode) for i, mode in enumerate(ORDER, 1)]
        await inactive()
        return rows

    rows, timing = await board.trial(
        op, release, prior, collect=collect, companion=True
    )
    check(await board.ready(op) == prior, "Dashboard did not return")
    if platform == "physical":
        await verify_off()
    after = await board.state(op)
    summary = summarize(rows)
    comparison = board.dashboard_report(before, after, applied_edits=len(rows))
    check(comparison["dashboard_counters_match"], "Unexpected frame or edit count")
    check(
        comparison["view_selection_and_mouse_preserved"],
        f"Foreground changed during edits ({comparison['dashboard_changes']})",
    )
    card = await progress.Progress(op).report(
        "Wi-Fi",
        "passed",
        "Dashboard tested",
        "12 edits. Wi-Fi offline",
        "Bluetooth ready",
    )
    return {
        "platform": platform,
        "build": meta,
        "translation_before_after": translation,
        "radio_stage_before_after": stages,
        "rows": rows,
        "summary": summary,
        **comparison,
        "restored": True,
        "final_card": card["wifi_card"],
        "retries": op.retries,
        **timing,
    }


if __name__ == "__main__":
    args = board.parser(__doc__).parse_args()
    print(json.dumps(asyncio.run(board.run(args, measure)), indent=2))
