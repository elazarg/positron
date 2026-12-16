"""Authenticated TCP channel for one sequential x86 operator and relay.

Both roles need the same private 32-byte key. A fresh handshake binds each
direction to both nonces. Every frame carries its byte length, sequence,
UTF-8 JSON object and MAC. Payloads are visible on the network. Keep secrets
out of commands and telemetry. After I/O or validation failure on receive,
reconnect and read current state before deciding whether to repeat work.
"""
from __future__ import annotations

from collections import deque
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import secrets
import selectors
import socket
import stat
import struct
import threading
from threading import TIMEOUT_MAX
import time

_MAGIC = b"POSITRON-LAN\x01"
_HEADER = struct.Struct("!IQ")
_SIZE = 32  # key, nonce and SHA-256 digest lengths
MAX_BODY = 64 * 1024
PENDING = 8  # unauthenticated connections an Acceptor holds at once


def _private(stream):
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular key file")
    if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("Expected a mode 0600 key file owned by the current user")


def make_key(path: Path) -> None:
    """Create a fresh key without displaying it or replacing an existing file."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
        if os.name == "posix":
            os.fchmod(stream.fileno(), 0o600)
        _private(stream)
        stream.write(secrets.token_bytes(_SIZE))
        stream.flush()
        os.fsync(stream.fileno())


def _check_key(key):
    if type(key) is not bytes or len(key) != _SIZE:
        raise ValueError("Expected a 32-byte LAN key")


def load_key(path: Path) -> bytes:
    """Require a regular private file. On Windows use a user-only ACL."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        _private(stream)
        key = stream.read(_SIZE + 1)
    _check_key(key)
    return key


def _address(ip, port, *, binding=False):
    if type(ip) is not str or type(port) is not int or not (0 if binding else 1) <= port <= 65535:
        raise ValueError("Expected one IPv4 address and a valid TCP port")
    address = ipaddress.IPv4Address(ip)
    if address.packed[0] == 0 or address.is_multicast or address.is_reserved:
        raise ValueError("Expected a specific unicast IPv4 address")
    return str(address), port


def listen(ip: str, port: int) -> socket.socket:
    """Bind just the requested local address. Port zero selects an unused port."""
    endpoint = _address(ip, port, binding=True)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "posix":
            # A relay that replaces a killed one binds the same port while the dead
            # process's connections are still in TIME_WAIT. On POSIX this option allows
            # that and still refuses a port another listener holds.
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(endpoint)
        listener.listen(4)
        return listener
    except BaseException:
        listener.close()
        raise


def _deadline(timeout):
    if type(timeout) not in (int, float) or not 0 < timeout < TIMEOUT_MAX:
        raise ValueError("Expected a positive finite timeout in seconds")
    return time.monotonic() + timeout


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("LAN operation timed out")
    return left


def _read(sock, count, deadline):
    data = bytearray()
    while len(data) < count:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError("Peer disconnected")
        data.extend(chunk)
    return bytes(data)


def _write(sock, data, deadline):
    sock.settimeout(_remaining(deadline))
    sock.sendall(data)


def _tag(key, data):
    return hmac.digest(key, data, "sha256")


def _verify(key, data, expected):
    if not hmac.compare_digest(_tag(key, data), expected):
        raise ValueError("LAN authentication failed")


def accept(listener: socket.socket, key: bytes, timeout: float) -> Channel:
    """Accept one peer. The listener can be reused after any failed handshake."""
    _check_key(key)
    listener.settimeout(_remaining(_deadline(timeout)))
    peer, _ = listener.accept()
    try:
        deadline = _deadline(timeout)
        hello = _MAGIC + secrets.token_bytes(_SIZE)
        _write(peer, hello, deadline)
        response = _read(peer, 2 * _SIZE, deadline)
        context = hello + response[:_SIZE]
        _verify(key, context + b"operator", response[_SIZE:])
        _write(peer, _tag(key, context + b"relay"), deadline)
        return Channel(peer, timeout, _tag(key, context + b"down"), _tag(key, context + b"up"))
    except BaseException:
        peer.close()
        raise


