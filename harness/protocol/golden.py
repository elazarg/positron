"""Golden frames — the byte-exact contract between the mind and the gate.

The Python tests rebuild every frozen frame. The RV64 QEMU test replays
every command on a fresh gate and checks its precise reply or refusal on
the serial wire. It also checks each event kind, substituting fields that
depend on the build or scheduling. Extra coverage examples, such as the
all-distinct register file and the reasons the RV64 gate never sends,
exercise the host codec alone.

Two rules keep the set trustworthy:

1. **No clock, no randomness, no environment.**  Every byte is a literal or a
   documented formula.  Regenerating the JSON on any machine, in any year, must
   produce the same file, byte for byte — otherwise the "golden" file is just a
   snapshot of one afternoon.
2. **Exhaustive over the schema.**  Every `Verb` appears as a command *and* as a
   reply, every `Event` appears, every `Nak` reason appears.  `tests/test_protocol.py`
   fails when someone adds a verb without adding a case, so the contract cannot
   quietly fall behind the enum.

The exported JSON (`tests/data/golden_frames.json`) is language independent.

* `kind` / `op_name` are lowercase strings, `kind_num` / `op` are the integers
  the wire actually carries.  Read the integers; the names are for humans.
* `hex` is the complete frame, header included; `body_hex` is just the body.
* `body_fields` holds the decoded body, JSON-safe:
  - a `bytes` field (schema type `"bytes"`) is a lowercase hex string;
  - a `snapshot` field is `{"x": [32 ints], "pc", "priv", "csrs": {name: int}}`,
    and the CSR wire order is `schema.SNAPSHOT_CSRS`, not the JSON key order;
  - `sysreg.hart` selects the hart whose CSR bank is accessed;
    `sysreg.rw` is `"r"` or `"w"`; the wire byte is 0 or 1;
  - counts that the encoder derives are *omitted* (`poke.length` is
    `len(data)`, `run.nsets` is `len(sets)`) so the JSON can never contradict
    itself.  Padding fields are omitted for the same reason: they are zero.

Rebuilding a frame from `body_fields` alone must reproduce `hex` exactly — see
`build_body`, which is the same operation the gate's decoder performs on the wire.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from ..become import WorldDescriptor
from . import schema
from .codec import (
    Snapshot,
    decode_cmd,
    decode_event,
    encode_cmd,
    encode_event,
    encode_frame,
    encode_nak,
    encode_reply,
)
from .schema import Event, Kind, Nak, Priv, RouteKind, Verb

#: The live test sends the command bytes in this file to the Rust gate.
GOLDEN_PATH = Path(__file__).resolve().parents[2] / "tests" / "data" / "golden_frames.json"


# --------------------------------------------------------------------------
# Deterministic material
# --------------------------------------------------------------------------


def pattern(n: int, seed: int = 0) -> bytes:
    """`n` bytes of filler, byte *i* being `(i * 37 + seed * 131 + 11) & 0xff`.

    A formula rather than a literal so a reader can regenerate a 4 KiB payload
    without diffing 8192 hex characters, and so the same payload can be built
    on the Rust side if it ever wants to check the generator rather than the
    bytes.  37 and 131 are coprime with 256: consecutive bytes never repeat and
    the sequence is not byte-symmetric, so a reversed buffer is visibly wrong.
    """
    return bytes((i * 37 + seed * 131 + 11) & 0xFF for i in range(n))


def _snap(pc: int, priv: Priv, xregs: Mapping[str, int], **csrs: int) -> Snapshot:
    """A snapshot written the way an operator reads one: by register name."""
    x = [0] * 32
    for name, val in xregs.items():
        x[schema.XREGS.index(name)] = val
    unknown = set(csrs) - set(schema.SNAPSHOT_CSRS)
    if unknown:
        raise KeyError(f"not snapshot CSRs: {sorted(unknown)}")
    return Snapshot(tuple(x), pc, int(priv), {n: csrs.get(n, 0) for n in schema.SNAPSHOT_CSRS})


#: A hart parked in the gate's `wfi` loop: nothing interesting anywhere.
SNAP_PARKED = _snap(
    0x8000_0018, Priv.M,
    {"sp": 0x8000_1000, "a0": 0x0000_0000},
    mstatus=0x0000_0000_0000_1800, mie=0x0000_0000_0000_0088,
)

#: `workloads/crash` after its null dereference — the state a mind must be able
#: to diagnose from one `trap` event (PLAN.md M0 item 6, judgment task T2).
SNAP_TRAP = _snap(
    0x8000_0034, Priv.M,
    {"ra": 0x8000_0010, "sp": 0x8000_1000, "t0": 0x0000_0000, "a0": 0x1000_0000},
    mstatus=0x0000_0000_0000_1880, mcause=5, mepc=0x8000_0034,
    mtval=0x0000_0000_0000_0000, mie=0x0000_0000_0000_0088, mip=0x0000_0000_0000_0080,
)

#: Not a plausible machine state — a *coverage* state.  Every word differs from
#: every other and none is a palindrome, so a wrong field order, a swapped
#: pc/priv or a big-endian word cannot accidentally produce the same bytes.
SNAP_COVER = Snapshot(
    x=(0,) + tuple(0x1122_3344_5566_7700 + i for i in range(1, 32)),
    pc=0xFEDC_BA98_7654_3210,
    priv=int(Priv.S),
    csrs={n: 0xC0DE_0000_0000_0000 + i for i, n in enumerate(schema.SNAPSHOT_CSRS)},
)

#: The line `workloads/hello` prints; used as a `peek` reply so the golden set
#: contains at least one payload a human can read in the hex dump.
HELLO_LINE = b"hello from positron workload\n"

# The workshop's staged image is a single 4 KiB page with a `j .` entry.
CELL = 0x8040_0000
IMAGE = b"\x6f\0\0\0" + bytes(4092)
WORLD = WorldDescriptor(
    generation=1, cell=CELL | 12, pc=CELL, sp=CELL + len(IMAGE),
    capsule_addr=CELL + 0x100, capsule_len=8,
    cell_hash=hashlib.sha256(IMAGE).digest(), deadline_us=5_000_000, hart=2,
)

# The first S-mode instruction on hart 1 is an ordinary ecall. The trap
# freezes the register updates that the RUN command set on this hart.
ENTRY = 0x8010_0000
ECALL = _snap(
    ENTRY, Priv.S, {"a0": 1, "a1": ENTRY + 0x2000},
    mstatus=0xA_0000_0880, mcause=9, mepc=ENTRY, mie=0x888,
)


# --------------------------------------------------------------------------
# Cases
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class GoldenCase:
    """One frame, its meaning, and the bytes that must never change."""

    name: str
    description: str
    kind: Kind
    op: int
    tag: int
    frame: bytes
    body: bytes
    #: JSON-safe rendering of the decoded body (see the module docstring).
    body_fields: dict[str, Any] = field(default_factory=dict)
    #: The decoded body in native Python form: a dict for commands and events,
    #: the bare value for replies (bytes / Snapshot / int / None), the detail
    #: word for NAKs.  This is what a round-trip test compares against.
    decoded: Any = None

    @property
    def hex(self) -> str:
        return self.frame.hex()

    @property
    def op_name(self) -> str:
        if self.kind is Kind.EVENT:
            return schema.event_name(self.op)
        if self.kind is Kind.NAK:
            try:
                return Nak(self.op).name.lower()
            except ValueError:  # pragma: no cover - defensive
                return f"nak:0x{self.op:02x}"
        return schema.verb_name(self.op)

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind.name.lower(),
            "kind_num": int(self.kind),
            "op": self.op,
            "op_name": self.op_name,
            "tag": self.tag,
            "blen": len(self.body),
            "crc32": int.from_bytes(self.frame[16:20], "little"),
            "hex": self.hex,
            "body_hex": self.body.hex(),
            "body_fields": self.body_fields,
        }


def _jsonable(value: Any) -> Any:
    """Project a decoded body onto JSON's type system without losing anything."""
    if isinstance(value, Snapshot):
        return value.to_json()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, Mapping):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bool):  # pragma: no cover - no bool fields today
        raise TypeError("the wire has no booleans")
    if isinstance(value, int):  # covers IntEnum
        return int(value)
    if isinstance(value, str) or value is None:
        return value
    raise TypeError(f"not wire-representable: {type(value).__name__}")


