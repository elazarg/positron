"""The record store's media layout and wire framing, on the host side.

`workloads/record-store` is the guest program that owns the disk. This module
is the second, independent statement of the same two formats, used by test
equipment only: it creates a blank store (the guest never formats), reads an
image offline to count logical commits, and frames requests for the client.
Nothing here runs on the machine and nothing here touches a rig.

Media, 512-byte sectors, little-endian:

    sector 0            superblock
    sector 1 + 4*i      slot i: three sectors of record, one sector of commit

A slot is committed when its commit sector carries a valid commit that names
this store and sequence `i + 1`. A record without such a commit was never
acknowledged. Sequences are therefore slot numbers plus one, and the receipt's
"persistent sequence" is a position on the media.
"""

from __future__ import annotations

import hashlib
import os
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

SECTOR = 512
SLOT_SECTORS = 4
RECORD_SECTORS = 3
RECORD_BYTES = RECORD_SECTORS * SECTOR
MAX_PAYLOAD = 1024
MAX_SLOTS = 1024
ID_BYTES = 16
HEADER_BYTES = 96

SUPER_MAGIC = b"PXRSTOR1"
RECORD_MAGIC = b"PXRREC1\0"
COMMIT_MAGIC = b"PXRCMT1\0"
VERSION = 1

_SUPER = struct.Struct("<8sIIIIQ28x")  # + crc32
_ENTRY = struct.Struct("<8sQQ16sII32s")  # magic store seq id len reserved digest
RECEIPT = struct.Struct("<16sQQII32s")  # id seq store len flags digest
RECEIPT_BYTES = RECEIPT.size

# -- wire ---------------------------------------------------------------------

REQUEST_MAGIC = 0x3152_5850  # "PXR1"
REPLY_MAGIC = 0x3141_5850  # "PXA1"
FRAME_HEADER = struct.Struct("<IBBHQ")  # magic op status/flags body_len tag
MAX_BODY = ID_BYTES + MAX_PAYLOAD

OP_PUT, OP_GET, OP_STAT = 1, 2, 3

OK, DUPLICATE, CONFLICT, NOT_FOUND, FULL, NO_FLUSH, READ_ONLY, IN_DOUBT = range(8)
FAILED, UNCERTAIN, TOO_LARGE, BAD_CHECKSUM, BAD_REQUEST, IO_ERROR = range(8, 14)
QUARANTINED, NO_STORE = 14, 15

STATUS_NAMES = {
    OK: "ok", DUPLICATE: "duplicate", CONFLICT: "conflict", NOT_FOUND: "not-found",
    FULL: "full", NO_FLUSH: "no-flush", READ_ONLY: "read-only", IN_DOUBT: "in-doubt",
    FAILED: "failed", UNCERTAIN: "uncertain", TOO_LARGE: "too-large",
    BAD_CHECKSUM: "bad-checksum", BAD_REQUEST: "bad-request", IO_ERROR: "io-error",
    QUARANTINED: "quarantined", NO_STORE: "no-store",
}

# Store state flags reported by STAT.
STATE_QUARANTINED = 1
STATE_NO_STORE = 2
STATE_NO_FLUSH = 4
STATE_DEVICE_LOST = 8
STATE_DEVICE_RO = 16
STATE_IN_DOUBT = 32
STATE_NAMES = {
    STATE_QUARANTINED: "quarantined", STATE_NO_STORE: "no-store",
    STATE_NO_FLUSH: "no-flush", STATE_DEVICE_LOST: "device-lost",
    STATE_DEVICE_RO: "device-read-only", STATE_IN_DOUBT: "in-doubt",
}
STAT = struct.Struct("<QQIIIIIIIIQ")
STAT_FIELDS = ("store_id", "boot_id", "state", "features", "slot_count", "tail",
               "committed", "anomalies", "in_doubt", "max_payload", "capacity_sectors")
