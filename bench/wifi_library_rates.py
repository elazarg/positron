"""Match volume, serial, digest and receipt on both ends of each association."""

from itertools import pairwise
from math import isfinite
from statistics import median

from bench import wifi_direct as direct
from bench import wifi_handbook as book
from bench import wifi_handbook_rates as handbook
from bench import wifi_join as join
from bench import wifi_library as library
from bench import wifi_service as service
from bench import wifi_service_rates, wifi_startup
from bench.x86_ble import check
from tools import usb_programs

# Preserve the earlier physical trials outside the live release path.
EARLIER = {
    74: "9468922360ccdb5e4aec6e0d4116784069ec8cf770972113c595d1ab07babbde",
    75: "a12a2482a1fbec1996017f5ddf87d5cb29f02a1943d130330466810a85a653aa",
}
FULL = {74: 29184, 75: 29184, 76: 29184}


def verify_partial(station, peer):
    """Match a partial window to the failed read. It contributes no bytes."""
    t, local = station["transfer"], station["book"]
    check(
        station["service"]["final_phase"] == service.DOWNLOAD
        and station["traffic"]["status"] == station["tx_status"] == 0x83
        and join.message_ok(station["message"])
        and 0 < local["blocks"] == local["windows"] * 16 + t["down"].bit_count() < 1024
        and not any(v for k, v in local.items() if k not in ("blocks", "windows"))
        and 0 < peer["reads"] <= t["reads"] <= 384
        and local["blocks"] <= peer["distinct_blocks"] <= 1024
        and peer["distinct_blocks"] <= peer["blocks_sent"] <= 4 * peer["reads"],
        "Unverified interrupted download",
    )


def verify_failure(station, peer, catalog):
    """Only a final, unacknowledged request may follow the measured deliveries."""
    s = station["service"]
    entries = station["deliveries"]
    attempt = entries[-1]
    volume = attempt["volume"]
    check(
        station["passed"] is False
        and station["interactive"]
        and join.radio_ok(station)
        and join.paired_ok(station)
        and service.station_accounted(station, failed_tx=int(s["error"] == 15))
        and station["error"] == s["error"]
        and peer["serial"] == attempt["serial"] == s["requested"] == len(entries)
        and len(entries) <= direct.BOOK_LIMIT
        and 0 <= volume == peer["volume"] < len(catalog)
        and attempt["archive"] == catalog[volume]
        and peer["sha256"] == catalog[volume]["sha256"]
        and peer["accepted"] == peer["dropped"] == 0
        and "receipt_sha256" not in peer,
        "Inconsistent failed request",
    )
    if s["error"] in (15, 24):
        t = station["transfer"]
        check(
            not s["batch_us"]
            and t["clear"] == 1
            and not any(
                t[k] for k in ("checked", "confirmed", "writes", "polls", "error")
            )
            and set(attempt) == {"serial", "volume", "archive", "attempts"}
            and attempt["attempts"] == []
            and library.publications_ok(station, entries[:-1], pending=1),
            "Unexpected publication after a failed request",
        )
        if s["error"] == 15:
            return verify_partial(station, peer)
        # The owner opened the request. The station never began reading.
        message = station["message"]
        check(
            s["final_phase"] == service.CHALLENGE
            and station["tx_status"] == 1
            and s["max_wait_us"] >= 300000
            and message["sent"] == 72
            and not any(v for k, v in message.items() if k != "sent")
            and not any(station["book"].values())
            and not any(v for k, v in t.items() if k != "clear")
            and peer["reads"] == peer["blocks_sent"] == peer["distinct_blocks"] == 0,
            "Unverified opening timeout",
        )
        return
    # A local publication with matching Bluetooth reads still lacks
    # a peer receipt. It cannot earn a delivery or permit another request.
    check(
        not s["error"]
        and s["final_phase"] == service.IDLE
        and station["traffic"]["status"] == station["tx_status"] == 0
        and station["traffic"]["unconfirmed"] > 0
        and station["book"]["seen"] == 0
        and library.publications_ok(station, entries)
        and library.last_slot_ok(station)
        and handbook.blocks_ok(attempt, peer),
        "Unverified missing receipt",
    )


