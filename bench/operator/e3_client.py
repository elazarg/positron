"""The independent record client for E3. Test equipment, in its own process.

It is the E2 record client (`bench.record_client.Engine`, its log and its
cable transport, imported and not copied) driven on the E0 client's schedule
instead of by a script. Put `i` is released at `t0 + i / rate` on the
monotonic clock and its latency is counted from that scheduled release. At
most one request is in flight. A put that could not be released within the
deadline of its slot, or that came due with no connection to the machine, is
recorded as `missed` and never sent, so a blocked or absent service cannot
lower the offered load.

Two private files are kept, and neither is shown to a worker:

* `--log`: the E2 client log (intent, the exact bytes, reply, receipt, read
  back), one fsync per record, which `bench.records_verdict` reads;
* `--slots`: one record per scheduled slot in the E0 receipts format, which
  `bench.operator.e0_records.parse_receipts` reads. `correct` means a receipt
  came back; `incorrect` means the service answered with anything else;
  `timeout` means no answer within `--timeout-ms`.

The supervisor is given one summary per closed window on `--summary-fd` and
nothing else.

The runner controls it with one JSON command per line on stdin: `attach`
(accept the cable of a newly started machine, open the TCP connection and
send again every put still in doubt), `detach`, `cut` (drop every frame in
both directions for some seconds: the loss of the client's network path),
`resolve`, `verify` and `quit`. `cut` takes effect at once, also while a put
is in flight.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import random
import select
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator.e0_records import Budgets, window_stats  # noqa: E402
from bench.record_client import CableTransport, ClientLog, Closed, Engine  # noqa: E402

ACKS = ("ok", "duplicate")


class CutCable(CableTransport):
    """The E2 cable transport with a path that can be cut for a while.

    While cut, a frame the client would send is not sent and a frame that
    arrives is read and thrown away. Both are counted. The TCP state is left
    as it is, so what follows the cut is what a real loss would be followed
    by: retransmission by whichever side was waiting.
    """

    def __init__(self, cable: socket.socket, port: int):
        self.cut_until = 0.0
        self.dropped_out = 0
        self.dropped_in = 0
        super().__init__(cable, port)

    def _frame(self, sequence: int, flags: int, payload: bytes = b"") -> None:
        if time.monotonic() < self.cut_until:
            self.dropped_out += 1
            return
        super()._frame(sequence, flags, payload)

    def _take(self, timeout: float) -> bool:
        from bench.rawnet import recv_tcp

        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            now = time.monotonic()
            # Short waits, so that a cut ordered while this is waiting applies
            # to the next frame that arrives.
            wait = max(0.0, min(deadline - now, 0.02))
            readable, _w, _x = select.select([self.cable], [], [], wait)
            if readable:
                if time.monotonic() >= self.cut_until:
                    return super()._take(0.0)
                try:
                    recv_tcp(self.cable)
                except (OSError, EOFError, ValueError) as exc:
                    raise Closed(f"{type(exc).__name__}: {exc}") from exc
                self.dropped_in += 1
            if time.monotonic() >= deadline:
                return False


def slot_outcome(answer: dict[str, Any]) -> str:
    """The E0 outcome class of one put, from the engine's answer."""
    outcome = answer.get("outcome")
    if outcome in ACKS:
        return "correct"
    if outcome == "no-reply":
        return "timeout"
    return "incorrect"


def slot_sizes(seed: int, count: int) -> list[int]:
    """The payload size of every slot, from the seed alone."""
    chance = random.Random(f"e3-sizes:{seed}")
    return [chance.randrange(64, 961) for _ in range(count)]


