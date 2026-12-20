"""Request public guides independently on one association and one RAM slot."""

import asyncio
import time
from itertools import pairwise
from math import isfinite

from bench import wifi_direct as direct
from bench import wifi_handbook as book
from bench import wifi_join as join
from bench import wifi_receipts as journal
from bench import wifi_service as service
from bench.operator.progress import Progress
from harness.cockpit import render

VOLUMES = ("handbook", "reference")
REHEARSAL = ("handbook", "reference", "handbook")


def catalog(revision=None):
    """Pin both volumes to one commit even if HEAD changes while packing."""
    first = book.current() if revision is None else book.archive(revision)
    return first, book.archive(first[1]["revision"], reference=True)


async def card(op, writer, row, title, evidence):
    if writer and await render.keyboard(op) == "dashboard":
        edit = await writer.report("Wi-Fi", "running", title, evidence, "Next guide")
        row["live_edit"] = edit
        service.emit({"live_card": edit["wifi_card"]})


async def deliver(op, writer, state, payload, name, row):
    volume = VOLUMES.index(name)
    service.emit({"request": {"serial": state["completed"] + 1, "name": name}})
    start = time.monotonic_ns()
    after = await book.receive(op, *payload[volume], row, volume=volume, before=state)
    if after is None:
        return None
    row.update(await join.application_report(op, "library"))
    row.update(
        batch_us=after["batch_us"],
        end_ms=after["active_ms"],
        book=row["attempts"][-1]["book"],
    )
    if not row["book"]["seen"]:
        # The slot is committed, but it may not be released to a new action.
        return None
    journal.observed("delivered", serial=row["serial"], volume=volume)
    await card(op, writer, row, f"{name.title()} {row['serial']} ready", row["tip"])
    row["ready_ms"] = round((time.monotonic_ns() - start) / 1e6, 3)
    service.emit(
        {
            "delivered": {
                "serial": row["serial"],
                "name": name,
                "commit_us": row["batch_us"],
                "receipt_ms": row["attempts"][-1]["request_ms"],
                "ready_ms": row["ready_ms"],
            }
        }
    )
    return after


async def exercise(
    op, identity, payload, interactive, progress, result, *, compare_edits=False
):
    initial = await service.open_station(op, result)
    state = result["opened"]
    result["interactive"] = interactive
    deliveries = result["deliveries"] = []
    if compare_edits:
        from bench.wifi_edit import Timed

        op = Timed(op)
    writer = Progress(op, companion=identity) if progress else None
    if state["phase"] == service.IDLE:
        await card(op, writer, result, "Wi-Fi link open", "Handbook or reference")
    while (
        state and state["phase"] == service.IDLE and len(deliveries) < direct.BOOK_LIMIT
    ):
        if interactive:
            name = await service.command(op, progress, volumes=VOLUMES)
            if not name:
                break
        else:
            if len(deliveries) == len(REHEARSAL):
                break
            if len(deliveries) == 2:
                # Cross the former exclusive trial deadline with no request pending.
                await asyncio.sleep(21)
                state = result["after_idle"] = await service.status(op)
                service.emit({"after_idle": state})
                if state["phase"] != service.IDLE:
                    break
            name = REHEARSAL[len(deliveries)]
        # Keep partial observations on a failed or cancelled request.
        row = {}
        deliveries.append(row)
        if compare_edits:
            # The link card has already verified the build for this writer.
            # Reverse the order on successive pairs to balance the titles.
            writer.full_sample = len(deliveries) % 4 in (1, 0)
            op.calls.clear()
        state = await deliver(op, writer, state, payload, name, row)
        if compare_edits and state and "live_edit" in row:
            receipt = max(i for i, call in enumerate(op.calls) if call[:2] == [0, 53])
            row["after_receipt"] = {
                "mode": "full" if writer.full_sample else "compact",
                "calls": op.calls[receipt + 1 :],
            }
    await service.close_station(op, "library", initial, result)
    result["book"] = await book.counters(op)


def publications_ok(row, deliveries, *, pending=0):
    """Reconcile the published guides with lifetime counters at shutdown."""
    s = row["service"]
    if not 0 < len(deliveries) == s["completed"] <= direct.BOOK_LIMIT:
        return False
    archives, receipts = {}, set()
    previous, tx = row["opened"]["active_ms"], 4
    totals = dict.fromkeys(("reads", "writes", "polls", "timeouts", "duplicates"), 0)
    for serial, d in enumerate(deliveries, 1):
        if d["serial"] != serial or d["volume"] not in (0, 1):
            return False
        volume, transfer = d["volume"], d["transfer"]
        attempts = d["attempts"]
        duration = (d["end_ms"] - previous + 1) * 1000
        if not (
            book.publication_ok(d, d["batch_us"], duration, volume=volume)
            and join.message_ok(d["message"])
            and transfer["clear"] == 0
            and d["archive"] == archives.setdefault(volume, d["archive"])
            and d["archive"]["revision"] == deliveries[0]["archive"]["revision"]
            and all(
                a < b and isfinite(b)
                for a, b in pairwise([0, *(a["request_ms"] for a in attempts)])
            )
            and attempts[0]["receipt_sha256"] not in receipts
            and 1
            <= attempts[-1]["tx"] - tx - transfer["reads"] - transfer["polls"]
            <= 3
        ):
            return False
        if d["book"]["seen"]:
            if not (
                "ready_ms" in d
                and isfinite(d["ready_ms"])
                and attempts[-1]["request_ms"] <= d["ready_ms"]
            ):
                return False
        elif serial != s["requested"] or "ready_ms" in d or "live_edit" in d:
            return False
        receipts.add(attempts[0]["receipt_sha256"])
        previous, tx = d["end_ms"], attempts[-1]["tx"]
        for key in totals:
            totals[key] += transfer[key]
    if pending:
        # A stop during the next guide can include reads but no receipt.
        partial = row["transfer"]
        for key in totals:
            totals[key] += partial[key]
        if not 1 <= s["tx"] - tx - partial["reads"] <= 3:
            return False
    elif s["tx"] != tx:
        return False
    return (
        all(s[k] == v for k, v in totals.items())
        and s["commands"] == s["polls"] + pending
        and s["active_ms"] >= previous
    )


def last_slot_ok(row):
    last = row["deliveries"][-1]
    return (
        row["service"]["batch_us"] == last["batch_us"]
        and row["book"] == last["book"]
        and row["message"] == last["message"]
        and row["transfer"] == last["transfer"] | {"clear": 1}
    )


def passed(row):
    """Require a normal stop and an acknowledged final slot for a passing run."""
    if not (
        service.station_ok(row)
        and row["book"]["seen"] == 1
        and publications_ok(row, row["deliveries"])
        and last_slot_ok(row)
    ):
        return False
    if row["interactive"]:
        return True
    s = row["service"]
    deliveries = row["deliveries"]
    last = deliveries[-1]
    idle = row.get("after_idle", {})
    return (
        tuple(VOLUMES[d["volume"]] for d in deliveries) == REHEARSAL
        and idle.get("phase") == service.IDLE
        and not idle["error"]
        and idle["completed"] == idle["requested"] == 2
        and idle["commands"] == sum(len(d["attempts"]) for d in deliveries[:2])
        and idle["tx"] == idle["done"] == deliveries[1]["attempts"][-1]["tx"]
        and deliveries[1]["end_ms"] + 20000 <= idle["active_ms"] < last["end_ms"]
        and idle["turns"] < s["turns"]
        and row["association"]["interval_ended"] == 1
        and row["dashboard_windows"] > 0
    )
