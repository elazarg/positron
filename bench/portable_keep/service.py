"""One open Linux folder, one guest confirmation and at most one publication."""

import os
import secrets
import struct
from dataclasses import dataclass

HEADER = struct.Struct("<cBBHHQ")
MAX_TEXT = 4096


def exact(port, size):
    data = bytearray()
    while len(data) < size:
        part = port.recv(size - len(data))
        if not part:
            raise EOFError("Incomplete folder frame")
        data.extend(part)
    return bytes(data)


@dataclass(frozen=True)
class Frame:
    op: bytes
    binding: int
    revision: int = 1
    number: int = 0
    data: bytes = b""
    slot: int = 1

    def encode(self):
        if len(self.data) > MAX_TEXT:
            raise ValueError("Oversized revision")
        return (
            HEADER.pack(
                self.op,
                self.slot,
                self.revision,
                len(self.data),
                self.number,
                self.binding,
            )
            + self.data
        )

    @classmethod
    def receive(cls, port):
        op, slot, revision, size, number, binding = HEADER.unpack(
            exact(port, HEADER.size)
        )
        if size > MAX_TEXT:
            raise ValueError("Oversized revision")
        return cls(op, binding, revision, number, exact(port, size), slot)


HELLO = Frame(b"H", 0, 0, slot=0)
UNAVAILABLE = Frame(b"O", 0, 0, slot=0)


class Service:
    """Keep the descriptor live across socket changes. A fresh service gets a new ID."""

    # The serial preview treats all unavailable reads alike. Only the
    # authenticated radio trial can restart a lost transfer on this evidence.
    no_attempt = b"N"

    def __init__(self, folder):
        self.folder = folder
        self.binding = 1 + secrets.randbelow((1 << 64) - 1)
        self.queried = False
        self.attempted = False

    def current(self):
        try:
            return os.path.samestat(os.fstat(self.folder.fd), self.folder.path.stat())
        except OSError:
            return False

    def offer(self):
        if not self.current():
            return Frame(b"X", self.binding)
        # No write probe. The interactive preview uses a dedicated empty folder.
        try:
            occupied = bool(os.listdir(self.folder.fd))
        except OSError:
            return UNAVAILABLE
        return Frame(b"O", self.binding, int(occupied))

    def reply(self, request):
        if len(request.data) > MAX_TEXT:
            raise ValueError("Oversized revision")
        if request == HELLO:
            return self.offer()
        if (
            request.slot != 1
            or request.binding != self.binding
            or request.revision != 1
        ):
            return Frame(b"X", self.binding)
        if not self.current():
            return Frame(b"X", self.binding)
        if request.op == b"Q" and not request.number and not request.data:
            response = self.offer()
            self.queried = response == Frame(b"O", self.binding, 0)
            return response
        if request.op == b"W" and not request.number and request.data:
            if not self.queried or self.attempted:
                return Frame(b"X", self.binding)
            self.queried = False
            offer = self.offer()
            if offer.op != b"O" or offer == UNAVAILABLE:
                return offer
            if offer.revision:
                return Frame(b"X", self.binding)
            self.attempted = True
            try:
                self.folder.put(1, request.data)
            except OSError:
                # An exception can follow publication. Only readback can settle it.
                return UNAVAILABLE
            if not self.current():
                return Frame(b"X", self.binding)
            return Frame(b"A", self.binding)
        if request.op == b"R" and request.number and not request.data:
            if not self.attempted:
                self.queried = False
                return Frame(self.no_attempt, self.binding, number=request.number)
            try:
                data = self.folder.read(1)
            except (OSError, ValueError):
                return Frame(b"N", self.binding, number=request.number)
            if not self.current():
                return Frame(b"X", self.binding)
            if len(data) > MAX_TEXT:
                return Frame(b"N", self.binding, number=request.number)
            return Frame(b"D", self.binding, number=request.number, data=data)
        raise ValueError("Unexpected folder request")

    def exchange(self, port):
        request = Frame.receive(port)
        reply = self.reply(request)
        port.sendall(reply.encode())
        return request, reply
