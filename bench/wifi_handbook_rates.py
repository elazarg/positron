"""Match each committed handbook to its independent ThinkPad receipt."""

from itertools import pairwise
from math import isfinite
from statistics import median

from bench import wifi_handbook as book
from bench import wifi_join as join
from bench import wifi_service_rates as service
from bench import wifi_startup
from bench.x86_ble import check


def startup(row):
    """The first receipt observation includes the Bluetooth readback."""
    r = row["load"]["join"]
    events = row["progress_ms"]
    sequence = ["event", "station", *(["handbook"] * len(r["attempts"]))]
    if "live_edit" in r:
        sequence.append("live_card")
    times = [0, *(e["ms"] for e in events), row["elapsed_ms"]]
    check(
        [e["event"] for e in events] == [*sequence, "event"]
        and all(isfinite(b) and a <= b for a, b in pairwise(times))
        and (times[3] - times[2]) * 1000 >= r["service"]["batch_us"]
        and row["elapsed_ms"] * 1000 >= r["elapsed_us"],
        "Inconsistent handbook clock",
    )
    return {"station_ms": times[2], "receipt_ms": times[3], "elapsed_ms": times[-1]}


def blocks_ok(r, peer):
    station = r["transfer"]
    return (
        peer["distinct_blocks"] == 1024
        and 256 <= peer["reads"] <= station["reads"]
        and station["reads"] - 256 <= station["timeouts"]
        and 1024 <= peer["blocks_sent"] <= 4 * peer["reads"]
    )


def delivery(r, peer, archive, drop, *, duration=None):
    """Count the payload once, even if the receipt needed a second send."""
    # Version 74 reports per-delivery counts separately from link totals.
    station = r["transfer"]
    first = r["attempts"][0]
    check(
        r["archive"] == archive
        and peer["sha256"] == archive["sha256"]
        and peer["accepted"] == 1
        and peer["dropped"] == int(drop)
        and (not drop or first["recovery"])
        and blocks_ok(r, peer)
        and peer["receipt_sha256"] == first["receipt_sha256"],
        "Handbook and owner disagree",
    )
    if duration is None:
        duration = r["service"]["batch_us"]
    return {
        "commit_us": duration,
        "payload_Mbps": round(8 * book.SIZE / duration, 3),
        "hash_us": r["book"]["hash_us"],
        "extra_reads": station["reads"] - 256,
        "receipt_wait_us": r["book"]["receipt_us"],
        "bluetooth_recovery_ms": first["bluetooth_ms"] if first["recovery"] else None,
        "receipt_sends": r["book"]["sends"],
        "commits": r["book"]["commits"],
    }


def verify_group(record, modes, *, previous=None):
    """Check controls, builds and stops. Return trials for outcome checks."""
    service.verify_session(record)
    runs = record["runs"]
    initial, final = record["initial"], record["reconnected"]
    check(
        all(
            initial[k] == final[k]
            for k in ("source", "generation", "enabled", "digest")
        )
        and not (initial["trial"] or initial["staged"])
        and record["enrollment"]["restored"]
        and record["erasure"]["restored"],
        "Incomplete dashboard restoration",
    )
    check(
        [row["mode"] for row in runs[:2]] == ["associate-control", "authorize"],
        "Missing group controls",
    )
    trials = []
    for row in runs:
        mode = row["mode"]
        build = row["load"]["build"]
        identity = build["trial"], build["template_header_sha256"]
        check(
            mode in ("associate-control", "authorize", *modes)
            and (
                identity == join.recorded_program(mode)
                or identity in (previous or {}).get(mode, ())
            )
            and build["receiver"] == record["receiver"]
            and build["dashboard_sha256"] == record["dashboard_sha256"]
            and service.clean_cycle(row),
            "Unverified cycle",
        )
        if mode in modes:
            trials.append(row)
        else:
            verify_result(row)
    return trials


def verify_result(row):
    r = row["load"]["join"]
    check(r["passed"] and join.passed(r, row["mode"]), "Unverified result")


def rates(record):
    trials = verify_group(record, ("handbook", "resident"))
    owner = record["owner"]
    books, input_rows, clocks = [], [], []
    for row in trials:
        verify_result(row)
        mode = row["mode"]
        r = row["load"]["join"]
        if mode == "handbook":
            if "live_edit" in r:
                edit = r["live_edit"]
                check(
                    edit["effect"] == "applied"
                    and edit["wifi_card"]["evidence"] == r["tip"].upper(),
                    "Wrong handbook shortcut",
                )
            books.append(r)
            if "progress_ms" in row:
                clocks.append(startup(row))
        elif mode == "resident":
            input_rows.append(row)
    peers = owner["handbooks"]
    check(
        books
        and len(peers) == len(books)
        and len({p["receipt_sha256"] for p in peers}) == len(peers),
        "Missing or repeated receipt",
    )
    measured = [
        delivery(r, peer, record["archive"], i == 0 and record["drop_first"])
        for i, (r, peer) in enumerate(zip(books, peers, strict=True))
    ]
    result = {
        "deliveries": measured,
        "bytes": len(books) * book.SIZE,
        "median_Mbps": median(m["payload_Mbps"] for m in measured),
        "startup": clocks,
    }
    transfers = owner.get("transfers", [])
    offset = 0
    inputs = [row["load"]["join"] for row in input_rows]
    for r, flow in zip(inputs, owner.get("flows", []), strict=True):
        end = offset + r["service"]["completed"]
        service.match(r, flow, transfers[offset:end])
        offset = end
    check(
        offset == len(transfers)
        and offset + len(books)
        == owner["messages"]["sent"]
        == owner["messages"]["verified"],
        "Unmatched peer results",
    )
    if inputs:
        result["resident"] = service.summarize(inputs)
        result["resident"]["input"] = wifi_startup.summarize(record, input_rows)[
            "interactive"
        ]
    return result
