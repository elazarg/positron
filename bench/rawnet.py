"""Small raw-Ethernet peers used by acceptance tests and world launchers.

QEMU's socket netdev carries each Ethernet frame behind a four-byte big-endian
length. This module implements that cable framing plus the narrow ARP/IPv4/TCP
client behavior POSITRON's static services need. It is deliberately not a
general host network stack.
"""

from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass

GUEST_MAC = b"\x52\x54\x00\x12\x34\x56"
HOST_MAC = b"\x52\x54\x00\x65\x43\x21"
GUEST_IP = b"\x0a\x00\x02\x0f"
HOST_IP = b"\x0a\x00\x02\x02"

TCP_FIN = 0x01
TCP_SYN = 0x02
TCP_PSH = 0x08
TCP_ACK = 0x10


def recv_exact(sock: socket.socket, length: int) -> bytes:
    out = bytearray()
    while len(out) < length:
        part = sock.recv(length - len(out))
        if not part:
            raise EOFError("QEMU closed the network peer")
        out += part
    return bytes(out)


def peer_send(sock: socket.socket, frame: bytes) -> None:
    sock.sendall(struct.pack(">I", len(frame)) + frame)


def peer_recv(sock: socket.socket) -> bytes:
    length = struct.unpack(">I", recv_exact(sock, 4))[0]
    if length > 65536:
        raise ValueError(f"implausible QEMU packet length {length}")
    return recv_exact(sock, length)


def _recv_matching(
    sock: socket.socket,
    predicate,
    *,
    description: str,
) -> bytes:
    """Demultiplex a raw cable without treating unrelated traffic as corruption."""
    for _attempt in range(64):
        frame = peer_recv(sock)
        if predicate(frame):
            return frame
    raise ValueError(f"no {description} among 64 Ethernet frames")


def recv_arp_reply(sock: socket.socket) -> bytes:
    return _recv_matching(
        sock,
        lambda frame: (
            len(frame) >= 14
            and frame[:6] == HOST_MAC
            and frame[12:14] == b"\x08\x06"
        ),
        description="ARP reply for the peer",
    )


def recv_tcp(sock: socket.socket) -> bytes:
    def for_this_flow(frame: bytes) -> bool:
        if (
            len(frame) < 34
            or frame[:6] != HOST_MAC
            or frame[12:14] != b"\x08\x00"
        ):
            return False
        ip = frame[14:]
        return (
            ip[9] == 6
            and ip[12:16] == GUEST_IP
            and ip[16:20] == HOST_IP
        )

    return _recv_matching(
        sock,
        for_this_flow,
        description="guest-to-peer IPv4 TCP frame",
    )


def checksum(data: bytes) -> int:
    if len(data) & 1:
        data += b"\0"
    words = struct.unpack(f"!{len(data) // 2}H", data)
    total = sum(words)
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def arp_request() -> bytes:
    arp = struct.pack(
        "!HHBBH6s4s6s4s",
        1,
        0x0800,
        6,
        4,
        1,
        HOST_MAC,
        HOST_IP,
        bytes(6),
        GUEST_IP,
    )
    return b"\xff" * 6 + HOST_MAC + b"\x08\x06" + arp


def tcp_frame(
    sequence: int,
    acknowledgement: int,
    flags: int,
    payload: bytes = b"",
    *,
    source_port: int = 49152,
    destination_port: int = 80,
) -> bytes:
    tcp_length = 20 + len(payload)
    offset_flags = (5 << 12) | flags
    tcp = struct.pack(
        "!HHIIHHHH",
        source_port,
        destination_port,
        sequence,
        acknowledgement,
        offset_flags,
        65535,
        0,
        0,
    )
    pseudo = HOST_IP + GUEST_IP + struct.pack("!BBH", 0, 6, tcp_length)
    tcp_checksum = checksum(pseudo + tcp + payload)
    tcp = tcp[:16] + struct.pack("!H", tcp_checksum) + tcp[18:]

    ip = struct.pack(
        "!BBHHHBBH4s4s",
        0x45,
        0,
        20 + tcp_length,
        0x4D58,
        0,
        64,
        6,
        0,
        HOST_IP,
        GUEST_IP,
    )
    ip = ip[:10] + struct.pack("!H", checksum(ip)) + ip[12:]
    return GUEST_MAC + HOST_MAC + b"\x08\x00" + ip + tcp + payload


