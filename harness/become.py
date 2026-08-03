"""Stage-II world descriptors and continuation capsules.

The gate understands only :class:`WorldDescriptor`: one bounded physical cell,
one entry state, one opaque capsule range, and a hash over the cell as it exists
at activation. It deliberately does *not* understand obligations, ledgers,
pending events, or device state. Those semantic objects live in the capsule,
whose directory is parsed by constructors and successor cargo on the operator
side of the trust boundary.

The descriptor is small enough to cross in one port frame and simple enough for
the no-allocation Rust gate to validate without a parser framework. It names one
PMP-confined RAM cell, plus two cells that may be zero: an optional
non-executable I/O cell, which the gate validates at activation but withholds
from the provisional successor until that successor acknowledges locally, and an
optional non-executable shared cell, whose authority follows the world while its
bytes remain outside the rollbackable RAM partition. The gate knows nothing
about the devices behind either.

There is one descriptor layout, and both sides refuse anything else.

The successor entry state is fixed mechanism: ``a0`` is the capsule address,
``a1`` the successor generation, ``a2`` the capsule length, and ``a3`` the cell
base; all other general registers are zero except ``sp``.
"""

from __future__ import annotations

import binascii
import enum
import struct
from dataclasses import dataclass

from .protocol.schema import Priv

DESCRIPTOR_VERSION = 1
DESCRIPTOR_LEN = 112
DESCRIPTOR_FLAGS = 0
DESCRIPTOR = struct.Struct("<HHIQQQQQIIHBBI32sQQ")
assert DESCRIPTOR.size == DESCRIPTOR_LEN

# Fixed a7 value for the one local Stage-II gate entry. It is an instruction
# selector, not a secret or authority token; a0 carries the prepared capability,
# a1 the descriptor address, and a2 its exact length.
LOCAL_BECOME_MAGIC = 0x5058_4245_434F_4D45  # "PXBECOME"
# Fixed successor acknowledgement selector. ``a0`` carries the generation.
# This is the commit boundary for any descriptor-carried I/O authority.
LOCAL_ACK_MAGIC = 0x5058_4143_4B4E_4F57  # "PXACKNOW"

CAPSULE_MAGIC = b"PXCP"
CAPSULE_VERSION = 1
CAPSULE_HEADER_LEN = 48
CAPSULE_HEADER = struct.Struct("<4sHHQQHHIIQI")
CAPSULE_SECTION = struct.Struct("<HHIIII")
assert CAPSULE_HEADER.size == CAPSULE_HEADER_LEN
assert CAPSULE_SECTION.size == 20

DEADLINE_MIN_US = 1_000
DEADLINE_MAX_US = 10_000_000
CELL_SHIFT_MASK = 0x3F
CELL_MIN_SHIFT = 12
CELL_MAX_SHIFT = 24
U64_LIMIT = 1 << 64


class TransitionFormatError(ValueError):
    """A descriptor or capsule is structurally impossible."""


class CapsuleKind(enum.IntEnum):
    OBLIGATIONS = 1
    PENDING_EVENTS = 2
    DEVICE_CONTINUATIONS = 3
    LEDGER = 4
    SHARED_IMMUTABLE = 5


class CapsuleFlags(enum.IntFlag):
    NONE = 0
    #: The payload describes immutable physical bulk rather than copying it.
    IMMUTABLE_REFERENCE = 1 << 0


