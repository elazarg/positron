"""Transport a single outstanding portable folder frame over a signed trial."""

import struct
from dataclasses import dataclass

from bench.dev_cycle import controller, protocol
from bench.input_lab.wire import FRAME, check, checksum
from bench.input_radio.protocol import Monitor
from bench.portable_keep.service import HEADER, HELLO, MAX_TEXT, UNAVAILABLE, Frame
from bench.portable_keep.service import Service as FolderService

REVISION = 0x84
COMMAND = struct.Struct("<II16s")
STATUS = struct.Struct("<4sI3HBB")
PAGE, BLOCK = FRAME - STATUS.size, 16
NONE, PUSH = 65535, 65536
STATES = (
    "idle",
    "selected",
    "queued",
    "sent",
    "reading",
    "uncertain",
    "different",
    "verified",
)


@dataclass(frozen=True)
class Page:
    turn: int
    length: int
    offset: int
    received: int
    prefix: int
    state: str
    changed: bool
    data: bytes

    @classmethod
    def parse(cls, raw):
        check(len(raw) == FRAME, "Incomplete page")
        magic, turn, size, offset, received, state, flags = STATUS.unpack_from(raw)
        prefix = 0
        if flags & 4:
            check(
                offset == NONE
                and state == STATES.index("sent")
                and 0 < received < size
                and received % PAGE == 0,
                "Invalid write cursor",
            )
            prefix, received = received, 0
        check(
            magic == b"KRP1"
            and flags < 8
            and state < len(STATES)
            and (size == 0 or (turn and HEADER.size <= size <= HEADER.size + MAX_TEXT))
            and (offset == NONE or (offset < size and offset % PAGE == 0))
            and (
                not received
                or (
                    size and received % BLOCK == 0 and received < HEADER.size + MAX_TEXT
                )
            ),
            "Invalid folder page",
        )
        n = 0 if offset == NONE else min(size - offset, PAGE)
        check(not any(raw[STATUS.size + n :]), "Nonzero padding")
        if flags & 1:
            # A local key can supersede an outstanding query.
            raise ConnectionError("Workspace refused this fragment")
        return cls(
            turn,
            size,
            offset,
            received,
            prefix,
            STATES[state],
            bool(flags & 2),
            raw[STATUS.size : STATUS.size + n],
        )


class Service(FolderService):
    """Only this live attachment can retain a prefix of the outgoing W."""

    pending = None
    no_attempt = b"U"

    def buffer(self, row):
        if not row.prefix:
            self.pending = None
            return bytearray()
        if self.pending is not None and self.queried and not self.attempted:
            turn, length, binding, data = self.pending
            if (turn, length, binding, len(data)) == (
                row.turn,
                row.length,
                self.binding,
                row.prefix,
            ):
                return data
        return None

    def respond(self, row, request):
        self.pending = None
        if request:
            return self.reply(request)
        if row.prefix and self.queried and self.current():
            # A gap abandons this frame. Only a numbered read of this
            # attachment can establish whether put ever started.
            return UNAVAILABLE
        return Frame(b"X", self.binding)


class Connection:
    """One authenticated connection. Storage authority lives in the service."""

    def __init__(self, monitor):
        self.monitor = monitor

    @classmethod
    async def open(cls, link, key, image):
        monitor = await Monitor.open(link, key)
        await protocol.identify(monitor, controller.expected(image))
        return cls(monitor)

    async def page(self, turn=0, position=1, data=b""):
        check(len(data) <= BLOCK, "Oversized reply block")
        return await self.monitor.exchange(
            REVISION, COMMAND.pack(turn, position, data), Page.parse
        )

    async def poll(self):
        row = await self.page()
        check(row.offset == NONE and not row.received, "Unexpected pending transfer")
        return row

    async def request(self, row, service):
        """Collect a whole request. Never deliver a prefix to the folder."""
        check(row.length and not row.received, "No pending request")
        body = service.buffer(row)
        if body is None:
            return None
        for offset in range(len(body), row.length, PAGE):
            if not service.current():
                return None
            claim = struct.pack("<Q", service.binding)
            if row.prefix and offset == row.prefix:
                claim += b"NEXT" + checksum(body)
            page = await self.page(row.turn, offset, claim)
            check(
                (page.turn, page.length, page.received) == (row.turn, row.length, 0),
                "Request changed during transfer",
            )
            if page.offset == NONE:
                return None  # The owner refused this attachment.
            check(page.offset == offset, "Unexpected request offset")
            body.extend(page.data)
            if len(body) < row.length:
                check(body[:1] == b"W" and page.state == "sent", "Unexpected prefix")
                service.pending = row.turn, row.length, service.binding, body
        service.pending = None
        op, slot, revision, size, number, binding = HEADER.unpack_from(body)
        data = bytes(body[HEADER.size :])
        request = Frame(op, binding, revision, number, data, slot)
        check(
            len(data) == size
            and (
                request == HELLO
                or (
                    binding == service.binding
                    and slot == revision == 1
                    and op in (b"Q", b"R", b"W")
                    and bool(number) == (op == b"R")
                    and bool(data) == (op == b"W")
                )
            ),
            "Unexpected folder request",
        )
        return request

    async def answer(self, row, reply, service):
        raw = reply.encode()
        for offset in range(0, len(raw), BLOCK):
            if reply.op != b"X" and not service.current():
                if offset:
                    raise ConnectionError("Attachment changed during reply")
                raw = Frame(b"X", service.binding).encode()
            page = await self.page(
                row.turn, PUSH + offset, raw[offset : offset + BLOCK]
            )
            check(
                page.offset == NONE and not page.prefix,
                "Unexpected request data in receipt",
            )
            if offset + BLOCK >= len(raw):
                check(
                    not page.received and (not page.length or page.turn > row.turn),
                    "Reply was not consumed",
                )
                return page
            check(
                (page.turn, page.length, page.received)
                == (row.turn, row.length, offset + BLOCK),
                "Unexpected reply cursor",
            )

    async def serve(self, service):
        row = await self.poll()
        if not row.length:
            return row
        request = await self.request(row, service)
        reply = service.respond(row, request)
        return await self.answer(row, reply, service)
