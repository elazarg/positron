"""Publish Ganglion progress from JSON lines to a monitor and optionally the Predator."""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from bench.operator import dashboard
from harness import x86_ble as ble
from harness.cockpit import render
from tools.touch_observer import DASHBOARD_RECEIVERS

STATES = ("running", "passed", "blocked", "failed", "unknown", "paused")
FIELDS = {"v", "seq", "source", "state", "now", "evidence", "next"}


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate progress field")
    return fields


def encode(event, at):
    """Compile one complete public observation into one retained text edit."""
    if not isinstance(event, dict) or event.keys() != FIELDS:
        raise ValueError("Expected v, seq, source, state, now, evidence and next")
    if type(event["v"]) is not int or event["v"] != 1:
        raise ValueError("Unknown progress version")
    if type(event["seq"]) is not int or not 1 <= event["seq"] <= 0xFFFFFFFF:
        raise ValueError("Invalid progress sequence")
    if event["state"] not in STATES:
        raise ValueError("Unknown progress state")
    for key in ("source", "now", "evidence", "next"):
        value = event[key]
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or not value.isascii()
            or not value.isprintable()
        ):
            raise ValueError(f"Expected one printable ASCII line for {key}")
    if event["source"].upper() == "WI-FI" and len(event["now"]) > 20:
        raise ValueError("Wi-Fi card allows 20 characters for now")
    body = render.update(
        now=event["now"], detail=event["evidence"], next_step=event["next"]
    )
    log = render.log(f"{event['source']} {event['state']} / {event['now']}", at)
    packet = body + b"\n" + log
    if len(packet) > 128:
        raise ValueError(f"Progress needs {len(packet)} bytes, maximum 128")
    return packet


async def deliver(
    op, data, *, wifi=None, companion=None, full_sample=False, receiver_check=None
):
    """Use the current writer. A receipt alone cannot establish screen visibility."""
    retries = op.retries
    context = {"receivers": DASHBOARD_RECEIVERS}
    if companion is not None:
        context["companion"] = companion
        context["compact"] = not full_sample
        if not full_sample:
            context["receiver_check"] = receiver_check
    before = await dashboard.sample(op, None, **context)

    async def observe():
        return await dashboard.sample(op, before["generation"], **context)

    if before["generation"] != 13:
        wifi = None
    return await edit(op, data, before, observe, retries, wifi)


async def edit(op, data, before, observe, retries, wifi):
    """Apply one edit between two checked observations from the same writer."""
    generation = before["generation"]
    card = wifi is not None
    seq = before["next"]
    if max(seq, before["edits"]) >= 0xFFFFFFFF:
        raise ValueError("Counter exhausted")
    intent = {
        "baseline": before,
        "revision": seq + 1,
        "expected_hash": dashboard.digest(
            ble.encode(op.key, seq, 12, 17 if card else 9, data)[-16:]
        ),
    }
    ack = await render.text(op, data, wifi=card)
    if card and await render.wifi_report(op) != wifi:
        raise ValueError("Wi-Fi card readback disagrees with the observation")
    after = await observe()
    if dashboard.classify(intent, after) != "applied":
        raise ValueError("Dashboard edit unverified. Stop and inspect before resuming.")
    return {
        "effect": "applied",
        "generation": generation,
        **({"wifi_card": wifi} if card else {}),
        "frames": after["frames"],
        "edits": after["edits"],
        "retries": op.retries - retries,
        "ack_ms": ack["ack_ms"],
    }


class Progress:
    """One ordered stream per writer. Stop on an uncertain delivery."""

    def __init__(self, op=None, *, session=None, companion=None):
        if op is not None and session is not None:
            raise ValueError("Use one dashboard writer")
        if companion is not None and op is None:
            raise ValueError("A companion shares the active operator connection")
        self.companion = companion
        self.receiver_check = dashboard.ReceiverCheck() if companion else None
        self.full_sample = False
        self.session = session
        self.op = op
        self.expected = 1

    async def post(self, event):
        at = time.time()
        data = encode(event, at)
        if event["seq"] != self.expected:
            raise ValueError("Out of order or interrupted progress stream")
        # Fence concurrent producers and ambiguous delivery before the first await.
        self.expected = None
        record = {
            "event": dict(event),
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)),
            "bytes": len(data),
            "effect": "monitor_only",
        }
        wifi = None
        if event["source"].upper() == "WI-FI":
            wifi = {name: event[name].upper() for name in ("now", "state", "evidence")}
            wifi["utc"] = record["utc"][11:19]
        if self.op is not None:
            record.update(
                await deliver(
                    self.op,
                    data,
                    wifi=wifi,
                    companion=self.companion,
                    full_sample=self.full_sample,
                    receiver_check=self.receiver_check,
                )
            )
        elif self.session is not None:
            # No lab lock or Bluetooth connection while awaiting another activity.
            with ble.key_session(self.session) as key:
                link = ble.Bluetooth(None)
                try:
                    await link.reconnect()
                    record.update(
                        await deliver(ble.Operator(link, key), data, wifi=wifi)
                    )
                finally:
                    await link.close()
        self.expected = record["event"]["seq"] + 1
        return record

    async def report(self, source, state, now, evidence, next_step):
        return await self.post(
            {
                "v": 1,
                "seq": self.expected,
                "source": source,
                "state": state,
                "now": now,
                "evidence": evidence,
                "next": next_step,
            }
        )


async def stream(session):
    progress = Progress(session=session)
    while line := await asyncio.to_thread(sys.stdin.buffer.readline, 1025):
        if len(line) > 1024:
            raise ValueError("Progress line exceeds 1024 bytes")
        event = json.loads(line.decode("utf-8"), object_pairs_hook=unique)
        record = await progress.post(event)
        print(json.dumps(record), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--session", type=Path, help="also update the generation 12 or 13 dashboard"
    )
    try:
        asyncio.run(stream(parser.parse_args().session))
    except (ValueError, OSError, EOFError) as error:
        raise SystemExit(f"Progress stopped: {error}") from None
