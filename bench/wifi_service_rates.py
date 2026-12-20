"""Account for the two endpoints and separate batch time from station life."""

from statistics import median

from bench import wifi_join as join
from bench import wifi_probe, wifi_reports, wifi_startup
from bench import wifi_service as service
from bench.x86_ble import check
from tools import touch_observer

SIZE = 16384
# The first fully measured station allowed only 300 ms for a beacon.
# Keep this historical identity here, outside of the live release path.
SHORT_WAIT = "be34103a5d67e731113b076eef6e7ca2c462fc9a19f12bb334084e2488ea88fb"


def verify_session(record):
    """Check both ends of the boot, including the final firmware and dashboard."""
    receiver = record["receiver"]
    digest = touch_observer.dashboard_digest(receiver, 13)
    current = record["reconnected"]
    check(
        receiver in touch_observer.SERVICE_RECEIVERS
        and current["source"] == receiver
        and record["generation"] == current["generation"] == 13
        and record["dashboard_sha256"] == current["digest"] == digest
        and current["enabled"]
        and not current["trial"]
        and not current["staged"],
        "Dashboard did not return",
    )
    for cache in (record["initial_cache"], record["final_cache"]):
        check(
            cache["build"]["receiver"] == receiver
            and cache["build"]["dashboard_sha256"] == digest
            and cache["whole_verified"]
            and cache["sha256"] == wifi_probe.PREDATOR[1]
            and cache["parts"] == cache["matches"] == cache["initial_matches"] == 47
            and not cache["sent"]
            and cache["restored"],
            "Firmware cache did not survive",
        )


def clean_cycle(row):
    # This scorer pairs one association with one peer record.
    if "previous_association" in row:
        return False
    load = row["load"]
    init = row["calibration"]["init"]
    return (
        init["passed"]
        and init["stop"]["stopped"] == 1
        and not init["stop"]["faults"]
        and load["paging"]["passed"]
        and wifi_reports.page_ack(load["paging"])
        and load["phy"]["passed"]
        and wifi_reports.phy_ack(load["phy"])
        and load["profile"]["passed"]
        and wifi_reports.profile_ack(load["profile"])
        and all(
            c["platform"] == "physical"
            and c["alive"]
            and c["stop_confirmed"]
            and c["translation_off"]
            and c["off"] == "yes"
            and c["restored"]
            and not c.get("unfinished")
            for c in (row["calibration"], row)
        )
    )


def match(r, flow, receipts):
    """A matching number of requests alone cannot establish delivery."""
    s = r["service"]
    count = s["completed"]
    # An owner can send up to four blocks per read. Each accepted return
    # block and each receipt also require a separate station request.
    # Challenge retries never count toward this data request budget.
    check(
        flow.get("resident") is True
        and flow["started"] == flow["verified"] == len(receipts) == count
        and all(
            item["verified"]
            and item["blocks_received"] == 16
            and item["blocks_sent"] >= 16
            and item["receipts"] > 0
            and 16 + (item["blocks_sent"] + 3) // 4 + item["receipts"]
            <= item["requests"]
            <= 27
            for item in receipts
        )
        and sum(t["blocks_sent"] for t in receipts) <= 4 * s["reads"]
        and sum(t["receipts"] for t in receipts) <= s["polls"]
        and sum(t["requests"] for t in receipts)
        <= s["reads"] + s["writes"] + s["polls"],
        "Incomplete peer delivery",
    )


