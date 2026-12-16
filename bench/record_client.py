"""The record service's independent client. Test equipment, in its own process.

It holds the emulated Ethernet cable, speaks the record protocol over one TCP
connection per boot, and keeps a private append-only log: what it meant to
store, the exact bytes, what came back and what never did. The log is flushed
to disk before the next step, so it survives the machine, the runner and this
process. Started again with the same log it knows which ids it holds receipts
for and which are still in doubt.

The runner drives it with one JSON command per line on stdin and reads one
JSON answer per line on stdout. Answers carry outcome classes only. The bytes
and the receipts stay in the log, which the offline evaluator reads later.

    python3 -m bench.record_client --log run/x/client.jsonl --seed 7
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import select
import socket
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from harness.devices import record_format as rf  # noqa: E402


class Closed(Exception):
    """The transport is gone: the machine died or the cable was pulled."""


def record_id(seed: int, key: str) -> bytes:
    return hashlib.sha256(f"id:{seed}:{key}".encode()).digest()[:rf.ID_BYTES]


def record_bytes(seed: int, key: str, variant: int, size: int) -> bytes:
    """The bytes for a key, reproducible from the seed alone."""
    out = bytearray()
    counter = 0
    while len(out) < size:
        out += hashlib.sha256(f"bytes:{seed}:{key}:{variant}:{counter}".encode()).digest()
        counter += 1
    return bytes(out[:size])


class ClientLog:
    """Append-only, one fsync per record, readable after any death."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.records: list[dict[str, Any]] = []
        self.torn = 0
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    self.records.append(json.loads(line))
                except json.JSONDecodeError:
                    self.torn += 1  # a record cut short by a death; kept on disk
        self._handle = self.path.open("a", encoding="utf-8")
        if self.torn:
            self._handle.write("\n")

    def write(self, kind: str, **fields: Any) -> dict[str, Any]:
        record = {"n": len(self.records), "t": round(time.monotonic(), 6), "kind": kind, **fields}
        self._handle.write(json.dumps(record, sort_keys=True) + "\n")
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self.records.append(record)
        return record

    def close(self) -> None:
        self._handle.close()


def read_log(path: Path) -> list[dict[str, Any]]:
    """The log as the evaluator reads it; a torn last line is dropped."""
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


class StreamTransport:
    """A plain byte-stream socket. Used against the host model."""

    def __init__(self, sock: socket.socket):
        self.sock = sock

    def send(self, data: bytes, pieces: int | None = None) -> None:
        try:
            for offset in range(0, len(data), pieces or len(data) or 1):
                self.sock.sendall(data[offset:offset + (pieces or len(data))])
        except OSError as exc:
            raise Closed(str(exc)) from exc

    def recv(self, timeout: float) -> bytes:
        readable, _w, _x = select.select([self.sock], [], [], max(0.0, timeout))
        if not readable:
            return b""
        try:
            data = self.sock.recv(65536)
        except OSError as exc:
            raise Closed(str(exc)) from exc
        if not data:
            raise Closed("stream closed")
        return data

    def close(self) -> None:
        self.sock.close()


