"""Frame codec for the POSITRON port.

Two layers, deliberately separate:

* `encode_frame` / `FrameDecoder` — the 20-byte header, CRC and resynchronisation.
* `encode_*` / `decode_*` — the per-verb bodies described by `schema.CMD_BODY`
  and friends.

The decoder is a *streaming resynchronising* state machine because the real
transport is a raw 16550: bytes may be lost or the mind may attach mid-stream.
It never raises on garbage; it drops bytes until a header with a valid CRC
appears, counting what it dropped so the harness can notice a sick wire.
"""

from __future__ import annotations

import binascii
import struct
from dataclasses import dataclass, field
from typing import Iterator

from . import schema
from .schema import (
    HEADER_LEN,
    MAGIC,
    MAX_BODY,
    PROTO_VERSION,
    SNAPSHOT_CSRS,
    SNAPSHOT_LEN,
    Event,
    Kind,
    Nak,
    RouteKind,
    Verb,
)

_HDR = struct.Struct("<4sBBHIII")
assert _HDR.size == HEADER_LEN


class ProtocolError(Exception):
    """A frame was structurally well-formed but semantically impossible."""


def _malformed(what: str, body: bytes, exc: Exception) -> ProtocolError:
    """A body of the wrong shape, named for what it was supposed to be.

    The frame around it had a valid CRC, so this is not line noise: the sender
    built a body this side cannot read. That is a protocol fault, and it must
    not surface as a bare `struct.error`, which no caller classifies and which
    the transcript would record as an anonymous harness exception.
    """
    return ProtocolError(f"malformed {what}: a {len(body)}-byte body ({exc})")


# --------------------------------------------------------------------------
# Framing
# --------------------------------------------------------------------------


def crc32(data: bytes | bytearray) -> int:
    return binascii.crc32(data) & 0xFFFF_FFFF


def encode_frame(kind: Kind, op: int, tag: int, body: bytes = b"") -> bytes:
    if len(body) > MAX_BODY:
        raise ProtocolError(f"body of {len(body)} exceeds MAX_BODY={MAX_BODY}")
    covered = struct.pack("<BBHII", PROTO_VERSION, int(kind), int(op), tag, len(body)) + body
    return MAGIC + covered[:12] + struct.pack("<I", crc32(covered)) + body


@dataclass(frozen=True)
class Frame:
    kind: Kind
    op: int
    tag: int
    body: bytes

    @property
    def name(self) -> str:
        if self.kind is Kind.EVENT:
            return schema.event_name(self.op)
        if self.kind is Kind.NAK:
            try:
                return f"nak:{Nak(self.op).name.lower()}"
            except ValueError:
                return f"nak:0x{self.op:02x}"
        return schema.verb_name(self.op)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Frame({self.kind.name}, {self.name}, tag={self.tag}, blen={len(self.body)})"