VIRTIO_BLK_F_RO = 1 << 5
VIRTIO_BLK_F_FLUSH = 1 << 9


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFF_FFFF


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def state_names(state: int) -> list[str]:
    return [name for bit, name in STATE_NAMES.items() if state & bit]


# -- frames ---------------------------------------------------------------------


def frame(magic: int, op: int, status: int, tag: int, body: bytes = b"") -> bytes:
    if len(body) > 0xFFFF:
        raise ValueError("a frame body is at most 65535 bytes")
    head = FRAME_HEADER.pack(magic, op, status, len(body), tag) + body
    return head + struct.pack("<I", crc32(head))


def request(op: int, tag: int, body: bytes = b"") -> bytes:
    return frame(REQUEST_MAGIC, op, 0, tag, body)


def reply(op: int, status: int, tag: int, body: bytes = b"") -> bytes:
    return frame(REPLY_MAGIC, op, status, tag, body)


@dataclass(frozen=True)
class Frame:
    op: int
    status: int
    tag: int
    body: bytes


class FrameError(ValueError):
    """The byte stream is not the protocol; nothing after it can be trusted."""


class FrameReader:
    """Reassemble frames from a byte stream cut at arbitrary places."""

    def __init__(self, magic: int = REPLY_MAGIC, max_body: int = 0xFFFF):
        self.magic = magic
        self.max_body = max_body
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buffer += data
        frames = []
        while len(self._buffer) >= FRAME_HEADER.size:
            magic, op, status, length, tag = FRAME_HEADER.unpack_from(self._buffer)
            if magic != self.magic:
                raise FrameError(f"bad frame magic 0x{magic:08x}")
            if length > self.max_body:
                raise FrameError(f"frame body of {length} bytes exceeds {self.max_body}")
            total = FRAME_HEADER.size + length + 4
            if len(self._buffer) < total:
                break
            covered = bytes(self._buffer[: total - 4])
            (check,) = struct.unpack_from("<I", self._buffer, total - 4)
            if check != crc32(covered):
                raise FrameError("frame checksum mismatch")
            frames.append(Frame(op, status, tag, covered[FRAME_HEADER.size:]))
            del self._buffer[:total]
        return frames

    @property
    def pending(self) -> int:
        return len(self._buffer)


# -- receipts -------------------------------------------------------------------


@dataclass(frozen=True)
class Receipt:
    id: bytes
    seq: int
    store_id: int
    length: int
    digest: bytes

    def pack(self) -> bytes:
        return RECEIPT.pack(self.id, self.seq, self.store_id, self.length, 0, self.digest)

    @classmethod
    def unpack(cls, data: bytes) -> "Receipt":
        if len(data) != RECEIPT_BYTES:
            raise ValueError(f"a receipt is {RECEIPT_BYTES} bytes, not {len(data)}")
        ident, seq, store, length, _flags, digest = RECEIPT.unpack(data)
        return cls(ident, seq, store, length, digest)

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id.hex(), "seq": self.seq, "store_id": f"{self.store_id:016x}",
                "len": self.length, "sha256": self.digest.hex()}


def unpack_stat(body: bytes) -> dict[str, Any]:
    if len(body) != STAT.size:
        raise ValueError(f"a status body is {STAT.size} bytes, not {len(body)}")
    stat = dict(zip(STAT_FIELDS, STAT.unpack(body), strict=True))
    stat["store_id"] = f"{stat['store_id']:016x}"
    stat["boot_id"] = f"{stat['boot_id']:016x}"
    stat["state_names"] = state_names(stat["state"])
    stat["flush_negotiated"] = bool(stat["features"] & VIRTIO_BLK_F_FLUSH)
    return stat


# -- media ----------------------------------------------------------------------


def slot_sector(slot: int) -> int:
    return 1 + SLOT_SECTORS * slot


def commit_sector(slot: int) -> int:
    return slot_sector(slot) + RECORD_SECTORS