def parse_tcp(frame: bytes) -> tuple[int, int, int, bytes]:
    if len(frame) < 54 or frame[:6] != HOST_MAC or frame[12:14] != b"\x08\x00":
        raise ValueError(f"not an IPv4 frame for the peer: {frame.hex()}")
    ip = frame[14:]
    ihl = (ip[0] & 0x0F) * 4
    total = struct.unpack("!H", ip[2:4])[0]
    if ip[9] != 6 or ip[12:16] != GUEST_IP or ip[16:20] != HOST_IP:
        raise ValueError(f"not guest-to-peer TCP: {frame.hex()}")
    tcp = ip[ihl:total]
    sequence, acknowledgement, offset_flags = struct.unpack("!IIH", tcp[4:14])
    offset = (offset_flags >> 12) * 4
    return sequence, acknowledgement, offset_flags & 0x01FF, tcp[offset:]


def parse_arp_reply(frame: bytes) -> tuple:
    if len(frame) < 42 or frame[:14] != HOST_MAC + GUEST_MAC + b"\x08\x06":
        raise ValueError(f"not the expected ARP reply: {frame.hex()}")
    return struct.unpack("!HHBBH6s4s6s4s", frame[14:42])


@dataclass(frozen=True)
class HttpResult:
    response: bytes
    latency_ns: int
    source_port: int


class RawHttpPeer:
    """One deterministic HTTP/1.1 client on QEMU's raw Ethernet cable."""

    def __init__(self, sock: socket.socket, *, destination_port: int = 80):
        self.sock = sock
        # QEMU's socket netdev is itself carried over TCP. Without NODELAY the
        # guest TCP ACK and request are two small writes in the outer stream,
        # which creates a ~40 ms delayed-ACK floor unrelated to either guest.
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.destination_port = destination_port
        self._resolved = False
        self._connections = 0

    def resolve(self) -> None:
        if self._resolved:
            return
        peer_send(self.sock, arp_request())
        arp = parse_arp_reply(recv_arp_reply(self.sock))
        expected = (1, 0x0800, 6, 4, 2, GUEST_MAC, GUEST_IP, HOST_MAC, HOST_IP)
        if arp != expected:
            raise ValueError(f"unexpected ARP fields: {arp!r}")
        self._resolved = True

    def get(self, path: bytes = b"/") -> HttpResult:
        """Open one connection, GET one path, and close it cleanly."""
        if not path.startswith(b"/") or b" " in path or b"\r" in path or b"\n" in path:
            raise ValueError(f"unsafe HTTP path {path!r}")
        self.resolve()

        index = self._connections
        self._connections += 1
        source_port = 49152 + (index % 8192)
        client_sequence = 1000 + index * 4096

        started = time.perf_counter_ns()
        peer_send(
            self.sock,
            tcp_frame(
                client_sequence,
                0,
                TCP_SYN,
                source_port=source_port,
                destination_port=self.destination_port,
            ),
        )
        server_sequence, acknowledgement, flags, payload = parse_tcp(
            recv_tcp(self.sock)
        )
        if acknowledgement != client_sequence + 1:
            raise ValueError(
                f"SYN-ACK acknowledged {acknowledgement}, expected {client_sequence + 1}"
            )
        if flags & (TCP_SYN | TCP_ACK) != TCP_SYN | TCP_ACK or payload:
            raise ValueError(f"unexpected SYN-ACK flags/payload: 0x{flags:x}, {payload!r}")

        client_sequence += 1
        server_sequence += 1
        peer_send(
            self.sock,
            tcp_frame(
                client_sequence,
                server_sequence,
                TCP_ACK,
                source_port=source_port,
                destination_port=self.destination_port,
            ),
        )
        request = b"GET " + path + b" HTTP/1.1\r\nHost: positron\r\n\r\n"
        peer_send(
            self.sock,
            tcp_frame(
                client_sequence,
                server_sequence,
                TCP_PSH | TCP_ACK,
                request,
                source_port=source_port,
                destination_port=self.destination_port,
            ),
        )
        client_sequence += len(request)

        response = bytearray()
        complete = False
        saw_fin = False
        completed_ns = 0
        for _attempt in range(32):
            sequence, acknowledgement, flags, payload = parse_tcp(recv_tcp(self.sock))
            if acknowledgement != client_sequence:
                raise ValueError(
                    f"server acknowledged {acknowledgement}, expected {client_sequence}"
                )
            if payload:
                if sequence != server_sequence:
                    raise ValueError(
                        f"server sequence {sequence}, expected {server_sequence}"
                    )
                response += payload
                server_sequence += len(payload)
            if flags & TCP_FIN:
                server_sequence += 1
                saw_fin = True
            if payload or flags & TCP_FIN:
                reply_flags = TCP_ACK | (TCP_FIN if flags & TCP_FIN else 0)
                peer_send(
                    self.sock,
                    tcp_frame(
                        client_sequence,
                        server_sequence,
                        reply_flags,
                        source_port=source_port,
                        destination_port=self.destination_port,
                    ),
                )
                if flags & TCP_FIN:
                    client_sequence += 1
            complete = _http_complete(response)
            if complete and not completed_ns:
                completed_ns = time.perf_counter_ns()
            if complete and saw_fin:
                break
        if not complete:
            raise ValueError(f"incomplete HTTP response after {len(response)} bytes")
        if not saw_fin:
            raise ValueError("HTTP server did not close the connection")
        _sequence, acknowledgement, flags, payload = parse_tcp(recv_tcp(self.sock))
        if acknowledgement != client_sequence or flags & TCP_ACK == 0 or payload:
            raise ValueError(
                f"unexpected final close ACK: ack={acknowledgement} "
                f"flags=0x{flags:x} payload={payload!r}"
            )
        return HttpResult(bytes(response), completed_ns - started, source_port)