class Acceptor:
    """Authenticate peers in the background, several at a time.

    `accept` runs one handshake at a time. A peer that connects and then says
    nothing holds the listener for the whole timeout, and one new socket per
    timeout keeps every other peer waiting. Here one thread owns the listener
    and advances every handshake without blocking on any of them. Each has its
    own deadline. At most `pending` unauthenticated connections are held. One
    more closes the oldest, so stalled peers cannot fill the table. A peer
    that proves the key waits in a short queue for `get`.

    This bounds what a silent or slow stranger can cost. It is not protection
    from a flood: a peer that opens `pending` connections faster than an
    honest handshake completes can still push that handshake out.
    """

    def __init__(self, listener, key, timeout, *, pending=PENDING, ready=2):
        _check_key(key)
        _deadline(timeout)
        if type(pending) is not int or type(ready) is not int or pending < 1 or ready < 1:
            raise ValueError("Expected positive connection limits")
        self._listener, self._key, self._timeout = listener, key, timeout
        self._limit, self._queue = pending, ready
        self._ready = deque()
        self._changed = threading.Condition()
        self._closed = False
        # Totals since start. `evicted` and `expired` never proved the key.
        self.counts = dict(authenticated=0, refused=0, expired=0, evicted=0, superseded=0)
        self._wake, self._woken = socket.socketpair()
        listener.setblocking(False)
        self._thread = threading.Thread(target=self._run, name="x86-lan-acceptor", daemon=True)
        self._thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get(self, timeout):
        """Return the next authenticated channel, or raise TimeoutError."""
        with self._changed:
            if not self._changed.wait_for(lambda: self._ready or self._closed, timeout) or not self._ready:
                raise TimeoutError("No authenticated peer")
            return self._ready.popleft()

    def close(self):
        """Stop accepting. The listener stays open and belongs to the caller."""
        with self._changed:
            if self._closed:
                return
            self._closed = True
            self._changed.notify_all()
        try:
            self._wake.send(b"x")
        except OSError:
            pass
        self._thread.join()
        for sock in (self._wake, self._woken):
            sock.close()
        while self._ready:
            self._ready.popleft().close()
        try:
            self._listener.settimeout(None)
        except OSError:
            pass

    def _run(self):
        pending = {}  # socket -> (deadline, hello, received). Insertion order is age.
        with selectors.DefaultSelector() as selector:
            def drop(sock, why):
                selector.unregister(sock)
                del pending[sock]
                self.counts[why] += 1  # counted before the peer can see the close
                sock.close()

            selector.register(self._listener, selectors.EVENT_READ)
            selector.register(self._woken, selectors.EVENT_READ)
            try:
                while not self._closed:
                    now = time.monotonic()
                    wait = min((entry[0] for entry in pending.values()), default=now + 1) - now
                    for event, _ in selector.select(max(0, wait)):
                        sock = event.fileobj
                        if sock is self._listener:
                            self._admit(selector, pending, drop)
                        elif sock in pending:
                            self._advance(selector, pending, drop, sock)
                    now = time.monotonic()
                    for sock in [sock for sock, entry in pending.items() if entry[0] <= now]:
                        drop(sock, "expired")
            finally:
                for sock in pending:
                    sock.close()

    def _admit(self, selector, pending, drop):
        try:
            peer, _ = self._listener.accept()
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            time.sleep(.05)  # out of descriptors, or the caller closed the listener
            return
        try:
            peer.setblocking(False)
            hello = _MAGIC + secrets.token_bytes(_SIZE)
            if peer.send(hello) != len(hello):
                raise OSError("Short write on a new connection")
        except OSError:
            peer.close()
            return
        while len(pending) >= self._limit:
            drop(next(iter(pending)), "evicted")
        pending[peer] = (time.monotonic() + self._timeout, hello, bytearray())
        selector.register(peer, selectors.EVENT_READ)

    def _advance(self, selector, pending, drop, sock):
        _, hello, received = pending[sock]
        try:
            chunk = sock.recv(2 * _SIZE - len(received))
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            chunk = b""
        if not chunk:
            return drop(sock, "refused")
        received.extend(chunk)
        if len(received) < 2 * _SIZE:
            return
        context = hello + bytes(received[:_SIZE])
        if not hmac.compare_digest(_tag(self._key, context + b"operator"), bytes(received[_SIZE:])):
            return drop(sock, "refused")
        proof = _tag(self._key, context + b"relay")
        try:
            if sock.send(proof) != len(proof):
                raise OSError("Short write while answering a handshake")
        except OSError:
            return drop(sock, "refused")
        selector.unregister(sock)
        del pending[sock]
        channel = Channel(sock, self._timeout, _tag(self._key, context + b"down"),
                          _tag(self._key, context + b"up"))
        with self._changed:
            self.counts["authenticated"] += 1
            if self._closed:
                return channel.close()
            while len(self._ready) >= self._queue:
                # Same key, so the same operator. The newest connection is the live one.
                self._ready.popleft().close()
                self.counts["superseded"] += 1
            self._ready.append(channel)
            self._changed.notify_all()