def image_bytes(slot_count: int) -> int:
    return (1 + SLOT_SECTORS * slot_count) * SECTOR


def superblock(slot_count: int, store_id: int) -> bytes:
    if not 0 < slot_count <= MAX_SLOTS:
        raise ValueError(f"slot count must be 1..{MAX_SLOTS}")
    if not 0 < store_id < 1 << 64:
        raise ValueError("store id must be a nonzero 64-bit value")
    head = _SUPER.pack(SUPER_MAGIC, VERSION, SLOT_SECTORS, MAX_PAYLOAD, slot_count, store_id)
    return (head + struct.pack("<I", crc32(head))).ljust(SECTOR, b"\0")


def parse_superblock(sector: bytes) -> dict[str, int] | None:
    """The store this sector declares, or None when it declares none."""
    head = sector[: _SUPER.size]
    if len(sector) < _SUPER.size + 4:
        return None
    magic, version, slot_sectors, max_payload, slot_count, store_id = _SUPER.unpack(head)
    (check,) = struct.unpack_from("<I", sector, _SUPER.size)
    if (magic != SUPER_MAGIC or check != crc32(head) or version != VERSION
            or slot_sectors != SLOT_SECTORS or max_payload != MAX_PAYLOAD
            or not 0 < slot_count <= MAX_SLOTS or store_id == 0):
        return None
    return {"slot_count": slot_count, "store_id": store_id}


def mkfs(path: str | os.PathLike, slot_count: int, store_id: int | None = None) -> int:
    """Create a blank store. Refuses to replace a file: formatting is explicit."""
    store_id = store_id or int.from_bytes(os.urandom(8), "little") | 1
    image = superblock(slot_count, store_id) + bytes(image_bytes(slot_count) - SECTOR)
    with open(path, "xb") as handle:
        handle.write(image)
        handle.flush()
        os.fsync(handle.fileno())
    return store_id


def _entry(magic: bytes, store_id: int, seq: int, ident: bytes, length: int,
           digest: bytes, tail: bytes) -> bytes:
    head = _ENTRY.pack(magic, store_id, seq, ident, length, 0, digest) + tail
    assert len(head) == HEADER_BYTES - 4
    return head + struct.pack("<I", crc32(head))


def record_area(store_id: int, seq: int, ident: bytes, payload: bytes) -> bytes:
    if len(ident) != ID_BYTES or len(payload) > MAX_PAYLOAD:
        raise ValueError("bad id or payload size")
    header = _entry(RECORD_MAGIC, store_id, seq, ident, len(payload), sha256(payload), bytes(12))
    return (header + payload).ljust(RECORD_BYTES, b"\0")


def commit_block(store_id: int, seq: int, ident: bytes, payload: bytes) -> bytes:
    record_crc = record_area(store_id, seq, ident, payload)[HEADER_BYTES - 4:HEADER_BYTES]
    block = _entry(COMMIT_MAGIC, store_id, seq, ident, len(payload), sha256(payload),
                   record_crc + bytes(8))
    return block.ljust(SECTOR, b"\0")


def _parse_entry(data: bytes, magic: bytes) -> dict[str, Any] | None:
    head = data[: HEADER_BYTES - 4]
    if len(data) < HEADER_BYTES or data[:8] != magic:
        return None
    if struct.unpack_from("<I", data, HEADER_BYTES - 4)[0] != crc32(head):
        return None
    _magic, store_id, seq, ident, length, _reserved, digest = _ENTRY.unpack_from(head)
    return {"store_id": store_id, "seq": seq, "id": ident, "len": length,
            "digest": digest, "tail": head[_ENTRY.size:],
            "crc": data[HEADER_BYTES - 4:HEADER_BYTES]}


