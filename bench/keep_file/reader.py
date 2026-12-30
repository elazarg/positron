"""Recover a notebook from a cold byte string without executing the EFI image."""

from dataclasses import dataclass
from hashlib import sha256

from bench.keep_media.witness import (
    BLOCK,
    FIRST,
    LENGTH,
    REVISION,
    SECOND,
    SLOT,
    check,
    put,
)

from .build import empty


@dataclass(frozen=True)
class Record:
    generation: int
    writer: str
    confirmed: str
    draft: str
    cursor: int


@dataclass(frozen=True)
class Recovery:
    checkpoint: Record | None
    revision: str
    fallback: bool = False

    @property
    def complete(self):
        return self.revision == "match" and not self.fallback


def decode(data, sector, identity):
    body = data[:-32]
    if len(data) != LENGTH or sha256(body).digest() != data[-32:]:
        return None
    owner, slot, seq, rev, size, n, cursor, boot, snapshot, draft = SLOT.unpack(body)
    if not (
        owner == identity
        and sector == slot
        and seq
        and (seq == 1 and not n if sector == REVISION else seq % 2 == (sector == FIRST))
        and rev == 1
        and 0 < size <= len(snapshot)
        and cursor <= n <= len(draft)
        and boot
        and not any(body[-432:])
    ):
        return None
    for text, length in ((snapshot, size), (draft, n)):
        if any(text[length:]) or any(
            c != 10 and not 32 <= c < 127 for c in text[:length]
        ):
            return None
    return Record(
        seq, f"{boot:016X}", snapshot[:size].decode(), draft[:n].decode(), cursor
    )


def lone_revision(data, identity, binding):
    """Text only. Both checkpoints must be blank and every other byte accounted for."""
    raw = data[REVISION * BLOCK : REVISION * BLOCK + LENGTH]
    if data != put(empty(identity, binding), REVISION, raw):
        return None
    return decode(raw, REVISION, identity)


def recover(data, identity, binding):
    expected = empty(identity, binding)
    check(len(data) == len(expected), "Wrong notebook size")
    slots = {}
    for sector in FIRST, SECOND, REVISION:
        start = sector * BLOCK
        raw = data[start : start + LENGTH]
        expected = put(expected, sector, raw)
        if any(raw):
            slots[sector] = decode(raw, sector, identity)
    check(data == expected, "Wrong notebook markers or non-zero reserved bytes")
    if not slots:
        return Recovery(None, "empty")
    history = [slots[s] for s in (FIRST, SECOND) if slots.get(s)]
    check(history, "No complete checkpoint")
    latest = max(history, key=lambda r: r.generation)
    if len(history) == 2:
        a, b = history
        check(
            a.confirmed == b.confirmed and abs(a.generation - b.generation) == 1,
            "Conflicting checkpoints",
        )
    fallback = len(history) == 1 and (latest.generation != 1 or SECOND in slots)
    if REVISION not in slots:
        status = "missing"
    elif not slots[REVISION]:
        status = "damaged"
    elif slots[REVISION].confirmed != latest.confirmed:
        status = "conflict"
    else:
        status = "match"
    return Recovery(latest, status, fallback)
