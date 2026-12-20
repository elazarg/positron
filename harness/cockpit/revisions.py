"""Serve one attached store to the experimental x86 notebook.

Only an explicit Keep on the guest can offer a frozen revision. The service
has no editor controls. Losing the connection after a claim leaves the
owner asking for a read of exactly that slot, even if the file is missing.
"""

import asyncio
import secrets
import struct
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import Enum, IntEnum
from hashlib import sha256
from pathlib import Path

from harness.workspace import Store

OFFER = struct.Struct("<QI")
TICKET = struct.Struct("<QII")
STATUS = struct.Struct("<4sQ4I")
LIMIT = 112
LAST = 99_999_999


class ReportPages(Enum):
    """Choose from the confirmed notebook build before requesting a page.

    The companion already uses 24 and 25. Even a read can advance a
    device operation, so never probe the other pair to guess the version.
    """

    ORIGINAL = (24, 25)
    FOREGROUND = (11, 12)

    def __init__(self, request, payload):
        self.request = request
        self.payload = payload


class Step(IntEnum):
    WAIT = 0
    APPEND = 1
    CHECK = 2


class Phase(IntEnum):
    IDLE = 0
    WAITING = 1
    SENT = 2
    VERIFIED = 3
    CONFLICT = 4


@dataclass(frozen=True)
class Request:
    folder: int
    revision: int
    epoch: int
    step: Step
    phase: Phase

    @property
    def ticket(self):
        return TICKET.pack(self.folder, self.revision, self.epoch)


async def status(op, *, pages=ReportPages.ORIGINAL) -> Request:
    data = (await op.request(offset=pages.request)).data
    if len(data) != STATUS.size:
        raise ValueError("Expected a notebook report")
    tag, folder, revision, epoch, step, phase = STATUS.unpack(data)
    if (
        tag != b"REV1"
        or revision > LAST
        or (step and not (folder and revision))
        or (step == Step.APPEND and phase != Phase.WAITING)
        or (step == Step.CHECK and phase != Phase.SENT)
    ):
        raise ValueError("Inconsistent notebook report")
    return Request(folder, revision, epoch, Step(step), Phase(phase))


async def _storage(operation, *args):
    """Finish a running filesystem call before its owner may close the folder."""
    task = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Cancelling the await cannot stop the thread using the directory fd.
        await task
        raise


class RevisionPeer:
    """One attached store across disconnects. Serialize calls from the operator.

    Storage may block on sync. It runs off the Bluetooth event loop and
    must be usable from a worker thread, like the Linux folder.
    """

    def __init__(self, store: Store, *, pages=ReportPages.ORIGINAL):
        self._store = store
        self.pages = pages
        self.folder = secrets.randbelow(2**64 - 1) + 1

    @classmethod
    @contextmanager
    def for_folder(cls, path: Path, *, create=False, pages=ReportPages.ORIGINAL):
        """Opt in to restart with the same marked Linux folder.

        Only the first attachment should pass create=True. The public ID
        lets the notebook recognize the folder. It grants no permission.
        """
        from harness.worlds.native.folders import Destination

        with closing(Destination(path, create=create)) as store:
            peer = cls(store, pages=pages)
            digest = sha256(b"REV1\0" + store.expected.encode("ascii")).digest()
            peer.folder = int.from_bytes(digest[:8], "little") or 1
            yield peer

    async def _next(self):
        offer = await _storage(self._store.probe)
        if not offer.reopen or offer.objection(LIMIT) or not 0 <= offer.head < LAST:
            return 0  # Checks can continue with a read-only offer.
        return offer.head + 1

    async def status(self, op) -> Request:
        return await status(op, pages=self.pages)

    async def attach(self, op) -> Request:
        await op.request(12, 18, OFFER.pack(self.folder, await self._next()))
        return await self.status(op)

    async def resume(self, op) -> Request:
        """Rejoin a surviving owner. A claimed copy only needs a read."""
        pending = await self.status(op)
        if pending.folder != self.folder:
            raise ValueError("The folder attachment changed")
        if pending.phase == Phase.SENT:
            await op.request(12, 18, OFFER.pack(self.folder, 0))
            return await self.status(op)
        return await self.attach(op)

    async def serve(self, op, request: Request) -> Step:
        """Perform one selected step. The caller schedules the next observation."""
        if request.folder != self.folder:
            raise ValueError("The folder attachment changed")
        if request.step == Step.APPEND:
            if not request.revision or await self._next() != request.revision:
                return Step.WAIT
            payload = (await op.request(offset=self.pages.payload)).data
            if not 0 < len(payload) <= LIMIT:
                raise ValueError("Invalid frozen revision")
            # The owner checks the attachment, slot and decision epoch again.
            # Only a confirmed claim permits the single create-if-absent.
            await op.request(12, 19, request.ticket)
            await _storage(self._store.put, request.revision, payload)
        elif request.step == Step.CHECK:
            try:
                payload = await _storage(self._store.read, request.revision)
            except FileNotFoundError:
                return Step.WAIT
            if not 0 < len(payload) <= LIMIT:
                raise ValueError("Peer revision outside notebook bounds")
            await op.request(12, 20, request.ticket + payload)
        return request.step