@dataclass
class FrameDecoder:
    """Feed it bytes, get frames.  Tolerates loss and mid-stream attach."""

    buf: bytearray = field(default_factory=bytearray)
    dropped: int = 0
    bad_crc: int = 0
    torn: int = 0

    def feed(self, data: bytes) -> list[Frame]:
        self.buf += data
        return list(self._drain())

    def recover(self) -> list[Frame]:
        """After a frame deadline, look past a stalled, incomplete body.

        A payload may itself contain entire frames, so ordinary fragmented
        reads must always give the outer frame first chance. Even on expiry
        keep the partial data unless a complete later frame checks out.
        """
        pos = self.buf.find(MAGIC, 1)
        while 0 < pos <= len(self.buf) - HEADER_LEN:
            _, ver, kind, _, _, blen, crc = _HDR.unpack_from(self.buf, pos)
            end = pos + HEADER_LEN + blen
            if (ver == PROTO_VERSION and kind in _KINDS and blen <= MAX_BODY
                    and end <= len(self.buf)
                    and crc32(self.buf[pos + 4:pos + 16] + self.buf[pos + HEADER_LEN:end]) == crc):
                self.dropped += pos
                self.torn += 1
                del self.buf[:pos]
                return list(self._drain())
            pos = self.buf.find(MAGIC, pos + 1)
        return []

    def _drain(self) -> Iterator[Frame]:
        while True:
            start = self.buf.find(MAGIC)
            if start < 0:
                # Keep the last 3 bytes: a magic may straddle the boundary.
                keep = min(len(self.buf), len(MAGIC) - 1)
                self.dropped += len(self.buf) - keep
                del self.buf[: len(self.buf) - keep]
                return
            if start:
                self.dropped += start
                del self.buf[:start]
            if len(self.buf) < HEADER_LEN:
                return
            _, ver, kind, op, tag, blen, crc = _HDR.unpack_from(self.buf, 0)
            if ver != PROTO_VERSION or blen > MAX_BODY or kind not in _KINDS:
                # Not a frame after all; skip this magic and hunt again.
                self.dropped += 1
                del self.buf[:1]
                continue
            if len(self.buf) < HEADER_LEN + blen:
                return
            body = bytes(self.buf[HEADER_LEN : HEADER_LEN + blen])
            covered = struct.pack("<BBHII", ver, kind, op, tag, blen) + body
            if crc32(covered) != crc:
                self.bad_crc += 1
                self.dropped += 1
                del self.buf[:1]
                continue
            del self.buf[: HEADER_LEN + blen]
            yield Frame(Kind(kind), op, tag, body)


_KINDS = frozenset(int(k) for k in Kind)


# --------------------------------------------------------------------------
# Register-file snapshots
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Snapshot:
    """A parked or frozen hart's state, exactly as the wire carries it."""

    x: tuple[int, ...]  # 32 entries; x[0] is always 0
    pc: int
    priv: int
    csrs: dict[str, int]

    def __post_init__(self) -> None:
        if len(self.x) != 32:
            raise ProtocolError(f"snapshot needs 32 x-registers, got {len(self.x)}")

    @classmethod
    def zero(cls) -> "Snapshot":
        return cls(tuple([0] * 32), 0, int(schema.Priv.M), {n: 0 for n in SNAPSHOT_CSRS})

    def named(self, name: str) -> int:
        if name == "pc":
            return self.pc
        if name == "priv":
            return self.priv
        if name in schema.XREGS:
            return self.x[schema.XREGS.index(name)]
        if name in self.csrs:
            return self.csrs[name]
        raise KeyError(name)

    def to_json(self) -> dict:
        return {
            "x": list(self.x),
            "pc": self.pc,
            "priv": self.priv,
            "csrs": dict(self.csrs),
        }

    @classmethod
    def from_json(cls, d: dict) -> "Snapshot":
        return cls(tuple(d["x"]), d["pc"], d["priv"], dict(d.get("csrs", {})))


def encode_snapshot(s: Snapshot) -> bytes:
    words = list(s.x) + [s.pc, s.priv] + [s.csrs.get(n, 0) for n in SNAPSHOT_CSRS]
    return struct.pack(f"<{len(words)}Q", *words)


def decode_snapshot(b: bytes, off: int = 0) -> Snapshot:
    if len(b) - off < SNAPSHOT_LEN:
        raise ProtocolError("short snapshot")
    words = struct.unpack_from(f"<{schema.SNAPSHOT_WORDS}Q", b, off)
    return Snapshot(
        x=tuple(words[:32]),
        pc=words[32],
        priv=words[33],
        csrs=dict(zip(SNAPSHOT_CSRS, words[34:])),
    )


# --------------------------------------------------------------------------
# Command bodies (mind -> gate)
# --------------------------------------------------------------------------