def _cmd(name: str, description: str, verb: Verb, tag: int, **kw: Any) -> GoldenCase:
    body = encode_cmd(verb, **kw)
    decoded = decode_cmd(verb, body)
    return GoldenCase(name, description, Kind.CMD, int(verb), tag,
                      encode_frame(Kind.CMD, int(verb), tag, body), body,
                      _jsonable(decoded), decoded)


def _reply(name: str, description: str, verb: Verb, tag: int, value: Any = None) -> GoldenCase:
    """A reply body carries a bare value, so the JSON needs a key to put it
    under; `schema.REPLY_BODY` already names the single field it occupies, and
    that name is the one the export uses."""
    body = encode_reply(verb, value)
    fields = schema.REPLY_BODY[verb]
    if len(fields) > 1:
        body_fields = {
            field[0]: _jsonable(item)
            for field, item in zip(fields, value, strict=True)
        }
    else:
        body_fields = {fields[0][0]: _jsonable(value)} if fields else {}
    return GoldenCase(name, description, Kind.REPLY, int(verb), tag,
                      encode_frame(Kind.REPLY, int(verb), tag, body), body,
                      body_fields, value)


def _event(name: str, description: str, ev: Event, **kw: Any) -> GoldenCase:
    body = encode_event(ev, **kw)
    decoded = decode_event(ev, body)
    # Events are unsolicited: they correlate with nothing, so tag is always 0.
    return GoldenCase(name, description, Kind.EVENT, int(ev), 0,
                      encode_frame(Kind.EVENT, int(ev), 0, body), body,
                      _jsonable(decoded), decoded)