class RawTcpPeer:
    """One persistent TCP byte stream on QEMU's raw Ethernet cable.

    It exists because QEMU's socket netdev exposes Ethernet frames, not a host
    TAP device or a host TCP port. The class is an operator-side cable adapter;
    no part of it runs in the guest or becomes an ambient guest service.
    """

    def __init__(
        self,
        sock: socket.socket,
        *,
        destination_port: int,
        source_port: int = 49152,
        initial_sequence: int = 1000,
    ):
        if not 0 < destination_port <= 0xFFFF:
            raise ValueError(f"invalid destination port {destination_port}")
        if not 0 < source_port <= 0xFFFF:
            raise ValueError(f"invalid source port {source_port}")
        self.sock = sock
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.destination_port = destination_port
        self.source_port = source_port
        self.client_sequence = initial_sequence
        self.server_sequence = 0
        self.connected = False
        self.closed = False
        self._resolved = False
        self._buffer = bytearray()

    def resolve(self) -> None:
        if self._resolved:
            return
        peer_send(self.sock, arp_request())
        arp = parse_arp_reply(recv_arp_reply(self.sock))
        expected = (1, 0x0800, 6, 4, 2, GUEST_MAC, GUEST_IP, HOST_MAC, HOST_IP)
        if arp != expected:
            raise ValueError(f"unexpected ARP fields: {arp!r}")
        self._resolved = True

    def connect(self) -> None:
        if self.connected:
            return
        if self.closed:
            raise ValueError("TCP peer is closed")
        self.resolve()
        peer_send(
            self.sock,
            tcp_frame(
                self.client_sequence,
                0,
                TCP_SYN,
                source_port=self.source_port,
                destination_port=self.destination_port,
            ),
        )
        sequence, acknowledgement, flags, payload = parse_tcp(recv_tcp(self.sock))
        expected_ack = self.client_sequence + 1
        if acknowledgement != expected_ack:
            raise ValueError(
                f"SYN-ACK acknowledged {acknowledgement}, expected {expected_ack}"
            )
        if flags & (TCP_SYN | TCP_ACK) != TCP_SYN | TCP_ACK or payload:
            raise ValueError(f"unexpected SYN-ACK: flags=0x{flags:x}, data={payload!r}")
        self.client_sequence = expected_ack
        self.server_sequence = sequence + 1
        peer_send(
            self.sock,
            tcp_frame(
                self.client_sequence,
                self.server_sequence,
                TCP_ACK,
                source_port=self.source_port,
                destination_port=self.destination_port,
            ),
        )
        self.connected = True

    def send(self, data: bytes) -> None:
        if not self.connected or self.closed:
            raise ValueError("TCP peer is not connected")
        for offset in range(0, len(data), 1024):
            chunk = data[offset : offset + 1024]
            peer_send(
                self.sock,
                tcp_frame(
                    self.client_sequence,
                    self.server_sequence,
                    TCP_PSH | TCP_ACK,
                    chunk,
                    source_port=self.source_port,
                    destination_port=self.destination_port,
                ),
            )
            self.client_sequence += len(chunk)

    def receive(self) -> bytes:
        """Receive one flow packet, acknowledge it, and return new payload."""
        if not self.connected or self.closed:
            raise ValueError("TCP peer is not connected")
        sequence, acknowledgement, flags, payload = parse_tcp(recv_tcp(self.sock))
        if acknowledgement > self.client_sequence:
            raise ValueError(
                f"server acknowledged unsent sequence {acknowledgement}, "
                f"client is at {self.client_sequence}"
            )

        fresh = payload
        if sequence < self.server_sequence:
            overlap = self.server_sequence - sequence
            fresh = payload[overlap:] if overlap < len(payload) else b""
        elif sequence != self.server_sequence:
            raise ValueError(
                f"server sequence {sequence}, expected {self.server_sequence}"
            )
        self.server_sequence += len(fresh)

        fin_sequence = sequence + len(payload)
        fresh_fin = bool(flags & TCP_FIN) and fin_sequence == self.server_sequence
        if fresh_fin:
            self.server_sequence += 1
            self.closed = True
        if payload or flags & TCP_FIN:
            peer_send(
                self.sock,
                tcp_frame(
                    self.client_sequence,
                    self.server_sequence,
                    TCP_ACK,
                    source_port=self.source_port,
                    destination_port=self.destination_port,
                ),
            )
        return fresh

    def recv_until(
        self,
        marker: bytes,
        *,
        timeout: float = 3.0,
        limit: int = 65536,
    ) -> bytes:
        """Return through `marker`, retaining any following bytes."""
        if not marker:
            raise ValueError("marker must not be empty")
        deadline = time.monotonic() + timeout
        previous_timeout = self.sock.gettimeout()
        try:
            while True:
                end = self._buffer.find(marker)
                if end >= 0:
                    end += len(marker)
                    result = bytes(self._buffer[:end])
                    del self._buffer[:end]
                    return result
                if len(self._buffer) > limit:
                    raise ValueError(
                        f"TCP stream exceeded {limit} bytes without {marker!r}"
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"TCP stream did not produce {marker!r}; "
                        f"received {bytes(self._buffer)!r}"
                    )
                self.sock.settimeout(remaining)
                try:
                    self._buffer += self.receive()
                except socket.timeout as exc:
                    raise TimeoutError(
                        f"TCP stream did not produce {marker!r}; "
                        f"received {bytes(self._buffer)!r}"
                    ) from exc
                if self.closed and marker not in self._buffer:
                    raise EOFError(
                        f"TCP stream closed before {marker!r}; "
                        f"received {bytes(self._buffer)!r}"
                    )
        finally:
            self.sock.settimeout(previous_timeout)


def _http_complete(response: bytes | bytearray) -> bool:
    marker = response.find(b"\r\n\r\n")
    if marker < 0:
        return False
    headers = bytes(response[:marker]).split(b"\r\n")
    content_length = None
    for header in headers[1:]:
        name, separator, value = header.partition(b":")
        if separator and name.lower() == b"content-length":
            try:
                content_length = int(value.strip())
            except ValueError as exc:
                raise ValueError(f"invalid Content-Length {value!r}") from exc
    if content_length is None:
        raise ValueError("HTTP response has no Content-Length")
    return len(response) >= marker + 4 + content_length