def encode_cmd(verb: Verb, **kw) -> bytes:
    if verb is Verb.PEEK:
        return struct.pack("<QI", kw["addr"], kw["length"])
    if verb is Verb.POKE:
        data: bytes = kw["data"]
        return struct.pack("<QI", kw["addr"], len(data)) + data
    if verb in (Verb.REGS, Verb.PARK):
        return struct.pack("<I", kw["hart"])
    if verb is Verb.RUN:
        sets = list(kw["sets"])  # sequence of (reg_id, value)
        out = struct.pack("<IBBH", kw["hart"], int(kw["priv"]), 0, len(sets))
        for reg, val in sets:
            out += struct.pack("<HHIQ", int(reg), 0, 0, val & 0xFFFF_FFFF_FFFF_FFFF)
        return out
    if verb is Verb.ROUTE:
        return struct.pack("<HBBQ", kw["vec"], int(kw["kind"]), int(kw.get("priv", 0)),
                           kw.get("pc", 0))
    if verb is Verb.TICK:
        return struct.pack("<I", kw["period_us"])
    if verb is Verb.SYSREG:
        return struct.pack("<IHBBQ", kw.get("hart", 0), kw["csr"],
                           1 if kw["rw"] == "w" else 0, 0,
                           kw.get("value", 0) or 0)
    if verb is Verb.PREPARE:
        if kw.get("constructor") is None:
            return b""
        return struct.pack("<II", kw["constructor"], kw["lifetime_us"])
    if verb is Verb.ACTIVATE:
        return struct.pack("<Q", kw["capability"]) + bytes(kw["descriptor"])
    if verb in (Verb.ACK, Verb.FINALIZE):
        return struct.pack("<Q", kw["generation"])
    raise ProtocolError(f"unknown verb {verb!r}")


def decode_cmd(verb: Verb, body: bytes) -> dict:
    try:
        return _decode_cmd(verb, body)
    except struct.error as exc:
        raise _malformed(f"{verb.name.lower()} command", body, exc) from exc


def _decode_cmd(verb: Verb, body: bytes) -> dict:
    if verb is Verb.PEEK:
        addr, length = struct.unpack("<QI", body)
        return {"addr": addr, "length": length}
    if verb is Verb.POKE:
        addr, length = struct.unpack_from("<QI", body, 0)
        data = body[12:]
        if len(data) != length:
            raise ProtocolError("poke length mismatch")
        return {"addr": addr, "data": data}
    if verb in (Verb.REGS, Verb.PARK):
        (hart,) = struct.unpack("<I", body)
        return {"hart": hart}
    if verb is Verb.RUN:
        hart, priv, _pad, nsets = struct.unpack_from("<IBBH", body, 0)
        sets = []
        off = 8
        for _ in range(nsets):
            reg, _p, _p2, val = struct.unpack_from("<HHIQ", body, off)
            sets.append((reg, val))
            off += 16
        return {"hart": hart, "priv": priv, "sets": sets}
    if verb is Verb.ROUTE:
        vec, kind, priv, pc = struct.unpack("<HBBQ", body)
        return {"vec": vec, "kind": RouteKind(kind), "priv": priv, "pc": pc}
    if verb is Verb.TICK:
        (period,) = struct.unpack("<I", body)
        return {"period_us": period}
    if verb is Verb.SYSREG:
        hart, csr, rw, _pad, val = struct.unpack("<IHBBQ", body)
        return {"hart": hart, "csr": csr, "rw": "w" if rw else "r", "value": val}
    if verb is Verb.PREPARE:
        if not body:
            return {}
        if len(body) != 8:
            raise ProtocolError("prepare body is neither empty nor a grant")
        constructor, lifetime_us = struct.unpack("<II", body)
        return {"constructor": constructor, "lifetime_us": lifetime_us}
    if verb is Verb.ACTIVATE:
        if len(body) < 8:
            raise ProtocolError("short activate body")
        (capability,) = struct.unpack_from("<Q", body)
        return {"capability": capability, "descriptor": body[8:]}
    if verb in (Verb.ACK, Verb.FINALIZE):
        (generation,) = struct.unpack("<Q", body)
        return {"generation": generation}
    raise ProtocolError(f"unknown verb {verb!r}")


# --------------------------------------------------------------------------
# Reply bodies (gate -> mind)
# --------------------------------------------------------------------------