def match(station, flow, peers, catalog, drop_first):
    deliveries = station["deliveries"]
    failed = station.get("passed") is False
    check(
        0 < flow["started"] == len(peers) == len(deliveries)
        and flow["verified"] == len(deliveries) - failed
        and 0 <= flow.get("replies_repeated", 0) <= station["traffic"]["repeated"]
        and len(catalog) == len(library.VOLUMES)
        and catalog[0]["revision"] == catalog[1]["revision"]
        and catalog[0]["sha256"] != catalog[1]["sha256"],
        "Inconsistent library session",
    )
    if failed:
        verify_failure(station, peers[-1], catalog)
        deliveries, peers = deliveries[:-1], peers[:-1]
    results = []
    for n, (row, peer) in enumerate(zip(deliveries, peers, strict=True), 1):
        volume = row["volume"]
        check(
            row["serial"] == peer["serial"] == n
            and peer["volume"] == volume
            and 0 <= volume < len(catalog),
            "Unexpected guide or request number",
        )
        result = handbook.delivery(
            row, peer, catalog[volume], drop_first and n == 1, duration=row["batch_us"]
        )
        if "live_edit" in row:
            edit = row["live_edit"]
            card = edit["wifi_card"]
            ack = edit["ack_ms"]
            # The dashboard write is only one of the controller's operations
            # after the final receipt. The write timer rounds to 0.01 ms.
            remaining = row["ready_ms"] - row["attempts"][-1]["request_ms"]
            check(
                edit["effect"] == "applied"
                and 0 <= ack <= remaining + 0.01
                and card["now"] == f"{library.VOLUMES[volume]} {n} ready".upper()
                and card["evidence"] == row["tip"].upper(),
                "Inconsistent dashboard card",
            )
            result["dashboard_ack_ms"] = ack
        results.append(
            result
            | {
                "serial": n,
                "name": library.VOLUMES[volume],
                "opening_ms": row["message"]["elapsed_us"] / 1000,
                "first_receipt_ms": row["attempts"][0]["request_ms"],
                "confirmed_ms": row["attempts"][-1]["request_ms"],
                "ready_ms": row["ready_ms"],
            }
        )
    return results


def command_clock(row):
    station = row["load"]["join"]
    events = row["progress_ms"]
    times = [0, *(e["ms"] for e in events), row["elapsed_ms"]]
    trace = [e for e in events if e["event"] not in ("ready", "status", "expected")]
    # The CLI posts the opening and closing Wi-Fi cards with --progress.
    # A quiet run still reports every request and receipt on stderr.
    boundary = ["event"] if "card" in row else []
    expected = [*boundary, "station"]
    if "live_edit" in station:
        expected.append("live_card")
    starts = []
    deliveries = station["deliveries"]
    pending = station.get("passed") is False
    if pending:
        deliveries = deliveries[:-1]
    for i, d in enumerate(deliveries):
        if i == 2 and not station["interactive"]:
            expected.append("after_idle")
        starts.append(len(expected))
        expected.append("request")
        expected.extend(["handbook"] * len(d["attempts"]))
        if "live_edit" in d:
            expected.append("live_card")
        expected.append("delivered")
        # The station and controller are different clocks. Only compare intervals.
        check(
            d["attempts"][0]["request_ms"] * 1000 >= d["batch_us"]
            and d["ready_ms"] <= row["elapsed_ms"],
            "Inconsistent guide timing",
        )
    if pending:
        expected.append("request")
        expected.extend(["handbook"] * len(station["deliveries"][-1]["attempts"]))
    check(
        starts
        and [e["event"] for e in trace] == [*expected, *boundary]
        and all(isfinite(b) and a <= b for a, b in pairwise(times))
        and row["elapsed_ms"] * 1000 >= station["elapsed_us"],
        "Inconsistent library clock",
    )
    for start, d in zip(starts, deliveries, strict=True):
        check(
            (trace[start + 1]["ms"] - trace[start]["ms"]) * 1000 >= d["batch_us"],
            "Receipt observed before the transfer could finish",
        )
    # This window includes all readbacks, live edits and any operator pauses.
    last = next(e for e in reversed(trace) if e["event"] == "delivered")
    interval = last["ms"] - trace[starts[0]]["ms"]
    return {
        "station_ms": trace[len(boundary)]["ms"],
        "first_receipt_ms": trace[starts[0] + 1]["ms"],
        "request_span_ms": round(interval, 3),
        "span_Mbps": round(len(starts) * book.SIZE * 8 / (1000 * interval), 3),
        "elapsed_ms": row["elapsed_ms"],
    }