def _nak(name: str, description: str, reason: Nak, tag: int, detail: int = 0) -> GoldenCase:
    body = encode_nak(reason, detail)
    return GoldenCase(name, description, Kind.NAK, int(reason), tag,
                      encode_frame(Kind.NAK, int(reason), tag, body), body,
                      {"detail": detail}, detail)


#: The largest `poke` the *protocol* permits, which is `MAX_PAYLOAD` and not
#: `MAX_BODY - 12`.
#:
#: The frame format would carry 12 + (MAX_BODY - 12) bytes, and this constant used
#: to say so — which made `cmd_poke_max` a frame the gate NAKs, described as
#: "legal". `MAX_PAYLOAD` is one conservative bound serving both directions (a
#: `peek` reply body is data with no prefix, a `poke` body has a 12-byte one), and
#: a 1.5 kloc trusted base is better off with one limit than two. The golden case
#: now matches what the gate actually accepts, because a contract that disagrees
#: with the implementation is not a contract.
_MAX_POKE = schema.MAX_PAYLOAD

CASES: tuple[GoldenCase, ...] = (
    # ---- commands: mind -> gate -------------------------------------------
    _cmd("cmd_peek", "read the staged hello line",
         Verb.PEEK, tag=1, addr=ENTRY + 0x3000, length=len(HELLO_LINE)),
    _cmd("cmd_peek_max_payload", "the largest read one frame can answer",
         Verb.PEEK, tag=2, addr=ENTRY + 0x2000, length=schema.MAX_PAYLOAD),
    _cmd("cmd_peek_empty", "a zero-length read",
         Verb.PEEK, tag=41, addr=ENTRY, length=0),
    _cmd("cmd_peek_high_addr", "a 64-bit address with the top bit set",
         Verb.PEEK, tag=0xFFFF_FFFF, addr=0xFFFF_FFFF_FFFF_F000, length=8),
    _cmd("cmd_poke", "stage an S-mode ecall followed by twelve known bytes",
         Verb.POKE, tag=3, addr=ENTRY, data=b"\x73\0\0\0" + pattern(12)),
    _cmd("cmd_poke_gate", "a write to the reserved image must be refused",
         Verb.POKE, tag=24, addr=0x8000_0000, data=pattern(16)),
    _cmd("cmd_poke_empty", "a zero-length write: legal, and a body of exactly 12 bytes",
         Verb.POKE, tag=4, addr=ENTRY, data=b""),
    _cmd("cmd_poke_max", "the largest write a single frame may carry (MAX_PAYLOAD)",
         Verb.POKE, tag=5, addr=ENTRY + 0x2000, data=pattern(_MAX_POKE, seed=1)),
    _cmd("cmd_regs", "register file of the boot hart",
         Verb.REGS, tag=6, hart=0),
    _cmd("cmd_regs_hart3", "register file of the last hart on the reference machine",
         Verb.REGS, tag=7, hart=3),
    _cmd("cmd_regs_frozen", "hart 1 retains its ecall arguments",
         Verb.REGS, tag=42, hart=1),
    _cmd("cmd_run", "unpark hart 1 in S-mode at a loaded entry with a0/a1 set",
         Verb.RUN, tag=8, hart=1, priv=Priv.S,
         sets=[(schema.REG_PC, ENTRY), (10, 1), (11, ENTRY + 0x2000)]),
    _cmd("cmd_run_no_sets", "M-mode is reserved even when nsets is zero",
         Verb.RUN, tag=9, hart=0, priv=Priv.M, sets=[]),
    _cmd("cmd_run_u_mode", "unpark hart 3 in U-mode, pc only",
         Verb.RUN, tag=10, hart=3, priv=Priv.U,
         sets=[(schema.REG_PC, ENTRY + 0x1000)]),
    _cmd("cmd_park", "collect the context frozen at hart 1's ecall",
         Verb.PARK, tag=11, hart=1),
    _cmd("cmd_route_port", "send the 16550's PLIC source back to the port as an event",
         Verb.ROUTE, tag=12, vec=schema.vec_plic(10), kind=RouteKind.PORT, priv=0, pc=0),
    _cmd("cmd_route_direct", "delegate the 16550's PLIC source into an S-mode reflex",
         Verb.ROUTE, tag=13, vec=schema.vec_plic(10), kind=RouteKind.DIRECT,
         priv=int(Priv.S), pc=0x8010_0000),
    _cmd("cmd_route_exception", "a load access fault enters a reflex instead of the port",
         Verb.ROUTE, tag=14, vec=schema.vec_exc(5), kind=RouteKind.DIRECT,
         priv=int(Priv.S), pc=0x8010_1000),
    _cmd("cmd_route_timer", "delegate the S-mode timer interrupt to a reflex",
         Verb.ROUTE, tag=15, vec=schema.vec_irq(schema.IRQ_S_TIMER),
         kind=RouteKind.DIRECT, priv=int(Priv.S), pc=0x8010_2000),
    _cmd("cmd_tick_default", "set the watchdog to its default period",
         Verb.TICK, tag=16, period_us=schema.TICK_DEFAULT_US),
    _cmd("cmd_tick_min", "the fastest watchdog the clamp allows",
         Verb.TICK, tag=17, period_us=schema.TICK_MIN_US),
    _cmd("cmd_tick_max", "the slowest watchdog the clamp allows",
         Verb.TICK, tag=18, period_us=schema.TICK_MAX_US),
    _cmd("cmd_sysreg_read", "read back hart 2 scounteren (CSR 0x106)",
         Verb.SYSREG, tag=19, hart=2, csr=0x106, rw="r", value=0),
    _cmd("cmd_sysreg_write", "write hart 2 scounteren (CSR 0x106)",
         Verb.SYSREG, tag=20, hart=2, csr=0x106, rw="w",
         value=0x0000_0000_0000_0007),
    _cmd("cmd_prepare", "allocate a fresh successor generation and capability",
         Verb.PREPARE, tag=32),
    _cmd("cmd_prepare_grant", "the same, naming hart 2 as local constructor for 5 s",
         Verb.PREPARE, tag=39, constructor=2, lifetime_us=5_000_000),
    _cmd("cmd_activate", "seal and activate one generation-bound descriptor",
         Verb.ACTIVATE, tag=33, capability=1, descriptor=WORLD.encode()),
    _cmd("cmd_ack", "the provisional successor acknowledges inherited state",
         Verb.ACK, tag=34, generation=1),
    _cmd("cmd_finalize", "release the acknowledged predecessor",
         Verb.FINALIZE, tag=35, generation=1),

    # ---- replies: gate -> mind, success ------------------------------------
    _reply("reply_peek", "the line workloads/hello prints, read back out of RAM",
           Verb.PEEK, tag=1, value=HELLO_LINE),
    _reply("reply_peek_empty", "a zero-length read: an empty body is a valid reply",
           Verb.PEEK, tag=41, value=b""),
    _reply("reply_peek_max_payload", "all bytes of the largest poke read back",
           Verb.PEEK, tag=2, value=pattern(_MAX_POKE, seed=1)),
    _reply("reply_poke", "poke acknowledged; no body at all",
           Verb.POKE, tag=3),
    _reply("reply_poke_empty", "the empty write completed",
           Verb.POKE, tag=4),
    _reply("reply_poke_max", "the largest write completed",
           Verb.POKE, tag=5),
    _reply("reply_regs", "the boot hart has never run a world",
           Verb.REGS, tag=6, value=_snap(0, Priv.S, {})),
    _reply("reply_regs_hart3", "the last hart has never run a world",
           Verb.REGS, tag=7, value=_snap(0, Priv.S, {})),
    _reply("reply_regs_frozen", "the ecall snapshot belongs to hart 1",
           Verb.REGS, tag=42, value=ECALL),
    _reply("reply_regs_cover", "every snapshot word distinct: the field-order check",
           Verb.REGS, tag=7, value=SNAP_COVER),
    _reply("reply_run", "run acknowledged; the hart is gone, so there is nothing to say",
           Verb.RUN, tag=8),
    _reply("reply_run_u_mode", "hart 3 launched in U-mode",
           Verb.RUN, tag=10),
    _reply("reply_park", "the state of the hart that was just stopped",
           Verb.PARK, tag=11, value=ECALL),
    _reply("reply_route_port", "route acknowledged",
           Verb.ROUTE, tag=12),
    _reply("reply_route_direct", "the device now has a direct route",
           Verb.ROUTE, tag=13),
    _reply("reply_route_exception", "the exception now has a direct route",
           Verb.ROUTE, tag=14),
    _reply("reply_route_timer", "the timer now has a direct route",
           Verb.ROUTE, tag=15),
    _reply("reply_tick_default", "the normal period",
           Verb.TICK, tag=16, value=schema.TICK_DEFAULT_US),
    _reply("reply_tick_min", "the shortest period",
           Verb.TICK, tag=17, value=schema.TICK_MIN_US),
    _reply("reply_tick_max", "the longest period",
           Verb.TICK, tag=18, value=schema.TICK_MAX_US),
    _reply("reply_sysreg_read", "read the three enabled counter bits",
           Verb.SYSREG, tag=19, value=7),
    _reply("reply_sysreg_write", "write installed all three bits",
           Verb.SYSREG, tag=20, value=7),
    _reply("reply_prepare", "the allocated generation and its one-shot capability",
           Verb.PREPARE, tag=32, value=(1, 1)),
    _reply("reply_prepare_grant", "the next generation grants hart 2 a local become",
           Verb.PREPARE, tag=39, value=(2, 2)),
    _reply("reply_activate", "candidate authority installed",
           Verb.ACTIVATE, tag=33),
    _reply("reply_ack", "successor acknowledgement accepted",
           Verb.ACK, tag=34),
    _reply("reply_finalize", "predecessor storage may now be released",
           Verb.FINALIZE, tag=35),

    # ---- events: gate -> mind, unsolicited ---------------------------------
    _event("evt_hello", "power-on: the reference machine, before any decision",
           Event.HELLO, proto_ver=schema.PROTO_VERSION, gate_ver=5, nharts=4,
           boot_hart=0, gate_start=0x8000_0000, gate_len=0x0001_B000,
           dtb_addr=0xBFE0_0000, dtb_len=0, tick_us=schema.TICK_DEFAULT_US),
    _event("evt_run_trap", "hart 1 reached the ecall with its argument registers intact",
           Event.TRAP, hart=1, cause=9, tval=0, epc=ENTRY, snapshot=ECALL),
    _event("evt_trap", "a load access fault at address 0 on hart 1",
           Event.TRAP, hart=1, cause=5, tval=0x0000_0000_0000_0000,
           epc=0x8000_0034, snapshot=SNAP_TRAP),
    _event("evt_irq", "the workshop RTC reached the gate on hart zero",
           Event.IRQ, n=11, hart=0),
    _event("evt_tick", "the watchdog fired with every hart parked",
           Event.TICK, count=2, running_mask=0),

    # ---- NAKs: mechanical refusals, one per reason -------------------------
    _nak("nak_bad_crc", "the frame the gate received did not checksum; nothing to correlate",
         Nak.BAD_CRC, tag=0, detail=0),
    _nak("nak_bad_length", "declared body length disagreed with the frame",
         Nak.BAD_LENGTH, tag=21, detail=schema.MAX_BODY + 1),
    _nak("nak_unknown_verb", "op 0x7f is not a verb; detail carries what was sent",
         Nak.UNKNOWN_VERB, tag=22, detail=0x7F),
    _nak("nak_bad_args", "a poke whose body was shorter than its length field",
         Nak.BAD_ARGS, tag=23, detail=12),
    _nak("nak_gate_range", "a poke into the gate's own PMP-locked range",
         Nak.GATE_RANGE, tag=24, detail=0x8000_0000),
    _nak("nak_bad_hart", "hart 9 does not exist on a 4-hart machine",
         Nak.BAD_HART, tag=25, detail=9),
    _nak("nak_hart_running", "regs of a hart that is not parked",
         Nak.HART_RUNNING, tag=26, detail=2),
    _nak("nak_unsupported", "the M0 puppet cannot route; it says so rather than pretending",
         Nak.UNSUPPORTED, tag=27, detail=int(Verb.ROUTE)),
    _nak("nak_out_of_range", "a tick period below the sovereignty clamp",
         Nak.OUT_OF_RANGE, tag=28, detail=schema.TICK_MIN_US - 1),
    _nak("nak_sovereignty", "routing the machine timer away would end the gate's comeback",
         Nak.SOVEREIGNTY, tag=29, detail=schema.vec_irq(schema.IRQ_M_TIMER)),
    _nak("nak_run_no_sets", "an M-mode launch is unavailable",
         Nak.SOVEREIGNTY, tag=9, detail=int(Priv.M)),
    _nak("nak_peek_high_addr", "the high address has no memory backing it",
         Nak.ACCESS_FAULT, tag=0xFFFF_FFFF, detail=0xFFFF_FFFF_FFFF_F000),
    _nak("nak_busy", "a hart did not answer the park IPI within the bounded wait",
         Nak.BUSY, tag=30, detail=2),
    _nak("nak_access_fault",
         "the address does not exist: the gate faulted reaching it and recovered, "
         "and `detail` is the address it got to",
         Nak.ACCESS_FAULT, tag=31, detail=0x0000_0000_C000_0000),
    _nak("nak_bad_state", "ack is impossible before activation",
         Nak.BAD_STATE, tag=36, detail=0),
    _nak("nak_hash_mismatch", "the staged cell no longer matches its descriptor",
         Nak.HASH_MISMATCH, tag=37, detail=0x1234_5678),
    _nak("nak_stale", "a consumed transition capability was replayed",
         Nak.STALE, tag=38, detail=7),
    _nak("nak_unauthorized", "the reason code a refused local become freezes with; "
         "the gate reports it as trap tval and never sends this frame",
         Nak.UNAUTHORIZED, tag=40, detail=3),
)


