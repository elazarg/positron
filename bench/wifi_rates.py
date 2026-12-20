"""Recompute the verified Predator Wi-Fi rates from both laptops' reports."""

import argparse
import json
from datetime import datetime
from pathlib import Path
from statistics import median

from bench import wifi_join as join
from bench.x86_ble import check

ARCHIVE = (
    Path(__file__).with_name("results") / "x86-touch/wifi-application-physical.json"
)


def linked_rates(record):
    """Match station timings to eight owner receipts for each association."""
    owner = record["owner"]
    runs = [row for row in record["runs"] if row["mode"] == "linked"]
    n = join.LINKED_OBJECTS
    count = n * len(runs)
    # The owner served the earlier prototypes in the same group. Keep their
    # receipts in order but exclude those different programs from the rates.
    earlier = [row["load"]["join"] for row in record.get("prototypes", [])]
    offset = sum(bool(r["message"]["verified"]) for r in earlier)
    skipped = sum(flow["started"] for flow in owner["flows"][:offset])
    total = skipped + count
    check(
        runs
        and len(owner["transfers"]) == total
        and owner["messages"]["sent"] == owner["messages"]["verified"] == total,
        "Missing peer results",
    )
    triples = []
    durations = []
    for i, (row, flow) in enumerate(zip(runs, owner["flows"][offset:], strict=True)):
        build = row["load"]["build"]
        r = row["load"]["join"]
        series = r["series"]
        start = skipped + n * i
        receipts = owner["transfers"][start : start + n]
        check(
            (build["trial"], build["template_header_sha256"]) == join.recorded_program("linked")
            and r["passed"]
            and join.passed(r, "linked")
            and flow["started"] == flow["verified"] == n
            and all(
                t["verified"]
                and t["blocks_received"] == 16
                and t["blocks_sent"] >= 16
                and t["receipts"] > 0
                for t in receipts
            )
            and sum(t["blocks_sent"] for t in receipts) <= 4 * series["reads"]
            and sum(t["receipts"] for t in receipts) <= series["polls"]
            and sum(t["requests"] for t in receipts) <= r["tx"] - 4 - n
            and row["calibration"]["init"]["passed"]
            and all(
                c["stop_confirmed"]
                and c["translation_off"]
                and c["off"] == "yes"
                and c["restored"]
                for c in (row["calibration"], row)
            ),
            "Unverified series",
        )
        durations.append(series["elapsed_us"])
        triples.extend(series["times_us"])
    messages, down, up = zip(*triples, strict=True)
    # Bits per microsecond are decimal Mbit/s. Include the quiet interval
    # and every challenge in the average, only the payload in the numerator.
    return {
        "associations": len(runs),
        "objects": count,
        "bytes_each_way": 16384 * count,
        "series_us": durations,
        "series_Mbps": round(2 * 16384 * count * 8 / sum(durations), 3),
        "download_peak_Mbps": round(16384 * 8 / min(down), 3),
        "return_peak_Mbps": round(16384 * 8 / min(up), 3),
        "message_min_us": min(messages),
        "message_median_us": median(messages),
        "message_p95_us": sorted(messages)[(95 * count - 1) // 100],
        "message_max_us": max(messages),
    }


def rates(record, *, summary=False):
    """Require both copies and all cleanup confirmations before reporting a rate."""
    owner = record["owner"]
    check(
        record["enrollment"]["status"] == 1
        and owner["echo"]
        and owner["clean"]
        and owner["uplink_continuous"]
        and owner["uplink_after"]
        and record["erasure"]["status"] == 2
        and record["cleanup"]["interface_removed"]
        and record["cleanup"]["temporary_directory_removed"],
        "Incomplete session",
    )
    if any(row["mode"] == "library" for row in record["runs"]):
        from bench import wifi_library_rates

        return {"library": wifi_library_rates.rates(record, summary=summary)}
    if any(row["mode"] == "handbook" for row in record["runs"]):
        from bench import wifi_handbook_rates

        return {"handbook": wifi_handbook_rates.rates(record)}
    if any(row["mode"] == "resident" for row in record["runs"]):
        from bench import wifi_service_rates

        return {"resident": wifi_service_rates.rates(record)}
    if any(row["mode"] == "linked" for row in record["runs"]):
        return {"linked": linked_rates(record)}
    runs = [r for r in record["runs"] if r["mode"] in join.SINGLE_TRANSFERS]
    check(runs, "No transfer measurements")
    groups = {name: [] for name in join.SINGLE_TRANSFERS}
    for row, receipt in zip(runs, owner["transfers"], strict=True):
        mode = row["mode"]
        r = row["load"]["join"]
        build = row["load"]["build"]
        t = r["transfer"]
        cycles = (row["calibration"], row)
        check(
            (build["trial"], build["template_header_sha256"]) == join.recorded_program(mode)
            and r["passed"]
            and join.passed(r, mode)
            and receipt["verified"]
            and receipt["blocks_received"] == 16
            and 16 <= receipt["blocks_sent"] <= 4 * t["reads"]
            and 0 < receipt["receipts"] <= t["polls"]
            and row["calibration"]["init"]["passed"]
            and all(
                c["stop_confirmed"]
                and c["translation_off"]
                and c["off"] == "yes"
                and c["restored"]
                for c in cycles
            ),
            "Unverified transfer",
        )
        down, up = t["down_us"], t["up_us"]
        check(
            down + up + r["message"]["elapsed_us"] <= r["elapsed_us"],
            "Overlapping measurements",
        )
        start, end = (
            datetime.strptime(utc, "%H:%M:%S")
            for utc in (row["start_utc"], row["card"]["utc"])
        )
        # Pair directions within a run before summarizing. A long pause
        # can occur in either half of a single exchange.
        groups[mode].append(
            {
                "download_us": down,
                "return_us": up,
                "both_us": down + up,
                "download_KiB_s": 16e6 / down,
                "return_KiB_s": 16e6 / up,
                "both_KiB_s": 32e6 / (down + up),
                "station_us": r["elapsed_us"],
                "signed_bytes": sum(c["signed_bytes"] for c in cycles),
                "upload_s": sum(c["upload_s"] for c in cycles),
                "dashboard_s": (end - start).seconds,
            }
        )
    return {
        mode: {
            "runs": len(rows),
            "median": {k: round(median(v[k] for v in rows), 2) for k in rows[0]},
        }
        for mode, rows in groups.items()
        if rows
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, nargs="?", default=ARCHIVE)
    parser.add_argument(
        "--summary",
        action="store_true",
        help="omit the per-guide details in library reports",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            rates(json.loads(args.record.read_text()), summary=args.summary), indent=2
        )
    )