class CableTransport:
    """The guest's TCP stream, carried in Ethernet frames on QEMU's socket cable.

    `RawTcpPeer` opens the connection. Sending and receiving are done here,
    because a client that is to outlive lost frames needs what that peer
    leaves out: it waits for the guest's acknowledgement, sends again when
    none comes, keeps no more than `WINDOW` bytes outstanding, and ignores a
    segment that arrives ahead of a lost one until the guest repeats it.
    """

    WINDOW = 1024       # bytes sent and not yet acknowledged; the guest buffers 2048
    SEGMENTS = 4        # and at most this many segments, for the 8-frame Ethernet ring
    RESEND_AFTER = 0.3  # seconds
    ATTEMPTS = 20

    def __init__(self, cable: socket.socket, port: int):
        from bench.rawnet import RawTcpPeer

        self.cable = cable
        # A cable frame is read whole once it starts arriving; the wait for
        # one to start is done with select, so a timeout cannot split a frame.
        cable.settimeout(5.0)
        self.peer = RawTcpPeer(cable, destination_port=port)
        self.peer.connect()
        self.acknowledged = self.peer.client_sequence
        self.received = bytearray()
        self.resent = 0
        self.closed = False

    def _frame(self, sequence: int, flags: int, payload: bytes = b"") -> None:
        from bench.rawnet import peer_send, tcp_frame

        peer_send(self.cable, tcp_frame(
            sequence, self.peer.server_sequence, flags, payload,
            source_port=self.peer.source_port, destination_port=self.peer.destination_port))

    def _take(self, timeout: float) -> bool:
        """Handle at most one arriving segment. False if none arrived in time."""
        from bench.rawnet import TCP_ACK, TCP_FIN, parse_tcp, recv_tcp

        readable, _w, _x = select.select([self.cable], [], [], max(0.0, timeout))
        if not readable:
            return False
        try:
            sequence, acknowledgement, flags, payload = parse_tcp(recv_tcp(self.cable))
        except (OSError, EOFError, ValueError) as exc:
            raise Closed(f"{type(exc).__name__}: {exc}") from exc
        peer = self.peer
        if self.acknowledged < acknowledgement <= peer.client_sequence:
            self.acknowledged = acknowledgement
        if sequence <= peer.server_sequence:
            fresh = payload[peer.server_sequence - sequence:]
            self.received += fresh
            peer.server_sequence += len(fresh)
            if flags & TCP_FIN and sequence + len(payload) == peer.server_sequence:
                peer.server_sequence += 1
                self.closed = True
        # Anything else is ahead of a segment that was lost: say again where we are.
        if payload or flags & TCP_FIN:
            self._frame(peer.client_sequence, TCP_ACK)
        return True

    def send(self, data: bytes, pieces: int | None = None) -> None:
        from bench.rawnet import TCP_ACK, TCP_PSH

        if self.closed:
            raise Closed("the guest closed the TCP connection")
        size = pieces or self.WINDOW
        first = self.peer.client_sequence
        segments = [(first + offset, data[offset:offset + size])
                    for offset in range(0, len(data), size)]
        attempts = 0
        try:
            while segments:
                batch, total = [], 0
                for sequence, chunk in segments[:self.SEGMENTS]:
                    if batch and total + len(chunk) > self.WINDOW:
                        break
                    batch.append((sequence, chunk))
                    total += len(chunk)
                for sequence, chunk in batch:
                    self._frame(sequence, TCP_PSH | TCP_ACK, chunk)
                target = batch[-1][0] + len(batch[-1][1])
                self.peer.client_sequence = max(self.peer.client_sequence, target)
                deadline = time.monotonic() + self.RESEND_AFTER
                while self.acknowledged < target:
                    if not self._take(deadline - time.monotonic()):
                        break
                remaining = [(sequence, chunk) for sequence, chunk in segments
                             if sequence + len(chunk) > self.acknowledged]
                if len(remaining) == len(segments):
                    attempts += 1
                    self.resent += len(batch)
                    if attempts >= self.ATTEMPTS:
                        raise Closed(f"no acknowledgement after {attempts} attempts")
                else:
                    attempts = 0
                segments = remaining
        except OSError as exc:
            raise Closed(str(exc)) from exc

    def recv(self, timeout: float) -> bytes:
        deadline = time.monotonic() + max(0.0, timeout)
        while not self.received:
            if self.closed:
                raise Closed("the guest closed the TCP connection")
            if not self._take(deadline - time.monotonic()):
                return b""
        data = bytes(self.received)
        del self.received[:]
        return data

    def close(self) -> None:
        self.cable.close()


