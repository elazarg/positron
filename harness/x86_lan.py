"""Authenticated TCP channel for one sequential x86 operator and relay.

Both roles need the same private 32-byte key. A fresh handshake binds each
direction to both nonces. Every frame carries its byte length, sequence,
UTF-8 JSON object and MAC. Payloads are visible on the network. Keep secrets
out of commands and telemetry. After I/O or validation failure on receive,
reconnect and read current state before deciding whether to repeat work.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import secrets
import socket
import stat
import struct
from threading import TIMEOUT_MAX
import time

_MAGIC = b"POSITRON-LAN\x01"
_HEADER = struct.Struct("!IQ")
_SIZE = 32  # key, nonce and SHA-256 digest lengths
MAX_BODY = 64 * 1024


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