def summarize(runs):
    triples = []
    active = lifetime = 0
    batches = []
    for r in runs:
        lifetime += r["elapsed_us"]
        for b in r["batches"]:
            active += b["elapsed_us"]
            triples.extend(b["times_us"])
            if b["objects"] == service.MAX_BATCH:
                batches.append(b["elapsed_us"])
    count = len(triples)
    check(0 < active <= lifetime and count, "Invalid station timings")
    messages, down, up = zip(*triples, strict=True)
    payload = SIZE * count
    # The directions are sequential. Use the time for both payloads,
    # including per-object challenges, for the batch goodput.
    mib_rates = [16 * SIZE * service.MAX_BATCH / dt for dt in batches]
    return {
        "associations": len(runs),
        "objects": count,
        "bytes_each_way": payload,
        "station_us": lifetime,
        "batch_us": active,
        "active_Mbps": round(16 * payload / active, 3),
        "with_idle_Mbps": round(16 * payload / lifetime, 3),
        "download_Mbps": round(8 * payload / sum(down), 3),
        "return_Mbps": round(8 * payload / sum(up), 3),
        "unconfirmed_tx": sum(r["traffic"]["unconfirmed"] for r in runs),
        "challenge_repeats": sum(r["traffic"]["repeated"] for r in runs),
        "extra_reads": sum(r["service"]["reads"] for r in runs) - 4 * count,
        "extra_writes": sum(r["service"]["writes"] for r in runs) - 16 * count,
        "extra_polls": sum(r["service"]["polls"] for r in runs) - count,
        "MiB_batches_us": batches,
        "MiB_batch_median_Mbps": round(median(mib_rates), 3) if mib_rates else None,
        "download_peak_Mbps": round(8 * SIZE / min(down), 3),
        "return_peak_Mbps": round(8 * SIZE / min(up), 3),
        "message_min_us": min(messages),
        "message_median_us": median(messages),
        "message_p95_us": sorted(messages)[(95 * count - 1) // 100],
        "message_max_us": max(messages),
    }


def verify_beacon_timeout(r, wait, requests):
    """A station that never heard its peer cannot have sent a request."""
    check(
        r["stage"] == 3
        and r["error"] == r["service"]["error"] == 5
        and r["same_group"]
        and r["elapsed_us"] >= wait * 1000
        and not (r["matched"] or r["authorized"] or r["faults"])
        and r["tx"]
        == r["tx_done"]
        == r["service"]["tx"]
        == r["service"]["done"]
        == r["service"]["commands"]
        == r["service"]["completed"]
        == 0
        and r["service"]["cleared"] == 1
        and not requests,
        "Incomplete station",
    )


def rates(record):
    verify_session(record)
    owner = record["owner"]
    rows = []
    groups = {300: [], 1100: []}
    missed = dict.fromkeys(groups, 0)
    for row in record["runs"]:
        mode = row["mode"]
        build = row["load"]["build"]
        r = row["load"]["join"]
        trial, template = join.recorded_program(mode)
        wait = 1100
        if mode == "resident" and build["template_header_sha256"] == SHORT_WAIT:
            wait, template = 300, SHORT_WAIT
        check(
            mode in ("resident", "authorize", "associate-control")
            and (build["trial"], build["template_header_sha256"]) == (trial, template)
            and build["receiver"] == record["receiver"]
            and build["dashboard_sha256"] == record["dashboard_sha256"]
            and clean_cycle(row),
            "Unverified cycle",
        )
        if mode == "resident" and not r["passed"]:
            # Keep a pre-association timeout in the denominator. It cannot
            # have a transfer record or contribute any timing samples.
            verify_beacon_timeout(r, wait, r["batches"])
            missed[wait] += 1
            continue
        check(r["passed"] and join.passed(r, mode), "Unverified station")
        if mode == "resident":
            rows.append(row)
            groups[wait].append(r)
    # The same ThinkPad served diagnostic builds before the measured ones.
    # A challenge creates a transfer record even if no receipt follows.
    earlier = record.get("prototypes", [])
    check(
        all(
            c["mode"] == "resident"
            and clean_cycle(c)
            and c["load"]["build"]["template_header_sha256"]
            not in (SHORT_WAIT, join.RESIDENT_TEMPLATE)
            and not c["load"]["join"]["passed"]
            for c in earlier
        ),
        "Unaccounted earlier station",
    )
    offset = len(owner["flows"]) - len(rows)
    check(rows and 0 <= offset <= len(earlier), "Missing station or flow")
    prior = owner["flows"][:offset]
    started = sum(flow["started"] for flow in prior)
    check(
        all(f["resident"] and 0 <= f["verified"] <= f["started"] for f in prior)
        and sum(f["verified"] for f in prior)
        == sum(t["verified"] for t in owner["transfers"][:started])
        and sum(c["load"]["join"]["service"]["completed"] for c in earlier)
        <= sum(f["verified"] for f in prior),
        "Mismatched earlier receipts",
    )
    verified = []
    start = started
    for row, flow in zip(rows, owner["flows"][offset:], strict=True):
        r = row["load"]["join"]
        end = start + r["service"]["completed"]
        match(r, flow, owner["transfers"][start:end])
        verified.append(r)
        start = end
    check(
        start
        == len(owner["transfers"])
        == owner["messages"]["verified"]
        == owner["messages"]["sent"],
        "Unmatched peer results",
    )
    result = {
        "starts": len(rows) + sum(missed.values()),
        "beacon_timeouts": sum(missed.values()),
        "by_beacon_wait_ms": {
            str(wait): {
                "starts": len(series) + missed[wait],
                "beacon_timeouts": missed[wait],
                **(summarize(series) if series else {"associations": 0}),
            }
            for wait, series in groups.items()
            if series or missed[wait]
        },
        **summarize(verified),
    }
    if any("progress_ms" in row for row in rows):
        result["startup"] = wifi_startup.summarize(record, rows)
    return result
