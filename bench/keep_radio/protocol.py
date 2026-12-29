"""Transport a single outstanding portable folder frame over a signed trial."""

import struct
from dataclasses import dataclass

from bench.dev_cycle import controller, protocol
from bench.input_lab.wire import FRAME, check
from bench.input_radio.protocol import Monitor
from bench.portable_keep.service import HEADER, HELLO, MAX_TEXT, Frame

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
    state: str
    changed: bool
    data: bytes

    @classmethod
    def parse(cls, raw):
        check(len(raw) == FRAME, "Incomplete page")
        magic, turn, size, offset, received, state, flags = STATUS.unpack_from(raw)
        check(
            magic == b"KRP1"
            and flags < 4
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
            STATES[state],
            bool(flags & 2),
            raw[STATUS.size : STATUS.size + n],
        )


class Connection:
    """All per-connection frame assembly ends when the connection does."""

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
        body = bytearray()
        for offset in range(0, row.length, PAGE):
            if not service.current():
                return None
            page = await self.page(row.turn, offset, struct.pack("<Q", service.binding))
            check(
                (page.turn, page.length, page.received) == (row.turn, row.length, 0),
                "Request changed during transfer",
            )
            if page.offset == NONE:
                return None  # The owner refused this attachment.
            check(page.offset == offset, "Unexpected request offset")
            body.extend(page.data)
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
            check(page.offset == NONE, "Unexpected request data in receipt")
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
        reply = service.reply(request) if request else Frame(b"X", service.binding)
        return await self.answer(row, reply, service)
