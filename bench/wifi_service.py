"""Operate a resident test station over the existing serialized Bluetooth link."""

import asyncio
import json
import os
import select
import struct
import sys
import time

from bench import wifi_input
from bench import wifi_join as join
from bench import wifi_receipts as journal
from bench.operator.progress import Progress
from bench.x86_ble import check
from harness.cockpit import render
from tools import touch_observer

IDLE, CHALLENGE, DOWNLOAD, CLOSED = 1, 3, 4, 7
MAX_BATCH = 64
FIELDS = (
    "phase",
    "error",
    "commands",
    "requested",
    "completed",
    "turns",
    "max_turn_us",
    "max_gap_us",
    "reads",
    "writes",
    "polls",
    "timeouts",
    "rejected",
    "duplicates",
    "active_ms",
    "batch_us",
    "tx",
    "done",
    "consumed",
    "submitted",
    "busy_turns",
    "max_wait_us",
    "final_phase",
    "cleared",
)


async def status(op):
    packet = (await op.request(offset=41)).data
    return dict(zip(FIELDS, struct.unpack("<24I", packet), strict=True))


def emit(data):
    print(json.dumps(data), file=sys.stderr, flush=True)


async def batch(op, before, count, *, observe_input=False):
    """Request one batch exactly once. Polling and timing readback are read-only."""
    check(
        before["phase"] == IDLE and 1 <= count <= MAX_BATCH,
        "Station busy or invalid batch",
    )
    goal = before["completed"] + count
    check(goal <= join.direct.SERVICE_OBJECTS, "Session capacity reached")
    polls = 0

    async def poll(previous):
        nonlocal polls
        end = await status(op)
        polls += 1
        if end["phase"] != CLOSED:
            check(
                end["commands"] == before["commands"] + 1
                and end["requested"] == goal
                and IDLE <= end["phase"] < CLOSED
                and previous["completed"] <= end["completed"] <= goal
                and previous["active_ms"] <= end["active_ms"]
                and (end["phase"] == IDLE or end["completed"] < goal),
                "Unexpected station request",
            )
        return end

    journal.intent("batch", requested=count, completed=before["completed"])
    await op.request(12, 32768, struct.pack("<H", count))
    deadline = time.monotonic() + 2 + 1.2 * count
    samples = []
    end = before
    while True:
        end = await poll(end)
        if observe_input and IDLE < end["phase"] < CLOSED:
            # A read can straddle the last receipt. Keep both ends inside
            # the same running batch, even when the operator is slow.
            start = end
            counters = await wifi_input.counters(op)
            end = await poll(start)
            if IDLE < end["phase"] < CLOSED:
                sample = {
                    "start_ms": start["active_ms"],
                    "end_ms": end["active_ms"],
                    "before": start["completed"],
                    "after": end["completed"],
                    **counters,
                }
                samples.append(sample)
                emit({"input_sample": sample})
        if end["phase"] == CLOSED:
            journal.observed("service", phase=CLOSED, completed=end.get("completed"))
            return end, None
        if end["phase"] == IDLE:
            break
        check(time.monotonic() < deadline, "Station batch timed out")
        await asyncio.sleep(0.05)
    check(end["completed"] == goal and end["tx"] == end["done"], "Incomplete batch")
    journal.receipt("batch", completed=goal, requested=count)
    times = []
    for start in range(0, count, 8):
        packet = (await op.request(offset=42 + start // 8)).data
        check(len(packet) == 12 * min(8, count - start), "Incomplete timings")
        times.extend(list(v) for v in struct.iter_unpack("<3I", packet))
    result = {
        "objects": count,
        "completed": goal,
        "elapsed_us": end["batch_us"],
        "end_ms": end["active_ms"],
        "times_us": times,
        "status_reads": polls,
    }
    emit({"batch": {k: v for k, v in result.items() if k != "times_us"}})
    if observe_input:
        result["input_samples"] = samples
    return end, result


def console_ready(timeout=0):
    return bool(select.select([sys.stdin], [], [], timeout)[0])


def console_line(partial):
    """Wait at most one heartbeat. Leave subsequent commands on the pipe."""
    deadline = time.monotonic() + 1
    if not console_ready(1):
        return None
    if not hasattr(sys.stdin, "buffer"):
        return sys.stdin.readline()
    # A buffered readline can hide a second command from select until
    # the writer closes. A partial line must also yield to station polls.
    while True:
        byte = os.read(sys.stdin.fileno(), 1)
        if byte in (b"", b"\n"):
            line = partial.decode("ascii", errors="replace")
            partial.clear()
            return line
        partial.extend(byte)
        if time.monotonic() >= deadline or not console_ready():
            return None


async def command(op, progress, *, volumes=()):
    """Read one operator command. Keep the Bluetooth link responsive while idle."""
    actions = volumes or (("send 1..64", "input") if progress else ("send 1..64",))
    choices = ", ".join((*actions, "status", "or stop"))
    emit({"ready": choices})
    partial = bytearray()
    while True:
        # Wake immediately on input. A timeout is for the station heartbeat,
        # never a mandatory delay between two independent requests.
        line = await asyncio.to_thread(console_line, partial)
        if line is not None:
            words = line.strip().split()
            if not words or words == ["stop"]:
                return 0
            if volumes and len(words) == 1 and words[0] in volumes:
                return words[0]
            if not volumes and progress and words == ["input"]:
                return "input"
            if (
                not volumes
                and len(words) == 2
                and words[0] == "send"
                and words[1] in {str(i) for i in range(1, 65)}
            ):
                return int(words[1])
            if words != ["status"]:
                emit({"expected": choices})
                continue
        current = await status(op)
        if current["phase"] == CLOSED:
            emit({"stopped": current})
            return 0
        if line is not None:
            emit({"status": current})


async def input_check(op, writer, state, result):
    """Make the interval visible locally. Never switch a view or type a key."""
    capacity = wifi_input.CHECK_BATCHES * MAX_BATCH
    if state["completed"] + capacity > join.direct.SERVICE_OBJECTS:
        emit({"blocked": f"Input check needs room for {capacity} objects"})
        return state
    if (
        await render.keyboard(op) != "dashboard"
        or (await render.status(op))["performance"]
    ):
        emit({"blocked": "Return to the map on the Predator, then enter input again"})
        return state
    first = len(result["batches"])
    cue = await wifi_input.start(writer)
    emit({"input_cue": cue["wifi_card"]})
    window = {"first_batch": first, "start": cue}
    result.setdefault("input_checks", []).append(window)
    state = await status(op)
    earliest = state["active_ms"]
    for _ in range(wifi_input.CHECK_BATCHES):
        if state["phase"] != IDLE:
            return state
        state, receipt = await batch(op, state, MAX_BATCH, observe_input=True)
        if receipt is None:
            return state
        result["batches"].append(receipt)
        # Leave queued commands (including stop) for the ordinary prompt.
        if console_ready():
            break
    batches = result["batches"][first:]
    counts = wifi_input.activity(batches, earliest)
    window.update(batches=len(batches), activity=counts)
    emit({"input_result": counts})
    if await render.keyboard(op) == "dashboard":
        window["end"] = await wifi_input.finish(writer, counts)
        emit({"input_cue": window["end"]["wifi_card"]})
    else:
        emit({"blocked": "Input done. Local typing prevented the closing card"})
    return await status(op)


async def open_station(op, result):
    initial = await render.status(op)
    journal.intent("open_station")
    await op.request(offset=36)
    result["opened"] = await status(op)
    journal.receipt("open_station", phase=result["opened"].get("phase"))
    emit({"station": result["opened"]})
    return initial


async def exercise(op, identity, interactive, progress, result):
    """Keep one station across independently requested batches, including a long idle."""
    initial = await open_station(op, result)
    state = result["opened"]
    result["batches"] = []
    writer = Progress(op, companion=identity)
    while state["phase"] == IDLE:
        n = len(result["batches"])
        if interactive:
            count = await command(op, progress)
            if count == "input":
                state = await input_check(op, writer, state, result)
                continue
        elif n == 2:
            # The old receiver would have rolled back an exclusive trial
            # after 20 seconds. There is no pending data request here.
            await asyncio.sleep(21)
            state = await status(op)
            result["after_idle"] = state
            if state["phase"] != IDLE:
                break
            count = 1
        else:
            count = {0: 1, 1: MAX_BATCH}.get(n, 0)
        if not count:
            break
        state, receipt = await batch(
            op, state, count, observe_input=interactive and progress
        )
        if not receipt:
            break
        result["batches"].append(receipt)
        if n == 0 and progress and await render.keyboard(op) == "dashboard":
            result["live_edit"] = await writer.report(
                "Wi-Fi",
                "running",
                "Wi-Fi replied",
                "Verified round trip",
                "Keep link open",
            )
            emit({"live_card": result["live_edit"]["wifi_card"]})
            state = await status(op)
    result["interactive"] = interactive
    await close_station(op, "resident", initial, result)


async def close_station(op, mode, initial, result):
    journal.intent("close_station")
    await op.request(offset=27)
    result.update(await join.report(op, mode))
    result["service"] = await status(op)
    journal.receipt(
        "close_station",
        phase=result["service"].get("phase"),
        completed=result["service"].get("completed"),
    )
    association = (await op.request(offset=50)).data
    result["association"] = dict(
        zip(
            ("period", "sent", "acknowledged", "interval_ended", "tx_at_end"),
            struct.unpack("<5I", association),
            strict=True,
        )
    )
    workspace = (await op.request(offset=51)).data
    result["workspace"] = dict(
        zip(
            ("verified", "pages", "changed_pages", "changed_bytes"),
            struct.unpack("<4I", workspace),
            strict=True,
        )
    )
    traffic = (await op.request(offset=52)).data
    result["traffic"] = dict(
        zip(
            (
                "beacons",
                "completions",
                "successes",
                "retries",
                "queue_index",
                "status",
                "ssn",
                "unconfirmed",
                "repeated",
            ),
            struct.unpack("<9I", traffic),
            strict=True,
        )
    )
    after = await render.status(op)
    result["dashboard_windows"] = after["windows"] - initial["windows"]


def station_accounted(row, *, failed_tx=0):
    """Check link and queue totals, including an issued but unfinished challenge."""
    s = row["service"]
    opened = row["opened"]
    association = row["association"]
    workspace = row["workspace"]
    count = s["requested"]
    traffic = row["traffic"]
    tx = 4 + count + s["reads"] + s["writes"] + s["polls"] + traffic["repeated"]
    return (
        row["stage"] == 11
        and row["control"] == 0
        and workspace["verified"] == 1
        and workspace["pages"] == 59
        and 0 <= workspace["changed_pages"] <= 59
        and workspace["changed_pages"]
        <= workspace["changed_bytes"]
        <= workspace["changed_pages"] * 4096
        and 0 < association["period"] < 256
        and association["sent"] == association["acknowledged"] == 1
        and opened["phase"] == IDLE
        and opened["commands"] == opened["requested"] == opened["completed"] == 0
        and opened["tx"] == opened["done"] == 4
        and not opened["error"]
        and s["phase"] == CLOSED
        and s["cleared"] == 1
        and 0 < count <= join.direct.SERVICE_OBJECTS
        and traffic["beacons"] > 0
        and traffic["successes"] + traffic["unconfirmed"] + failed_tx
        == traffic["completions"]
        == tx
        and 0 <= traffic["repeated"] <= 2 * count
        and ("deliveries" in row or traffic["repeated"] <= traffic["unconfirmed"])
        and traffic["queue_index"] == ((tx - 1) & 255)
        and traffic["status"] & 255 == row["tx_status"]
        and (traffic["ssn"] & 255) == (tx & 255)
        and s["active_ms"] * 1000 <= row["elapsed_us"] < (s["active_ms"] + 2) * 1000
        and not s["rejected"]
        and s["turns"] >= s["busy_turns"] > 0
        and s["max_turn_us"] > 0
        and s["tx"] == s["done"] == row["tx"] == row["tx_done"] == tx
        and row["rd"] == row["wr"] == (tx & 255)
        and row["tx_length"] == 44
        and row["auth"] == row["assoc"] == 1
        and 0 < row["aid"] <= 2007
        and s["consumed"] == row["consumed"]
        and s["submitted"] == row["posted"]
        and 0 <= row["closed"] < 512
        and row["posted"] == ((row["consumed"] // 8 + 2) * 8) & 511
        and (row["closed"] - row["consumed"]) % 512 <= 16 - row["consumed"] % 8
    )


def station_ok(row):
    """A successful station must have finished every issued request."""
    s = row["service"]
    return (
        not s["error"]
        and row["tx_status"] == 1
        and s["final_phase"] == IDLE
        and s["completed"] == s["requested"]
        and station_accounted(row)
    )


def passed(row):
    """Require independent records for every batch in the run."""
    s = row["service"]
    count, tx = s["completed"], s["tx"]
    batches, opened = row["batches"], row["opened"]
    association = row["association"]
    if not (
        station_ok(row)
        and tx <= 4 + count * 28
        and 0 < len(batches) == s["commands"]
        and s["reads"] >= 4 * count
        and s["writes"] >= 16 * count
        and s["polls"] >= count
    ):
        return False
    complete = 0
    previous = opened["active_ms"]
    for b in batches:
        times = b["times_us"]
        complete += b["objects"]
        if not (
            1 <= b["objects"] == len(times) <= MAX_BATCH
            and b["completed"] == complete
            and all(len(t) == 3 and min(t) > 0 for t in times)
            and sum(map(sum, times))
            <= b["elapsed_us"]
            <= (b["end_ms"] - previous + 1) * 1000
            and b["status_reads"] > 0
        ):
            return False
        previous = b["end_ms"]
    last = row["transfer"]
    if not (
        complete == count
        and previous <= s["active_ms"]
        and s["batch_us"] == batches[-1]["elapsed_us"]
        and s["reads"] >= 4 * (count - 1) + last["reads"]
        and s["writes"] >= 16 * (count - 1) + last["writes"]
        and s["polls"] >= count - 1 + last["polls"]
        and s["timeouts"] >= last["timeouts"]
        and s["duplicates"] >= last["duplicates"]
        and times[-1] == [row["message"]["elapsed_us"], last["down_us"], last["up_us"]]
    ):
        return False
    if row["interactive"]:
        return True
    idle = row.get("after_idle", {})
    return (
        [b["objects"] for b in batches] == [1, MAX_BATCH, 1]
        and association["interval_ended"] == 1
        and 4 <= association["tx_at_end"] < tx
        and idle.get("phase") == IDLE
        and idle["commands"] == 2
        and idle["requested"] == idle["completed"] == 1 + MAX_BATCH
        and idle["tx"] == idle["done"] < tx
        and idle["turns"] < s["turns"]
        and idle["active_ms"] >= batches[1]["end_ms"] + 20000
        and row["dashboard_windows"] > 0
        and tx >= 256
        and s["consumed"] >= 512
    )


async def require_receiver(op):
    from harness import x86_touch

    check(
        await x86_touch.identify(op) in touch_observer.SERVICE_RECEIVERS,
        "Boot the service receiver before starting a resident station",
    )