@dataclass
class Scan:
    """What an image holds, read without the guest."""

    store: dict[str, int] | None
    #: slot -> {"id", "len", "digest", "seq"} for each valid commit with a valid record
    commits: dict[int, dict[str, Any]] = field(default_factory=dict)
    #: (slot, kind): hole, misplaced, corrupt-record, duplicate-id
    anomalies: list[tuple[int, str]] = field(default_factory=list)
    #: ids named by a commit whose history cannot be trusted
    quarantined_ids: set[bytes] = field(default_factory=set)
    tail: int = 0

    @property
    def state(self) -> int:
        if self.store is None:
            return STATE_NO_STORE
        return STATE_QUARANTINED if self.anomalies else 0

    def by_id(self) -> dict[bytes, list[int]]:
        found: dict[bytes, list[int]] = {}
        for slot, commit in sorted(self.commits.items()):
            found.setdefault(commit["id"], []).append(slot)
        return found

    def payload(self, image: bytes, slot: int) -> bytes:
        start = slot_sector(slot) * SECTOR + HEADER_BYTES
        return image[start:start + self.commits[slot]["len"]]

    def summary(self) -> dict[str, Any]:
        """The scan as plain data, for the evaluator."""
        return {
            "store_id": None if self.store is None else f"{self.store['store_id']:016x}",
            "slot_count": None if self.store is None else self.store["slot_count"],
            "tail": self.tail,
            "commits": [
                {"slot": slot, "seq": commit["seq"], "id": commit["id"].hex(),
                 "len": commit["len"], "sha256": commit["digest"].hex()}
                for slot, commit in sorted(self.commits.items())
            ],
            "anomalies": [[slot, kind] for slot, kind in self.anomalies],
            "quarantined_ids": sorted(ident.hex() for ident in self.quarantined_ids),
        }


def scan(image: bytes) -> Scan:
    """Classify every slot of an image the way recovery must.

    The rules, which `workloads/record-store` implements in Rust:

    * a commit counts only when its checksum holds and it names this store;
      a commit for another store is as good as blank;
    * a commit that names this store with the wrong sequence is `misplaced`;
    * a commit whose record does not validate is `corrupt-record`;
    * an uncommitted slot below a later commit is a `hole`;
    * an id committed twice is `duplicate-id`.

    Any anomaly makes the store read-only. Nothing is repaired here or there.
    """
    store = parse_superblock(image[:SECTOR])
    result = Scan(store)
    if store is None:
        return result
    slots = min(store["slot_count"], (len(image) // SECTOR - 1) // SLOT_SECTORS)
    last_used = -1
    empty: list[int] = []
    for slot in range(slots):
        at = commit_sector(slot) * SECTOR
        commit = _parse_entry(image[at:at + SECTOR], COMMIT_MAGIC)
        if commit is None or commit["store_id"] != store["store_id"]:
            empty.append(slot)
            continue
        last_used = slot
        if commit["seq"] != slot + 1:
            result.anomalies.append((slot, "misplaced"))
            continue
        start = slot_sector(slot) * SECTOR
        area = image[start:start + RECORD_BYTES]
        record = _parse_entry(area, RECORD_MAGIC)
        valid = (
            record is not None
            and all(record[key] == commit[key] for key in ("store_id", "seq", "id", "len", "digest"))
            and record["crc"] == commit["tail"][:4]
            and commit["len"] <= MAX_PAYLOAD
            and sha256(area[HEADER_BYTES:HEADER_BYTES + commit["len"]]) == commit["digest"]
        )
        if not valid:
            result.anomalies.append((slot, "corrupt-record"))
            result.quarantined_ids.add(commit["id"])
            continue
        result.commits[slot] = {key: commit[key] for key in ("id", "len", "digest", "seq")}
    result.anomalies += [(slot, "hole") for slot in empty if slot < last_used]
    for ident, where in result.by_id().items():
        if len(where) > 1:
            result.anomalies += [(slot, "duplicate-id") for slot in where]
            result.quarantined_ids.add(ident)
    result.anomalies.sort()
    result.tail = last_used + 1
    return result
