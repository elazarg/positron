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


def rates(record):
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
    runs = [r for r in record["runs"] if r["mode"] in join.TRANSFERS]
    check(runs, "No transfer measurements")
    groups = {name: [] for name in join.TRANSFERS}
    for row, receipt in zip(runs, owner["transfers"], strict=True):
        mode = row["mode"]
        r = row["load"]["join"]
        build = row["load"]["build"]
        t = r["transfer"]
        cycles = (row["calibration"], row)
        check(
            (build["trial"], build["template_header_sha256"]) == join.program(mode)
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
    print(
        json.dumps(rates(json.loads(parser.parse_args().record.read_text())), indent=2)
    )
