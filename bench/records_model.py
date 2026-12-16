"""A host model of the record service, for tests that need no machine.

`workloads/record-store` is the service. This is the same decision table in
Python over a `FaultDisk`, so the client, the evaluator and the cut cases can
be exercised in milliseconds, and so a difference between the two is a finding.
It is not evidence about the guest: only a live run is.
"""

from __future__ import annotations

from typing import Callable

from harness.devices import record_format as rf
from harness.devices.faultdisk import DiskError, FaultDisk


class Service:
    """One boot of the service over one disk."""

    def __init__(self, disk: FaultDisk, emit: Callable[[bytes], None], *,
                 boot_id: int = 1, flush_offered: bool = True, read_only: bool = False,
                 early_ack: bool = False):
        self.disk, self.emit, self.boot_id = disk, emit, boot_id
        self.early_ack = early_ack
        self.features = (rf.VIRTIO_BLK_F_FLUSH if flush_offered else 0) | (
            rf.VIRTIO_BLK_F_RO if read_only else 0)
        self.state = 0 if flush_offered else rf.STATE_NO_FLUSH
        if read_only:
            self.state |= rf.STATE_DEVICE_RO
        self.index: dict[bytes, dict] = {}
        self.quarantined: set[bytes] = set()
        self.pending: dict | None = None
        self.store_id = self.slot_count = self.tail = self.anomalies = 0
        self._stream = bytearray()
        self._skip = 0
        self._recover()

    # -- recovery -----------------------------------------------------------

    def _recover(self) -> None:
        try:
            found = rf.scan(self.disk.read(0, self.disk.size))
        except DiskError:
            self.state |= rf.STATE_DEVICE_LOST
            return
        if found.store is None:
            self.state |= rf.STATE_NO_STORE
            return
        self.store_id = found.store["store_id"]
        self.slot_count = found.store["slot_count"]
        self.tail = found.tail
        self.anomalies = len(found.anomalies)
        self.quarantined = set(found.quarantined_ids)
        if found.anomalies:
            self.state |= rf.STATE_QUARANTINED
        for slot, commit in found.commits.items():
            if commit["id"] not in self.quarantined:
                self.index[commit["id"]] = {"slot": slot, **commit}

    # -- stream -------------------------------------------------------------

    def feed(self, data: bytes) -> None:
        """Bytes as they arrive, in whatever pieces the transport made."""
        self._stream += data
        while True:
            if self._skip:
                drop = min(self._skip, len(self._stream))
                del self._stream[:drop]
                self._skip -= drop
                if self._skip:
                    return
            if len(self._stream) < rf.FRAME_HEADER.size:
                return
            magic, op, _flags, length, tag = rf.FRAME_HEADER.unpack_from(self._stream)
            if magic != rf.REQUEST_MAGIC:
                del self._stream[:1]
                continue
            if length > rf.MAX_BODY:
                del self._stream[:rf.FRAME_HEADER.size]
                self._skip = length + 4
                self.emit(rf.reply(op, rf.TOO_LARGE, tag))
                continue
            total = rf.FRAME_HEADER.size + length + 4
            if len(self._stream) < total:
                return
            raw = bytes(self._stream[:total])
            del self._stream[:total]
            if int.from_bytes(raw[-4:], "little") != rf.crc32(raw[:-4]):
                self.emit(rf.reply(op, rf.BAD_CHECKSUM, tag))
                continue
            self.handle(op, tag, raw[rf.FRAME_HEADER.size:-4])

    def handle(self, op: int, tag: int, body: bytes) -> None:
        if op == rf.OP_STAT and not body:
            self.emit(rf.reply(op, rf.OK, tag, rf.STAT.pack(
                self.store_id, self.boot_id,
                self.state | (rf.STATE_IN_DOUBT if self.pending else 0), self.features,
                self.slot_count, self.tail, len(self.index), self.anomalies,
                1 if self.pending else 0, rf.MAX_PAYLOAD, self.disk.size // rf.SECTOR)))
        elif op == rf.OP_GET and len(body) == rf.ID_BYTES:
            self._get(tag, body)
        elif op == rf.OP_PUT and len(body) >= rf.ID_BYTES:
            self._put(tag, body[:rf.ID_BYTES], body[rf.ID_BYTES:])
        else:
            self.emit(rf.reply(op, rf.BAD_REQUEST, tag))

    # -- requests -----------------------------------------------------------

    def _receipt(self, entry: dict) -> bytes:
        return rf.Receipt(entry["id"], entry["seq"], self.store_id, entry["len"],
                          entry["digest"]).pack()

    def _get(self, tag: int, ident: bytes) -> None:
        def answer(status: int, body: bytes = b"") -> None:
            self.emit(rf.reply(rf.OP_GET, status, tag, body))

        if self.state & rf.STATE_NO_STORE:
            return answer(rf.NO_STORE)
        if ident in self.quarantined:
            return answer(rf.QUARANTINED)
        if self.pending and self.pending["id"] == ident:
            return answer(rf.UNCERTAIN)
        entry = self.index.get(ident)
        if entry is None:
            # Absence can be asserted only of a store that was read and found
            # whole. A damaged history may have lost the commit for this id.
            if self.state & rf.STATE_DEVICE_LOST:
                return answer(rf.IO_ERROR)
            return answer(rf.QUARANTINED if self.state & rf.STATE_QUARANTINED else rf.NOT_FOUND)
        try:
            area = self.disk.read(rf.slot_sector(entry["slot"]) * rf.SECTOR, rf.RECORD_BYTES)
        except DiskError:
            return answer(rf.IO_ERROR)
        payload = area[rf.HEADER_BYTES:rf.HEADER_BYTES + entry["len"]]
        expected = rf.record_area(self.store_id, entry["seq"], ident, payload)
        if area[:rf.HEADER_BYTES] != expected[:rf.HEADER_BYTES] or rf.sha256(payload) != entry["digest"]:
            # The bytes under a valid commit changed after recovery read them.
            del self.index[ident]
            self.quarantined.add(ident)
            self.anomalies += 1
            self.state |= rf.STATE_QUARANTINED
            return answer(rf.QUARANTINED)
        answer(rf.OK, self._receipt(entry) + payload)

    def _put(self, tag: int, ident: bytes, payload: bytes) -> None:
        def answer(status: int, body: bytes = b"") -> None:
            self.emit(rf.reply(rf.OP_PUT, status, tag, body))

        if self.state & rf.STATE_NO_STORE:
            return answer(rf.NO_STORE)
        digest = rf.sha256(payload)
        for attempt in range(2):
            if ident in self.quarantined:
                return answer(rf.QUARANTINED)
            entry = self.index.get(ident)
            if entry is not None:
                same = entry["digest"] == digest and entry["len"] == len(payload)
                return answer(rf.DUPLICATE if same else rf.CONFLICT, self._receipt(entry))
            if self.state & rf.STATE_DEVICE_LOST:
                return answer(rf.IO_ERROR)
            if self.state & (rf.STATE_QUARANTINED | rf.STATE_DEVICE_RO):
                return answer(rf.READ_ONLY)
            if self.state & rf.STATE_NO_FLUSH:
                return answer(rf.NO_FLUSH)
            if self.pending is None:
                break
            # One bounded attempt to settle the write that is in doubt, then
            # look the id up again: it may be the very record just settled.
            if attempt or self._commit(self.pending, None, settling=True) != rf.OK:
                return answer(rf.UNCERTAIN if self.pending["id"] == ident else rf.IN_DOUBT)
        if self.tail >= self.slot_count:
            return answer(rf.FULL)
        entry = {"slot": self.tail, "seq": self.tail + 1, "id": ident,
                 "len": len(payload), "digest": digest, "payload": payload}
        status = self._commit(entry, answer if self.early_ack else None)
        if status == rf.OK:
            if not self.early_ack:
                answer(rf.OK, self._receipt(entry))
        elif not (self.early_ack and status == rf.UNCERTAIN and entry.get("acked")):
            answer(status)

    def _commit(self, entry: dict, early_answer, settling: bool = False) -> int:
        """Record, flush, commit marker, flush. Returns OK, FAILED or UNCERTAIN.

        FAILED means no commit marker was ever issued for this slot, so the
        record cannot appear committed. From the commit marker on, a failure
        leaves the outcome unknown and the record is kept in doubt. Settling
        a record already in doubt can therefore never end in FAILED.
        """
        record = rf.record_area(self.store_id, entry["seq"], entry["id"], entry["payload"])
        marker = rf.commit_block(self.store_id, entry["seq"], entry["id"], entry["payload"])
        try:
            self.disk.write(rf.slot_sector(entry["slot"]) * rf.SECTOR, record)
            self.disk.flush()
        except DiskError:
            return rf.UNCERTAIN if settling else rf.FAILED
        try:
            self.disk.write(rf.commit_sector(entry["slot"]) * rf.SECTOR, marker)
            if early_answer is not None:
                # The defect under test: the receipt leaves before the flush.
                entry["acked"] = True
                early_answer(rf.OK, self._receipt(entry))
            self.disk.flush()
        except DiskError:
            self.pending = entry
            return rf.UNCERTAIN
        self.pending = None
        self.index[entry["id"]] = {key: entry[key] for key in ("slot", "seq", "id", "len", "digest")}
        self.tail = entry["slot"] + 1
        return rf.OK