def by_name(name: str) -> GoldenCase:
    for case in CASES:
        if case.name == name:
            return case
    raise KeyError(name)


def cases_of(kind: Kind) -> tuple[GoldenCase, ...]:
    return tuple(c for c in CASES if c.kind is kind)


def iter_cases() -> Iterator[GoldenCase]:
    return iter(CASES)


# --------------------------------------------------------------------------
# The JSON export, and the inverse the Rust side performs
# --------------------------------------------------------------------------


def _body_types(kind: Kind, op: int) -> dict[str, str]:
    """Field name -> schema type for one body, straight out of the tables."""
    if kind is Kind.CMD:
        return dict(schema.CMD_BODY[Verb(op)])
    if kind is Kind.REPLY:
        return dict(schema.REPLY_BODY[Verb(op)])
    if kind is Kind.EVENT:
        return dict(schema.EVENT_BODY[Event(op)])
    return dict(schema.NAK_BODY)


def _from_json(value: Any, typ: str) -> Any:
    """Inverse of `_jsonable`, driven by the schema's own type name."""
    if typ == "bytes":
        return bytes.fromhex(value)
    if typ == "snapshot":
        return Snapshot.from_json(dict(value))
    if typ == "regsets":
        return [tuple(pair) for pair in value]
    return value