def crc32(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFF_FFFF


def cell_range(setting: int) -> tuple[int, int]:
    """Decode the gate's `base | log2(size)` PMP-cell representation."""

    if not 0 < setting < U64_LIMIT:
        raise TransitionFormatError("cell setting must be a nonzero u64")
    shift = setting & CELL_SHIFT_MASK
    if not CELL_MIN_SHIFT <= shift <= CELL_MAX_SHIFT:
        raise TransitionFormatError(
            f"cell shift {shift} is outside [{CELL_MIN_SHIFT}, {CELL_MAX_SHIFT}]"
        )
    size = 1 << shift
    start = setting & ~CELL_SHIFT_MASK
    if start & (size - 1):
        raise TransitionFormatError("cell base is not aligned to its size")
    end = start + size
    if end >= U64_LIMIT:
        raise TransitionFormatError("cell range wraps the physical address space")
    return start, end


@dataclass(frozen=True)
class WorldDescriptor:
    generation: int
    cell: int
    pc: int
    sp: int
    capsule_addr: int
    capsule_len: int
    cell_hash: bytes
    deadline_us: int
    hart: int
    priv: Priv = Priv.S
    io_cell: int = 0
    shared_cell: int = 0

    def to_json(self) -> dict:
        return {
            "generation": self.generation,
            "cell": self.cell,
            "pc": self.pc,
            "sp": self.sp,
            "capsule_addr": self.capsule_addr,
            "capsule_len": self.capsule_len,
            "cell_hash": self.cell_hash.hex(),
            "deadline_us": self.deadline_us,
            "hart": self.hart,
            "priv": int(self.priv),
            "io_cell": self.io_cell,
            "shared_cell": self.shared_cell,
        }

    @classmethod
    def from_json(cls, value: dict) -> "WorldDescriptor":
        fields = dict(value)
        fields["priv"] = Priv(fields.get("priv", int(Priv.S)))
        cell_hash = fields["cell_hash"]
        fields["cell_hash"] = (
            bytes.fromhex(cell_hash) if isinstance(cell_hash, str) else bytes(cell_hash)
        )
        return cls(**fields)

    def problems(self, gate_range: tuple[int, int] | None = None) -> list[str]:
        problems: list[str] = []
        for name, value, limit in (
            ("generation", self.generation, U64_LIMIT),
            ("pc", self.pc, U64_LIMIT),
            ("sp", self.sp, U64_LIMIT),
            ("capsule_addr", self.capsule_addr, U64_LIMIT),
            ("capsule_len", self.capsule_len, 1 << 32),
            ("deadline_us", self.deadline_us, 1 << 32),
            ("hart", self.hart, 1 << 16),
            ("io_cell", self.io_cell, U64_LIMIT),
            ("shared_cell", self.shared_cell, U64_LIMIT),
        ):
            if not 0 <= value < limit:
                problems.append(f"{name} is outside its wire range")
        if self.generation == 0:
            problems.append("generation zero is the boot world, not a successor")
        if len(self.cell_hash) != 32:
            problems.append("cell_hash must be exactly 32 bytes of SHA-256")
        if self.priv not in (Priv.U, Priv.S):
            problems.append("successor privilege must be U or S")
        if self.pc & 3:
            problems.append("entry pc is not 4-byte aligned")
        if not DEADLINE_MIN_US <= self.deadline_us <= DEADLINE_MAX_US:
            problems.append(
                f"deadline_us is outside [{DEADLINE_MIN_US}, {DEADLINE_MAX_US}]"
            )

        try:
            start, end = cell_range(self.cell)
        except TransitionFormatError as exc:
            problems.append(str(exc))
            return problems

        if not start <= self.pc < end:
            problems.append("entry pc is outside the successor cell")
        if not start < self.sp <= end or self.sp & 0xF:
            problems.append("stack pointer is outside the cell or not 16-byte aligned")
        capsule_end = self.capsule_addr + self.capsule_len
        if (
            self.capsule_len == 0
            or capsule_end >= U64_LIMIT
            or not start <= self.capsule_addr < capsule_end <= end
        ):
            problems.append("capsule range is empty, wraps, or leaves the cell")
        if gate_range is not None:
            gate_start, gate_end = gate_range
            if start < gate_end and end > gate_start:
                problems.append("successor cell overlaps the gate")
        if self.io_cell:
            try:
                io_start, io_end = cell_range(self.io_cell)
            except TransitionFormatError as exc:
                problems.append(f"I/O {exc}")
            else:
                if start < io_end and io_start < end:
                    problems.append("I/O cell overlaps the successor RAM cell")
                if gate_range is not None:
                    gate_start, gate_end = gate_range
                    if io_start < gate_end and io_end > gate_start:
                        problems.append("I/O cell overlaps the gate")
        if self.shared_cell:
            try:
                shared_start, shared_end = cell_range(self.shared_cell)
            except TransitionFormatError as exc:
                problems.append(f"shared {exc}")
            else:
                if start < shared_end and shared_start < end:
                    problems.append("shared cell overlaps the successor RAM cell")
                if self.io_cell:
                    try:
                        io_start, io_end = cell_range(self.io_cell)
                    except TransitionFormatError:
                        pass
                    else:
                        if io_start < shared_end and shared_start < io_end:
                            problems.append("shared cell overlaps the I/O cell")
                if gate_range is not None:
                    gate_start, gate_end = gate_range
                    if shared_start < gate_end and shared_end > gate_start:
                        problems.append("shared cell overlaps the gate")
        return problems

    def encode(self) -> bytes:
        problems = self.problems()
        if problems:
            raise TransitionFormatError("; ".join(problems))
        return DESCRIPTOR.pack(
            DESCRIPTOR_VERSION,
            DESCRIPTOR_LEN,
            DESCRIPTOR_FLAGS,
            self.generation,
            self.cell,
            self.pc,
            self.sp,
            self.capsule_addr,
            self.capsule_len,
            self.deadline_us,
            self.hart,
            int(self.priv),
            0,
            0,
            self.cell_hash,
            self.io_cell,
            self.shared_cell,
        )

    @classmethod
    def decode(cls, raw: bytes) -> "WorldDescriptor":
        if len(raw) != DESCRIPTOR_LEN:
            raise TransitionFormatError(
                f"descriptor is {len(raw)} bytes, expected {DESCRIPTOR_LEN}"
            )
        (
            version,
            length,
            flags,
            generation,
            cell,
            pc,
            sp,
            capsule_addr,
            capsule_len,
            deadline_us,
            hart,
            priv,
            reserved,
            reserved2,
            cell_hash,
            io_cell,
            shared_cell,
        ) = DESCRIPTOR.unpack(raw)
        if version != DESCRIPTOR_VERSION or length != DESCRIPTOR_LEN:
            raise TransitionFormatError(
                f"unsupported descriptor version/length {version}/{length}"
            )
        if flags != DESCRIPTOR_FLAGS or reserved != 0 or reserved2 != 0:
            raise TransitionFormatError("descriptor flags/reserved fields are nonzero")
        try:
            privilege = Priv(priv)
        except ValueError as exc:
            raise TransitionFormatError(f"unknown successor privilege {priv}") from exc
        result = cls(
            generation=generation,
            cell=cell,
            pc=pc,
            sp=sp,
            capsule_addr=capsule_addr,
            capsule_len=capsule_len,
            cell_hash=cell_hash,
            deadline_us=deadline_us,
            hart=hart,
            priv=privilege,
            io_cell=io_cell,
            shared_cell=shared_cell,
        )
        problems = result.problems()
        if problems:
            raise TransitionFormatError("; ".join(problems))
        return result


@dataclass(frozen=True)
class CapsuleSection:
    kind: CapsuleKind
    schema_version: int
    payload: bytes
    flags: CapsuleFlags = CapsuleFlags.NONE


@dataclass(frozen=True)
class ContinuationCapsule:
    predecessor_generation: int
    successor_generation: int
    next_commit: int
    sections: tuple[CapsuleSection, ...]

    def encode(self) -> bytes:
        if not 0 <= self.predecessor_generation < U64_LIMIT:
            raise TransitionFormatError("predecessor generation is outside u64")
        if not 0 < self.successor_generation < U64_LIMIT:
            raise TransitionFormatError("successor generation is outside u64 or zero")
        if not 0 <= self.next_commit < U64_LIMIT:
            raise TransitionFormatError("next_commit is outside u64")
        if len(self.sections) >= 1 << 16:
            raise TransitionFormatError("too many capsule sections")

        table_len = len(self.sections) * CAPSULE_SECTION.size
        offset = CAPSULE_HEADER_LEN + table_len
        directory = bytearray()
        payloads = bytearray()
        for section in self.sections:
            payload = bytes(section.payload)
            if not 0 <= section.schema_version < 1 << 16:
                raise TransitionFormatError("section schema version is outside u16")
            if offset >= 1 << 32 or len(payload) >= 1 << 32:
                raise TransitionFormatError("capsule section exceeds the u32 format")
            directory += CAPSULE_SECTION.pack(
                int(section.kind),
                section.schema_version,
                int(section.flags),
                offset,
                len(payload),
                crc32(payload),
            )
            payloads += payload
            offset += len(payload)
        body = bytes(directory + payloads)
        total_len = CAPSULE_HEADER_LEN + len(body)
        if total_len >= 1 << 32:
            raise TransitionFormatError("capsule exceeds the u32 format")
        return CAPSULE_HEADER.pack(
            CAPSULE_MAGIC,
            CAPSULE_VERSION,
            CAPSULE_HEADER_LEN,
            self.predecessor_generation,
            self.successor_generation,
            len(self.sections),
            0,
            total_len,
            crc32(body),
            self.next_commit,
            0,
        ) + body

    @classmethod
    def decode(cls, raw: bytes) -> "ContinuationCapsule":
        if len(raw) < CAPSULE_HEADER_LEN:
            raise TransitionFormatError("short continuation capsule")
        (
            magic,
            version,
            header_len,
            predecessor,
            successor,
            section_count,
            reserved16,
            total_len,
            body_crc,
            next_commit,
            reserved32,
        ) = CAPSULE_HEADER.unpack_from(raw)
        if magic != CAPSULE_MAGIC:
            raise TransitionFormatError("bad continuation-capsule magic")
        if version != CAPSULE_VERSION or header_len != CAPSULE_HEADER_LEN:
            raise TransitionFormatError(
                f"unsupported capsule version/header {version}/{header_len}"
            )
        if reserved16 or reserved32:
            raise TransitionFormatError("capsule reserved fields are nonzero")
        if total_len != len(raw):
            raise TransitionFormatError(
                f"capsule length says {total_len}, received {len(raw)}"
            )
        body = raw[CAPSULE_HEADER_LEN:]
        if crc32(body) != body_crc:
            raise TransitionFormatError("capsule directory/payload CRC mismatch")
        table_end = CAPSULE_HEADER_LEN + section_count * CAPSULE_SECTION.size
        if table_end > len(raw):
            raise TransitionFormatError("capsule section table is truncated")

        sections: list[CapsuleSection] = []
        last_end = table_end
        for index in range(section_count):
            off = CAPSULE_HEADER_LEN + index * CAPSULE_SECTION.size
            kind, schema_version, flags, payload_off, length, payload_crc = (
                CAPSULE_SECTION.unpack_from(raw, off)
            )
            payload_end = payload_off + length
            if payload_off < last_end or payload_end > len(raw):
                raise TransitionFormatError(
                    "capsule sections overlap, go backwards, or leave the capsule"
                )
            payload = raw[payload_off:payload_end]
            if crc32(payload) != payload_crc:
                raise TransitionFormatError(f"capsule section {index} CRC mismatch")
            try:
                section_kind = CapsuleKind(kind)
                section_flags = CapsuleFlags(flags)
            except ValueError as exc:
                raise TransitionFormatError(
                    f"capsule section {index} has unknown kind/flags"
                ) from exc
            if int(section_flags) & ~int(CapsuleFlags.IMMUTABLE_REFERENCE):
                raise TransitionFormatError(
                    f"capsule section {index} has unknown flag bits"
                )
            sections.append(
                CapsuleSection(section_kind, schema_version, payload, section_flags)
            )
            last_end = payload_end
        if last_end != len(raw):
            raise TransitionFormatError("capsule has unreferenced trailing bytes")
        return cls(predecessor, successor, next_commit, tuple(sections))
