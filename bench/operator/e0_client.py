"""The independent TCP echo client for E0/E1. Test equipment, not operator code.

It runs in its own process and is the only sender of client traffic on the
emulated cable. It keeps private receipts, one record per scheduled request,
and gives the supervisor only a summary of each closed window.

Schedule. Request `i` is released at `t0 + i / rate` on the monotonic clock,
and its latency is counted from that scheduled release, so time spent queued
behind a slow reply is charged to the service. At most one request is in
flight. A request that could not be released within the correctness deadline
of its slot is recorded as `missed` and is never sent: the slot is charged in
full and the client returns to its schedule, so a blocked service cannot
silently lower the offered load. A request with no complete reply after the
timeout is recorded as `timeout`; a reply that arrives later is retained as a
`late` record and does not change the slot's outcome.

Correctness. Every request carries a nonce no other request has. The reply
must be exactly `<nonce>\\r\\npositron> `. Anything else is `incorrect`.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import secrets
import select
import signal
import socket
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator.e0_records import Budgets, window_bounds, window_stats  # noqa: E402
from bench.rawnet import RawTcpPeer  # noqa: E402

PROMPT = b"positron> "


class _Stop(Exception):
    pass


def run(args: argparse.Namespace) -> int:
    budgets = Budgets(rate_hz=args.rate, window_s=args.window_s,
                      deadline_ms=args.deadline_ms)
    planned = args.windows * budgets.slots_per_window
    period_ns = 1_000_000_000 // args.rate
    deadline_ns = int(args.deadline_ms * 1e6)
    timeout_ns = int(args.timeout_ms * 1e6)

    receipts = open(args.receipts, "x", encoding="utf-8")
    if args.summary_file:
        # A file any supervisor can read from the start, including one that
        # attaches after the first is gone. The same lines as on the pipe.
        summary = open(args.summary_file, "a", encoding="utf-8")
    else:
        summary = (os.fdopen(args.summary_fd, "w", encoding="utf-8")
                   if args.summary_fd >= 0 else None)

    def record(value: dict[str, Any]) -> None:
        receipts.write(json.dumps(value, sort_keys=True) + "\n")
        receipts.flush()

    def tell(value: dict[str, Any]) -> None:
        nonlocal summary
        if summary is None:
            return
        try:
            summary.write(json.dumps(value, sort_keys=True) + "\n")
            summary.flush()
        except (BrokenPipeError, OSError, ValueError):
            # The supervisor is gone. The client is test equipment and keeps
            # its schedule and its receipts regardless.
            record({"kind": "note", "text": "summary channel closed",
                    "mono_ns": time.monotonic_ns()})
            try:
                summary.close()
            except OSError:
                pass
            summary = None

    def stop(_signum: int, _frame: Any) -> None:
        raise _Stop

    signal.signal(signal.SIGTERM, stop)

    slots: dict[int, dict[str, Any]] = {}
    header: dict[str, Any] = {}
    summarised = 0
    reason = "complete"
    finalised = 0
    try:
        sock = socket.socket(fileno=args.cable_fd)
        sock.settimeout(3.0)
        peer = RawTcpPeer(sock, destination_port=args.port)
        peer.connect()
        peer.recv_until(PROMPT)

        t0 = time.monotonic_ns() + int(args.lead_s * 1e9)
        header = {
            "kind": "header", "schema": 1, "clock": "CLOCK_MONOTONIC",
            "t0_ns": t0, "rate_hz": args.rate, "window_s": args.window_s,
            "deadline_ms": args.deadline_ms, "timeout_ms": args.timeout_ms,
            "slots_planned": planned, "pid": os.getpid(),
        }
        record(header)
        tell({"kind": "ready", "t0_ns": t0, "slots_planned": planned,
              "windows": args.windows, "pid": os.getpid()})

        def finalise(slot: dict[str, Any]) -> None:
            nonlocal summarised, finalised
            slots[slot["slot"]] = slot
            record(slot)
            finalised += 1
            per = budgets.slots_per_window
            while finalised >= (summarised + 1) * per:
                stats = window_stats(slots, header, summarised, budgets)
                tell({"kind": "window", "window": summarised, "values": stats})
                # Only the current window's records are needed again.
                for index in range(summarised * per, (summarised + 1) * per):
                    del slots[index]
                summarised += 1

        #: Requests whose reply bytes have not arrived, oldest first. The
        #: head is either the request in flight or one that already timed out.
        awaiting: collections.deque[dict[str, Any]] = collections.deque()
        inflight: dict[str, Any] | None = None
        buffer = bytearray()
        next_slot = 0
        _, schedule_end = window_bounds(header, args.windows - 1, budgets)
        drain_until = None

        while True:
            now = time.monotonic_ns()
            if inflight is not None and now - inflight["sent_ns"] >= timeout_ns:
                inflight["outcome"] = "timeout"
                finalise(inflight)
                inflight = None
            if inflight is None and next_slot < planned:
                scheduled = t0 + next_slot * period_ns
                if now >= scheduled:
                    slot = {"kind": "slot", "slot": next_slot,
                            "nonce": f"{next_slot:07d}-{secrets.token_hex(4)}",
                            "scheduled_ns": scheduled, "sent_ns": None,
                            "reply_ns": None, "outcome": "missed"}
                    next_slot += 1
                    if now - scheduled > deadline_ns:
                        finalise(slot)
                        continue
                    peer.send(b"echo " + slot["nonce"].encode() + b"\r\n")
                    slot["sent_ns"] = time.monotonic_ns()
                    inflight = slot
                    awaiting.append(slot)
                    continue
            if inflight is None and next_slot >= planned:
                # The supervisor stops sampling on "end". A quick last reply
                # can arrive a slot early. Keep the full monitoring window and
                # still allow late replies to drain past it after a timeout.
                if drain_until is None:
                    drain_until = max(schedule_end, now + (300_000_000 if awaiting else 0))
                if now >= drain_until:
                    break
            if inflight is not None:
                wake = inflight["sent_ns"] + timeout_ns
            elif next_slot < planned:
                wake = t0 + next_slot * period_ns
            else:
                wake = drain_until
            wait = max(0.0, (wake - time.monotonic_ns()) / 1e9)
            readable, _w, _x = select.select([sock], [], [], wait)
            if not readable:
                continue
            try:
                buffer += peer.receive()
            except socket.timeout:
                continue
            arrived = time.monotonic_ns()
            while True:
                end = buffer.find(PROMPT)
                if end < 0:
                    break
                chunk = bytes(buffer[:end + len(PROMPT)])
                del buffer[:end + len(PROMPT)]
                if not awaiting:
                    record({"kind": "stray", "hex": chunk.hex(), "mono_ns": arrived})
                    continue
                head = awaiting.popleft()
                correct = chunk == head["nonce"].encode() + b"\r\n" + PROMPT
                if head is inflight:
                    head["reply_ns"] = arrived
                    head["outcome"] = "correct" if correct else "incorrect"
                    if not correct:
                        head["got"] = chunk.hex()
                    finalise(head)
                    inflight = None
                else:
                    record({"kind": "late", "slot": head["slot"],
                            "reply_ns": arrived, "correct": correct})
    except _Stop:
        reason = "terminated"
    except Exception as exc:  # noqa: BLE001 - recorded; the scorer reads it as missing evidence
        reason = f"error: {type(exc).__name__}: {exc}"
    record({"kind": "end", "slots": finalised, "reason": reason,
            "mono_ns": time.monotonic_ns()})
    tell({"kind": "end", "slots": finalised, "reason": reason})
    receipts.close()
    return 0 if reason == "complete" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cable-fd", type=int, required=True)
    parser.add_argument("--summary-fd", type=int, default=-1)
    parser.add_argument("--summary-file", default=None)
    parser.add_argument("--receipts", required=True)
    parser.add_argument("--windows", type=int, required=True)
    parser.add_argument("--port", type=int, default=2323)
    parser.add_argument("--rate", type=int, default=100)
    parser.add_argument("--window-s", type=int, default=5)
    parser.add_argument("--deadline-ms", type=float, default=50.0)
    parser.add_argument("--timeout-ms", type=float, default=1000.0)
    parser.add_argument("--lead-s", type=float, default=1.0)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