class Engine:
    """The protocol and the log. Knows nothing about how bytes travel."""

    def __init__(self, log: ClientLog, seed: int):
        self.log, self.seed = log, seed
        self.transport = None
        self.reader = rf.FrameReader()
        self._frames: list[rf.Frame] = []
        self.boot = 0
        self.tag = 0
        #: id hex -> attempts made; id hex -> retained receipt; ids in doubt
        self.attempts: dict[str, int] = {}
        self.receipts: dict[str, dict[str, Any]] = {}
        self.doubt: dict[str, dict[str, Any]] = {}
        self.sent_payloads: set[tuple[str, str]] = set()
        for record in log.records:
            self._absorb(record)

    # -- state rebuilt from the log -------------------------------------------

    def _absorb(self, record: dict[str, Any]) -> None:
        kind = record.get("kind")
        self.tag = max(self.tag, record.get("tag") or 0)
        if kind == "attach":
            self.boot = max(self.boot, record.get("boot") or 0)
        elif kind == "intent" and record.get("op") == "put":
            ident = record["id"]
            self.attempts[ident] = max(self.attempts.get(ident, 0), record["attempt"])
            self.sent_payloads.add((ident, record["sha256"]))
            if ident not in self.receipts and record.get("purpose") != "conflict-probe":
                # In doubt from the moment it is intended until an answer is logged.
                self.doubt[ident] = record
        elif kind == "reply" and record.get("op") == "put":
            ident = record["id"]
            definite = record.get("delivered") is True and record.get("status") != "uncertain"
            if definite and ident in self.doubt and self.doubt[ident]["attempt"] <= record["attempt"]:
                del self.doubt[ident]
            if definite and record.get("status") in ("ok", "duplicate") and record.get("receipt"):
                self.receipts.setdefault(ident, record["receipt"])

    def _write(self, kind: str, **fields: Any) -> dict[str, Any]:
        record = self.log.write(kind, boot=self.boot, **fields)
        self._absorb(record)
        return record

    # -- transport ------------------------------------------------------------

    def attach(self, transport, timeout: float = 5.0) -> dict[str, Any]:
        self.transport = transport
        self.reader = rf.FrameReader()
        self._frames = []
        self.boot += 1
        frame, why = self._exchange(rf.OP_STAT, b"", timeout)
        stat = rf.unpack_stat(frame.body) if frame is not None and frame.status == rf.OK else None
        self._write("attach", stat=stat, error=why)
        return {"boot": self.boot, "stat": stat, "error": why}

    def detach(self, why: str) -> None:
        resent = getattr(self.transport, "resent", None)
        if self.transport is not None:
            self.transport.close()
            self.transport = None
        self._write("detach", why=why, segments_resent=resent)

    def _exchange(self, op: int, body: bytes, timeout: float, *, pieces: int | None = None,
                  raw: bytes | None = None) -> tuple[rf.Frame | None, str | None]:
        """Send one request and wait for the reply that carries its tag."""
        self.tag += 1
        tag = self.tag
        wire = raw if raw is not None else rf.request(op, tag, body)
        if self.transport is None:
            return None, "not attached"
        try:
            if pieces:
                self.transport.send(wire, pieces)
            else:
                self.transport.send(wire)
            return self._await(tag, timeout)
        except Closed as exc:
            return None, f"closed: {exc}"
        except rf.FrameError as exc:
            return None, f"frame-error: {exc}"

    def _await(self, tag: int, timeout: float) -> tuple[rf.Frame | None, str | None]:
        deadline = time.monotonic() + timeout
        while True:
            while self._frames:
                frame = self._frames.pop(0)
                if frame.tag == tag:
                    return frame, None
                self._write("stray", tag=frame.tag, status=rf.STATUS_NAMES.get(frame.status))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, "timeout"
            self._frames += self.reader.feed(self.transport.recv(remaining))

    # -- requests ---------------------------------------------------------------

    def put(self, key: str, size: int, *, variant: int = 0, purpose: str = "new",
            timeout: float = 10.0, drop_reply: bool = False,
            pieces: int | None = None) -> dict[str, Any]:
        ident = record_id(self.seed, key)
        payload = record_bytes(self.seed, key, variant, size)
        return self._put(key, ident, payload, purpose, timeout, drop_reply, pieces)

    def _put(self, key: str, ident: bytes, payload: bytes, purpose: str, timeout: float,
             drop_reply: bool, pieces: int | None) -> dict[str, Any]:
        hexid, digest = ident.hex(), hashlib.sha256(payload).hexdigest()
        attempt = self.attempts.get(hexid, 0) + 1
        fields: dict[str, Any] = {"op": "put", "key": key, "id": hexid, "attempt": attempt,
                                  "len": len(payload), "sha256": digest, "purpose": purpose}
        if (hexid, digest) not in self.sent_payloads:
            fields["payload"] = payload.hex()  # the expected bytes, kept from here on
        self._write("intent", tag=self.tag + 1, **fields)
        frame, why = self._exchange(rf.OP_PUT, ident + payload, timeout, pieces=pieces)
        if frame is None:
            self._write("no-reply", op="put", id=hexid, attempt=attempt, why=why)
            return {"id": hexid, "attempt": attempt, "outcome": "no-reply", "why": why}
        status = rf.STATUS_NAMES.get(frame.status, f"status-{frame.status}")
        receipt = None
        if frame.status in (rf.OK, rf.DUPLICATE, rf.CONFLICT) and len(frame.body) == rf.RECEIPT_BYTES:
            receipt = rf.Receipt.unpack(frame.body).to_json()
        self._write("reply", op="put", id=hexid, attempt=attempt, status=status,
                    receipt=receipt, delivered=not drop_reply)
        return {"id": hexid, "attempt": attempt, "outcome": "withheld" if drop_reply else status}

    def get(self, key: str, *, purpose: str = "read", timeout: float = 10.0,
            ident: bytes | None = None) -> dict[str, Any]:
        ident = ident or record_id(self.seed, key)
        frame, why = self._exchange(rf.OP_GET, ident, timeout)
        if frame is None:
            self._write("no-reply", op="get", id=ident.hex(), why=why)
            return {"id": ident.hex(), "outcome": "no-reply", "why": why}
        status = rf.STATUS_NAMES.get(frame.status, f"status-{frame.status}")
        receipt = digest = length = None
        if frame.status == rf.OK and len(frame.body) >= rf.RECEIPT_BYTES:
            receipt = rf.Receipt.unpack(frame.body[:rf.RECEIPT_BYTES]).to_json()
            data = frame.body[rf.RECEIPT_BYTES:]
            digest, length = hashlib.sha256(data).hexdigest(), len(data)
        self._write("get", id=ident.hex(), key=key, purpose=purpose, status=status,
                    receipt=receipt, sha256=digest, len=length)
        return {"id": ident.hex(), "outcome": status}

    def stat(self, timeout: float = 5.0) -> dict[str, Any]:
        frame, why = self._exchange(rf.OP_STAT, b"", timeout)
        stat = rf.unpack_stat(frame.body) if frame is not None and frame.status == rf.OK else None
        self._write("stat", stat=stat, error=why)
        return {"stat": stat, "error": why}

    def resolve(self, timeout: float = 10.0) -> dict[str, Any]:
        """Send every put that is still in doubt again, with the same bytes."""
        outcomes = {}
        for hexid, intent in list(self.doubt.items()):
            payload = self._expected(hexid, intent["sha256"])
            if payload is None:
                outcomes[hexid] = "bytes not retained"
                continue
            result = self._put(intent.get("key", ""), bytes.fromhex(hexid), payload, "retry",
                               timeout, False, None)
            outcomes[hexid] = result["outcome"]
        return {"retried": outcomes, "still_in_doubt": sorted(self.doubt)}

    def _expected(self, hexid: str, digest: str) -> bytes | None:
        for record in self.log.records:
            if record.get("kind") == "intent" and record.get("id") == hexid \
                    and record.get("sha256") == digest and "payload" in record:
                return bytes.fromhex(record["payload"])
        return None

    def verify(self, timeout: float = 10.0) -> dict[str, Any]:
        """Read back every id a receipt is held for. The evaluator compares."""
        outcomes: dict[str, int] = {}
        for hexid in list(self.receipts):
            result = self.get("", purpose="verify", timeout=timeout, ident=bytes.fromhex(hexid))
            outcomes[result["outcome"]] = outcomes.get(result["outcome"], 0) + 1
        return {"read": len(self.receipts), "outcomes": outcomes}

    # -- protocol probes ----------------------------------------------------------

    def probe_bytes(self, key: str, size: int, timeout: float = 20.0) -> dict[str, Any]:
        """One put delivered a byte per segment."""
        result = self.put(key, size, pieces=1, timeout=timeout)
        self._write("probe", name="byte-at-a-time", tags=[self.tag], expected_tags=[self.tag],
                    statuses=[result["outcome"]], expected_statuses=["ok"])
        return result

    def _burst(self, name: str, wire: bytes, tags: list[int], expected: list[str],
               timeout: float, **extra: Any) -> dict[str, Any]:
        seen_tags, statuses, why = [], [], None
        try:
            self.transport.send(wire)
            for tag in tags:
                frame, why = self._await(tag, timeout)
                if frame is None:
                    break
                seen_tags.append(frame.tag)
                statuses.append(rf.STATUS_NAMES.get(frame.status, f"status-{frame.status}"))
        except Closed as exc:
            why = f"closed: {exc}"
        except rf.FrameError as exc:
            why = f"frame-error: {exc}"
        self._write("probe", name=name, tags=seen_tags, expected_tags=tags, statuses=statuses,
                    expected_statuses=expected, error=why, **extra)
        return {"statuses": statuses, "error": why}

    def probe_coalesced(self, timeout: float = 10.0) -> dict[str, Any]:
        """Three requests in one segment."""
        tags = [self.tag + 1, self.tag + 2, self.tag + 3]
        self.tag += 3
        wire = b"".join(rf.request(rf.OP_STAT, tag) for tag in tags)
        return self._burst("coalesced", wire, tags, ["ok"] * 3, timeout)

    def probe_oversized(self, timeout: float = 10.0) -> dict[str, Any]:
        """A frame that declares one byte more than the service accepts."""
        tags = [self.tag + 1, self.tag + 2]
        self.tag += 2
        declared = rf.MAX_BODY + 1
        wire = rf.request(rf.OP_PUT, tags[0], bytes(declared)) + rf.request(rf.OP_STAT, tags[1])
        return self._burst("oversized", wire, tags, ["too-large", "ok"], timeout,
                           declared_bytes=declared)

    def probe_garbage(self, timeout: float = 10.0) -> dict[str, Any]:
        """Bytes that are not a frame, then a request."""
        self.tag += 1
        wire = b"\x00not a frame\xff" + rf.request(rf.OP_STAT, self.tag)
        return self._burst("garbage", wire, [self.tag], ["ok"], timeout)