def encode_reply(verb: Verb, value=None) -> bytes:
    if verb is Verb.PEEK:
        return bytes(value)
    if verb in (
        Verb.POKE, Verb.RUN, Verb.ROUTE, Verb.ACTIVATE, Verb.ACK, Verb.FINALIZE
    ):
        return b""
    if verb in (Verb.REGS, Verb.PARK):
        return encode_snapshot(value)
    if verb is Verb.TICK:
        return struct.pack("<I", int(value))
    if verb is Verb.SYSREG:
        return struct.pack("<Q", int(value) & 0xFFFF_FFFF_FFFF_FFFF)
    if verb is Verb.PREPARE:
        generation, capability = value
        return struct.pack("<QQ", generation, capability)
    raise ProtocolError(f"unknown verb {verb!r}")


def decode_reply(verb: Verb, body: bytes):
    try:
        return _decode_reply(verb, body)
    except struct.error as exc:
        raise _malformed(f"{verb.name.lower()} reply", body, exc) from exc


def _decode_reply(verb: Verb, body: bytes):
    if verb is Verb.PEEK:
        return body
    if verb in (
        Verb.POKE, Verb.RUN, Verb.ROUTE, Verb.ACTIVATE, Verb.ACK, Verb.FINALIZE
    ):
        return None
    if verb in (Verb.REGS, Verb.PARK):
        return decode_snapshot(body)
    if verb is Verb.TICK:
        return struct.unpack("<I", body)[0]
    if verb is Verb.SYSREG:
        return struct.unpack("<Q", body)[0]
    if verb is Verb.PREPARE:
        return struct.unpack("<QQ", body)
    raise ProtocolError(f"unknown verb {verb!r}")


# --------------------------------------------------------------------------
# Event bodies (gate -> mind)
# --------------------------------------------------------------------------


def encode_event(ev: Event, **kw) -> bytes:
    if ev is Event.HELLO:
        return struct.pack(
            "<HHIIIQQQII",
            kw.get("proto_ver", PROTO_VERSION), kw.get("gate_ver", 0),
            kw["nharts"], kw.get("boot_hart", 0), 0,
            kw.get("gate_start", 0), kw.get("gate_len", 0),
            kw.get("dtb_addr", 0), kw.get("dtb_len", 0),
            kw.get("tick_us", schema.TICK_DEFAULT_US),
        )
    if ev is Event.TRAP:
        return (
            struct.pack("<IIQQQ", kw["hart"], 0, kw["cause"], kw["tval"], kw["epc"])
            + encode_snapshot(kw["snapshot"])
        )
    if ev is Event.IRQ:
        return struct.pack("<II", kw["n"], kw.get("hart", 0))
    if ev is Event.TICK:
        return struct.pack("<QQ", kw["count"], kw.get("running_mask", 0))
    raise ProtocolError(f"unknown event {ev!r}")


def decode_event(ev: Event, body: bytes) -> dict:
    try:
        return _decode_event(ev, body)
    except struct.error as exc:
        raise _malformed(f"{ev.name.lower()} event", body, exc) from exc


def _decode_event(ev: Event, body: bytes) -> dict:
    if ev is Event.HELLO:
        f = struct.unpack("<HHIIIQQQII", body)
        return {
            "proto_ver": f[0], "gate_ver": f[1], "nharts": f[2], "boot_hart": f[3],
            "gate_start": f[5], "gate_len": f[6], "dtb_addr": f[7],
            "dtb_len": f[8], "tick_us": f[9],
        }
    if ev is Event.TRAP:
        hart, _pad, cause, tval, epc = struct.unpack_from("<IIQQQ", body, 0)
        return {
            "hart": hart, "cause": cause, "tval": tval, "epc": epc,
            "snapshot": decode_snapshot(body, 32),
        }
    if ev is Event.IRQ:
        n, hart = struct.unpack("<II", body)
        return {"n": n, "hart": hart}
    if ev is Event.TICK:
        count, mask = struct.unpack("<QQ", body)
        return {"count": count, "running_mask": mask}
    raise ProtocolError(f"unknown event {ev!r}")


def encode_nak(reason: Nak, detail: int = 0) -> bytes:
    return struct.pack("<Q", detail)


def decode_nak(body: bytes) -> int:
    try:
        return struct.unpack("<Q", body)[0] if body else 0
    except struct.error as exc:
        raise _malformed("nak detail", body, exc) from exc