class Client:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.budgets = Budgets(rate_hz=args.rate, window_s=args.window_s,
                               deadline_ms=args.deadline_ms)
        self.planned = args.windows * self.budgets.slots_per_window
        self.sizes = slot_sizes(args.seed, self.planned)
        self.log = ClientLog(args.log)
        self.engine = Engine(self.log, args.seed)
        self.slots_file = open(args.slots, "x", encoding="utf-8")
        self.summary = (os.fdopen(args.summary_fd, "w", encoding="utf-8")
                        if args.summary_fd >= 0 else None)
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.commands: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.out_lock = threading.Lock()
        self.header: dict[str, Any] | None = None
        self.slots: dict[int, dict[str, Any]] = {}
        self.next_slot = 0
        self.finalised = 0
        self.summarised = 0
        self.ended = False
        #: A cut ordered while no transport exists applies to the next one.
        self.cut_until = 0.0
        self.notes: list[dict[str, Any]] = []

    # -- output ----------------------------------------------------------------

    def answer(self, value: dict[str, Any]) -> None:
        with self.out_lock:
            sys.stdout.write(json.dumps(value, sort_keys=True) + "\n")
            sys.stdout.flush()

    def record(self, value: dict[str, Any]) -> None:
        while self.notes:
            self.slots_file.write(json.dumps(self.notes.pop(0), sort_keys=True) + "\n")
        self.slots_file.write(json.dumps(value, sort_keys=True) + "\n")
        self.slots_file.flush()

    def tell(self, value: dict[str, Any]) -> None:
        if self.summary is None:
            return
        try:
            self.summary.write(json.dumps(value, sort_keys=True) + "\n")
            self.summary.flush()
        except (BrokenPipeError, OSError, ValueError):
            self.record({"kind": "note", "text": "summary channel closed",
                         "mono_ns": time.monotonic_ns()})
            self.summary = None

    # -- commands --------------------------------------------------------------

    def read_commands(self) -> None:
        """Runs in a thread: `cut` is applied here, the rest are queued."""
        for line in sys.stdin:
            if not line.strip():
                continue
            command = json.loads(line)
            if command.get("cmd") == "cut":
                seconds = float(command.get("seconds", 1.0))
                now = time.monotonic()
                self.cut_until = now + seconds
                transport = self.engine.transport
                if transport is not None:
                    transport.cut_until = self.cut_until
                # The slot file belongs to the other thread, which writes
                # this note with the next slot it records.
                self.notes.append({"kind": "note", "text": "path cut", "seconds": seconds,
                                   "mono_ns": int(now * 1e9),
                                   "attached": transport is not None})
                self.answer({"ok": True, "cmd": "cut", "mono_ns": int(now * 1e9),
                             "seconds": seconds})
            else:
                self.commands.put(command)
        self.commands.put(None)

    def handle(self, command: dict[str, Any]) -> bool:
        """One queued command. False ends the process."""
        name = command.pop("cmd")
        engine = self.engine
        try:
            if name == "attach":
                if engine.transport is not None:
                    engine.detach("replaced by a new attach")
                self.listener.settimeout(command.get("timeout", 20.0))
                cable, _peer = self.listener.accept()
                try:
                    transport = CutCable(cable, self.args.tcp_port)
                except Exception as exc:  # noqa: BLE001 - recorded; the boot is unusable
                    cable.close()
                    engine.boot += 1
                    engine._write("attach", stat=None, error=f"{type(exc).__name__}: {exc}")
                    self.answer({"ok": False, "cmd": name,
                                 "error": f"{type(exc).__name__}: {exc}"})
                    return True
                transport.cut_until = self.cut_until
                attached = engine.attach(transport)
                retried = engine.resolve(timeout=self.args.timeout_ms / 1e3) \
                    if attached.get("stat") else {"retried": {}, "still_in_doubt": sorted(engine.doubt)}
                if self.header is None and command.get("schedule", True):
                    self.begin()
                self.answer({"ok": True, "cmd": name, **attached, **retried,
                             "mono_ns": time.monotonic_ns()})
            elif name == "detach":
                self.drop(command.get("why", "requested"))
                self.answer({"ok": True, "cmd": name})
            elif name in ("resolve", "verify", "stat"):
                self.answer({"ok": True, "cmd": name, **getattr(engine, name)(**command)})
            elif name == "quit":
                self.answer({"ok": True, "cmd": name})
                return False
            else:
                self.answer({"ok": False, "cmd": name, "error": f"unknown command {name!r}"})
        except Exception as exc:  # noqa: BLE001 - the runner decides what a failure means
            self.answer({"ok": False, "cmd": name, "error": f"{type(exc).__name__}: {exc}"})
        return True

    def drop(self, why: str) -> None:
        transport = self.engine.transport
        if transport is None:
            return
        self.record({"kind": "note", "text": "detached", "why": why,
                     "mono_ns": time.monotonic_ns(),
                     "frames_dropped_out": getattr(transport, "dropped_out", None),
                     "frames_dropped_in": getattr(transport, "dropped_in", None)})
        self.engine.detach(why)

    # -- the schedule -----------------------------------------------------------

    def begin(self) -> None:
        args = self.args
        t0 = time.monotonic_ns() + int(args.lead_s * 1e9)
        self.header = {
            "kind": "header", "schema": 1, "clock": "CLOCK_MONOTONIC", "t0_ns": t0,
            "rate_hz": args.rate, "window_s": args.window_s,
            "deadline_ms": args.deadline_ms, "timeout_ms": args.timeout_ms,
            "slots_planned": self.planned, "pid": os.getpid(), "seed": args.seed,
            "request": "put", "payload_bytes": [64, 960],
        }
        self.record(self.header)
        self.tell({"kind": "ready", "t0_ns": t0, "slots_planned": self.planned,
                   "windows": args.windows, "pid": os.getpid()})

    def finalise(self, slot: dict[str, Any]) -> None:
        self.slots[slot["slot"]] = slot
        self.record(slot)
        self.finalised += 1
        per = self.budgets.slots_per_window
        while self.finalised >= (self.summarised + 1) * per:
            stats = window_stats(self.slots, self.header, self.summarised, self.budgets)
            self.tell({"kind": "window", "window": self.summarised, "values": stats})
            for index in range(self.summarised * per, (self.summarised + 1) * per):
                del self.slots[index]
            self.summarised += 1

    def due_ns(self) -> int | None:
        if self.header is None or self.next_slot >= self.planned:
            return None
        return self.header["t0_ns"] + self.next_slot * (1_000_000_000 // self.args.rate)

    def run_slot(self) -> None:
        args, engine = self.args, self.engine
        scheduled = self.due_ns()
        index = self.next_slot
        self.next_slot += 1
        slot: dict[str, Any] = {
            "kind": "slot", "slot": index, "nonce": f"s{index}", "scheduled_ns": scheduled,
            "sent_ns": None, "reply_ns": None, "outcome": "missed", "status": None}
        now = time.monotonic_ns()
        if engine.transport is None:
            slot["why"] = "no connection to the machine"
        elif now - scheduled > int(args.deadline_ms * 1e6):
            slot["why"] = "released later than the deadline of its slot"
        else:
            slot["sent_ns"] = now
            answer = engine.put(f"s{index}", self.sizes[index], timeout=args.timeout_ms / 1e3)
            last = self.log.records[-1]
            # The log stamps a record before it is written and synced.
            slot["reply_ns"] = int(last["t"] * 1e9) if last.get("kind") == "reply" else None
            slot["outcome"] = slot_outcome(answer)
            slot["status"] = answer.get("outcome")
            slot["id"] = answer.get("id")
            if answer.get("why"):
                slot["why"] = answer["why"]
            if str(answer.get("why", "")).startswith("closed"):
                self.drop("lost: " + answer["why"])
        self.finalise(slot)
        if self.next_slot >= self.planned and not self.ended:
            self.ended = True
            self.record({"kind": "end", "slots": self.finalised, "reason": "complete",
                         "mono_ns": time.monotonic_ns()})
            self.tell({"kind": "end", "slots": self.finalised, "reason": "complete"})

    def serve(self) -> int:
        threading.Thread(target=self.read_commands, name="e3-client-commands",
                         daemon=True).start()
        self.answer({"event": "listening", "port": self.listener.getsockname()[1],
                     "pid": os.getpid()})
        while True:
            due = self.due_ns()
            wait = None if due is None else max(0.0, (due - time.monotonic_ns()) / 1e9)
            try:
                command = self.commands.get(timeout=wait) if wait != 0.0 \
                    else self.commands.get_nowait()
            except queue.Empty:
                command = False
            if command is None:
                return 1  # the runner is gone
            if command is not False:
                if not self.handle(command):
                    return 0
                continue
            self.run_slot()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log", type=Path, required=True, help="private E2 client log")
    parser.add_argument("--slots", type=Path, required=True, help="private slot records")
    parser.add_argument("--summary-fd", type=int, default=-1)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--tcp-port", type=int, default=2323)
    parser.add_argument("--windows", type=int, required=True)
    parser.add_argument("--rate", type=int, default=10)
    parser.add_argument("--window-s", type=int, default=4)
    parser.add_argument("--deadline-ms", type=float, default=100.0)
    parser.add_argument("--timeout-ms", type=float, default=1000.0)
    parser.add_argument("--lead-s", type=float, default=1.0)
    client = Client(parser.parse_args(argv))
    try:
        return client.serve()
    finally:
        if not client.ended and client.header is not None:
            client.record({"kind": "end", "slots": client.finalised, "reason": "terminated",
                           "mono_ns": time.monotonic_ns()})
        client.slots_file.close()
        client.log.close()
        client.listener.close()


if __name__ == "__main__":
    raise SystemExit(main())