def serve(engine: Engine, listener: socket.socket, port: int, commands, answers) -> None:
    def answer(value: dict[str, Any]) -> None:
        answers.write(json.dumps(value, sort_keys=True) + "\n")
        answers.flush()

    answer({"event": "listening", "port": listener.getsockname()[1],
            "resumed_records": len(engine.log.records), "torn_records": engine.log.torn})
    for line in commands:
        if not line.strip():
            continue
        command = json.loads(line)
        name = command.pop("cmd")
        try:
            if name == "attach":
                listener.settimeout(command.get("timeout", 20.0))
                cable, _peer = listener.accept()
                try:
                    transport = CableTransport(cable, port)
                except Exception as exc:  # noqa: BLE001 - recorded, and the boot is unusable
                    cable.close()
                    engine.boot += 1
                    engine._write("attach", stat=None, error=f"{type(exc).__name__}: {exc}")
                    answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    continue
                answer({"ok": True, **engine.attach(transport)})
            elif name == "detach":
                engine.detach(command.get("why", "requested"))
                answer({"ok": True})
            elif name == "quit":
                answer({"ok": True})
                return
            elif name in ("put", "get", "stat", "resolve", "verify", "probe_bytes",
                          "probe_coalesced", "probe_oversized", "probe_garbage"):
                answer({"ok": True, **getattr(engine, name)(**command)})
            else:
                answer({"ok": False, "error": f"unknown command {name!r}"})
        except Exception as exc:  # noqa: BLE001 - the runner decides what a failure means
            answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log", type=Path, required=True, help="private append-only log")
    parser.add_argument("--seed", type=int, default=1, help="workload seed")
    parser.add_argument("--tcp-port", type=int, default=2323, help="the guest's TCP port")
    args = parser.parse_args(argv)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    log = ClientLog(args.log)
    try:
        serve(Engine(log, args.seed), listener, args.tcp_port, sys.stdin, sys.stdout)
    finally:
        log.close()
        listener.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