def build_body(kind: int, op: int, fields: Mapping[str, Any]) -> bytes:
    """Rebuild a frame body from a golden case's JSON `body_fields` alone.

    This is exactly what `tests/test_gate_boot.py` does with `golden_frames.json`
    against the booted gate: read the
    decoded fields, encode them, and demand the bytes come back identical.  It
    reads the field *types* from `schema.CMD_BODY` and friends rather than
    guessing from the JSON, so the export and the schema table can never drift
    apart without something failing loudly.  A field the encoder needs and the
    JSON lacks raises here — that is what keeps the export self-contained.
    """
    kind = Kind(kind)
    types = _body_types(kind, op)
    native = {k: _from_json(v, types.get(k, "")) for k, v in fields.items()}
    if kind is Kind.CMD:
        return encode_cmd(Verb(op), **native)
    if kind is Kind.REPLY:
        spec = schema.REPLY_BODY[Verb(op)]
        if len(spec) > 1:
            value = tuple(native[field[0]] for field in spec)
        else:
            value = native[spec[0][0]] if spec else None
        return encode_reply(Verb(op), value)
    if kind is Kind.EVENT:
        return encode_event(Event(op), **native)
    return encode_nak(Nak(op), int(native["detail"]))


def build_frame(entry: Mapping[str, Any]) -> bytes:
    """Rebuild a whole frame from one JSON entry, header included."""
    body = build_body(entry["kind_num"], entry["op"], entry["body_fields"])
    return encode_frame(Kind(entry["kind_num"]), entry["op"], entry["tag"], body)