def idle_intervals(row):
    """Only count quiet time bracketed by two explicit status readings."""
    station = row["load"]["join"]
    samples = row.get("status_reads", [])
    delivered = 0
    positions = []
    for event in row.get("progress_ms", []):
        if event["event"] == "delivered":
            delivered += 1
        if event["event"] == "status":
            positions.append(delivered)
    check(positions == [s["completed"] for s in samples], "Misplaced status reading")
    result = []
    previous = station["opened"]
    for index, current in enumerate(samples):
        n = current["completed"]
        check(
            station["interactive"]
            and current["phase"] == service.IDLE
            and not current["error"]
            and previous["completed"]
            <= n
            == current["requested"]
            <= station["service"]["completed"]
            and previous["active_ms"]
            <= current["active_ms"]
            <= station["service"]["active_ms"]
            and current["commands"]
            == sum(len(d["attempts"]) for d in station["deliveries"][:n])
            and current["tx"]
            == current["done"]
            == (station["deliveries"][n - 1]["attempts"][-1]["tx"] if n else 4),
            "Inconsistent status reading",
        )
        if index and n == previous["completed"]:
            check(
                previous["turns"] < current["turns"],
                "Station stopped during idle interval",
            )
            result.append(current["active_ms"] - previous["active_ms"])
        previous = current
    return result