def connect(ip: str, port: int, key: bytes, timeout: float) -> Channel:
    """Connect to a literal relay address and authenticate it before use."""
    _check_key(key)
    endpoint = _address(ip, port)
    deadline = _deadline(timeout)
    peer = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        peer.settimeout(_remaining(deadline))
        peer.connect(endpoint)
        hello = _read(peer, len(_MAGIC) + _SIZE, deadline)
        if not hello.startswith(_MAGIC):
            raise ValueError("Unknown LAN protocol")
        nonce = secrets.token_bytes(_SIZE)
        context = hello + nonce
        _write(peer, nonce + _tag(key, context + b"operator"), deadline)
        _verify(key, context + b"relay", _read(peer, _SIZE, deadline))
        return Channel(peer, timeout, _tag(key, context + b"up"), _tag(key, context + b"down"))
    except BaseException:
        peer.close()
        raise


def _pairs(items):
    result = {}
    for name, value in items:
        if name in result:
            raise ValueError("Duplicate JSON key")
        result[name] = value
    return result


def _check(value, depth=0):
    if depth == 0 and type(value) is not dict:
        raise ValueError("Expected a JSON object")
    if depth > 32:
        raise ValueError("JSON nesting limit exceeded")
    if type(value) is dict:
        for name, item in value.items():
            if type(name) is not str:
                raise ValueError("Expected a string key")
            name.encode("utf-8")
            _check(item, depth + 1)
    elif type(value) is list:
        for item in value:
            _check(item, depth + 1)
    elif type(value) is str:
        value.encode("utf-8")  # reject unpaired surrogate escapes too
    elif type(value) is float and math.isfinite(value):
        return
    elif value is not None and type(value) not in (bool, int):
        raise ValueError("Expected a finite JSON value")


class Channel:
    """A sequential channel. Closing a channel never closes the listener."""

    def __init__(self, peer, timeout, tx_key, rx_key):
        self._peer = peer
        self._timeout = timeout
        self._tx_key, self._rx_key = tx_key, rx_key
        self._sent = self._received = 0

    def set_timeout(self, seconds):
        _deadline(seconds)
        self._timeout = seconds

    def close(self):
        self._peer.close()

    def fileno(self):
        """For `select`: wait for a frame without the timeout that closes the channel."""
        return self._peer.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def send(self, obj: dict) -> None:
        _check(obj)
        body = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if len(body) > MAX_BODY:
            raise ValueError("LAN frame too large")
        data = _HEADER.pack(len(body), self._sent) + body
        try:
            _write(self._peer, data + _tag(self._tx_key, data), _deadline(self._timeout))
            self._sent += 1
        except BaseException:
            self.close()
            raise

    def recv(self) -> dict:
        try:
            deadline = _deadline(self._timeout)
            header = _read(self._peer, _HEADER.size, deadline)
            size, seq = _HEADER.unpack(header)
            if not 2 <= size <= MAX_BODY or seq != self._received:
                raise ValueError("Invalid LAN frame length or sequence")
            body = _read(self._peer, size, deadline)
            _verify(self._rx_key, header + body, _read(self._peer, _SIZE, deadline))
            try:
                obj = json.loads(body.decode("utf-8"), object_pairs_hook=_pairs)
            except RecursionError:
                raise ValueError("JSON nesting limit exceeded") from None
            _check(obj)
            self._received += 1
            return obj
        except BaseException:
            self.close()
            raise