def to_json(cases: Iterable[GoldenCase] = CASES) -> list[dict[str, Any]]:
    return [c.to_json() for c in cases]


def to_json_text(cases: Iterable[GoldenCase] = CASES) -> str:
    """The exact text of `tests/data/golden_frames.json`, trailing newline included."""
    return json.dumps(to_json(cases), indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def _table(cases: Iterable[GoldenCase] = CASES) -> str:
    cases = tuple(cases)
    rows = [f"  {'kind':<6} {'op':<12} {'tag':<10} {'blen':<5} {'name':<22} description",
            "  " + "-" * 104]
    for c in cases:
        rows.append(f"  {c.kind.name.lower():<6} {c.op_name:<12} {c.tag:<10} "
                    f"{len(c.body):<5} {c.name:<22} {c.description}")
    rows.append(f"  {len(cases)} cases")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="write the golden JSON to stdout")
    ap.add_argument("--out", metavar="PATH", help="write the golden JSON to PATH")
    ap.add_argument("--check", nargs="?", const=str(GOLDEN_PATH), metavar="PATH",
                    help="verify a committed JSON still matches the cases")
    args = ap.parse_args(argv)

    text = to_json_text()
    if args.check is not None:
        have = Path(args.check).read_text(encoding="utf-8")
        if have != text:
            print(f"{args.check} is stale: regenerate with "
                  f"python3 -m harness.protocol.golden --out {args.check}", file=sys.stderr)
            return 1
        print(f"{args.check} matches {len(CASES)} cases")
        return 0
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {args.out} ({len(CASES)} cases)", file=sys.stderr)
        return 0
    if args.json:
        sys.stdout.write(text)
        return 0
    print(_table())
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