def warm_times(deliveries):
    """Use paired intervals and nearest-rank percentiles for follow-up requests."""
    samples = {
        key: [d[key] for d in deliveries]
        for key in ("opening_ms", "first_receipt_ms", "confirmed_ms", "ready_ms")
    }
    samples["publication_ms"] = [d["commit_us"] / 1000 for d in deliveries]
    samples["after_receipt_ms"] = [
        d["ready_ms"] - d["confirmed_ms"] for d in deliveries
    ]
    edits = [d["dashboard_ack_ms"] for d in deliveries if "dashboard_ack_ms" in d]
    if edits:
        samples["dashboard_ack_ms"] = edits
    low, middle, high = {}, {}, {}
    for name, values in samples.items():
        if values:
            values.sort()
            low[name] = round(values[0], 3)
            middle[name] = round(median(values), 3)
            high[name] = round(values[(95 * len(values) - 1) // 100], 3)
    return {
        "warm_deliveries": len(deliveries),
        "warm_edits": len(edits),
        "warm_min_ms": low,
        "warm_median_ms": middle,
        "warm_p95_ms": high,
    }


def staging(row, catalog):
    version = row["load"]["build"]["trial"]
    init_bytes, init_s = wifi_startup.uploads(
        row["calibration"], catalog, [20, 30, 31, 63, 28]
    )
    runtime_bytes, runtime_s = wifi_startup.uploads(
        row, catalog, [20, 30, version, 28], full=FULL
    )
    return {
        "version": version,
        "upload_bytes": init_bytes + runtime_bytes,
        "upload_s": round(init_s + runtime_s, 3),
    }


def rates(record, *, summary=False):
    trials = handbook.verify_group(
        record, ("library",), previous={"library": EARLIER.items()}
    )
    catalog = usb_programs.installed(record["receiver"])
    rows, missed = [], []
    for row in trials:
        station = row["load"]["join"]
        if station["stage"] == 3 and not station["passed"]:
            wifi_service_rates.verify_beacon_timeout(
                station,
                2200 if row["load"]["build"]["trial"] == 76 else 1100,
                station["deliveries"],
            )
            missed.append(staging(row, catalog) | {"elapsed_us": station["elapsed_us"]})
        else:
            rows.append(row)
    owner = record["owner"]
    peers = owner["handbooks"]
    flows = owner["libraries"]
    check(
        rows
        and len(rows) == len(flows)
        and owner["ready_mhz"] == 2412
        and record["cleanup"]["carrier_changes_before"]
        == record["cleanup"]["carrier_changes_after"]
        and len({p["receipt_sha256"] for p in peers if "receipt_sha256" in p})
        == sum(f["verified"] for f in flows)
        and owner["messages"]["sent"]
        == owner["messages"]["verified"]
        == len(peers) + sum(f.get("replies_repeated", 0) for f in flows),
        "Missing or repeated library receipts",
    )
    sessions, measured, warm = [], [], []
    offset = 0
    for row, flow in zip(rows, flows, strict=True):
        station = row["load"]["join"]
        version = row["load"]["build"]["trial"]
        if version == 74:
            check(
                station["traffic"]["repeated"] <= station["traffic"]["unconfirmed"]
                and all(len(d["attempts"]) <= 2 for d in station["deliveries"]),
                "Unexpected retry on the first library build",
            )
        if station["passed"] is not False:
            handbook.verify_result(row)
        end = offset + flow["started"]
        deliveries = match(
            station,
            flow,
            peers[offset:end],
            record["catalog"],
            offset == 0 and record["drop_first"],
        )
        offset = end
        # service_open through service_close includes the opening card,
        # every readback, operator pauses and any final unconfirmed request.
        active = station["elapsed_us"]
        check(
            active > 0 and sum(d["commit_us"] for d in deliveries) <= active,
            "Impossible station lifetime",
        )
        session = {
            **staging(row, catalog),
            "passed": station["passed"],
            "requested": flow["started"],
            "published": station["service"]["completed"],
            "confirmed": len(deliveries),
            "active_us": active,
            "active_Mbps": round(len(deliveries) * book.SIZE * 8 / active, 3),
            "opening_repeats": station["traffic"]["repeated"],
            "interactive": station["interactive"],
            "live_edits": sum("live_edit" in d for d in station["deliveries"]),
            **warm_times(deliveries[1:]),
        }
        if not summary:
            session["deliveries"] = deliveries
        if any("after_receipt" in d for d in station["deliveries"]):
            from bench import wifi_edit

            session["edit_comparison"] = wifi_edit.live_summary(
                station["deliveries"][: len(deliveries)]
            )
        session["quiet_intervals_ms"] = idle_intervals(row)
        if "progress_ms" in row:
            session["clock"] = command_clock(row)
        sessions.append(session)
        measured.extend(deliveries)
        warm.extend(deliveries[1:])
    check(offset == len(peers), "Unmatched owner receipts")
    return {
        "station_attempts": len(trials),
        "beacon_timeouts": missed,
        "associations": len(rows),
        "publications": sum(s["published"] for s in sessions),
        "failed_requests": len(peers) - len(measured),
        "requests": len(peers),
        "deliveries": len(measured),
        "bytes": len(measured) * book.SIZE,
        "median_Mbps": round(
            median(8 * book.SIZE / d["commit_us"] for d in measured), 3
        ),
        "peak_Mbps": max(d["payload_Mbps"] for d in measured),
        **warm_times(warm),
        "sessions": sessions,
    }
