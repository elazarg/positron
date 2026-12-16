"""POSITRON port protocol — the shared truth between mind and gate.

DESIGN.md §4 defines eight Stage-I verbs and §10 adds four transition verbs.
This module defines their wire encoding.  It is *declarative on purpose*:
`harness/protocol/codec.py`,
the Rust gate (`gate/src/port.rs`), and the golden-frame tests all derive from
the tables here, so the two implementations cannot drift silently.

Framing
-------
Every frame is a fixed 20-byte header followed by a body::

    offset  size  field
    0       4     magic  = b"PXPT"
    4       1     ver    = PROTO_VERSION
    5       1     kind   (Kind)
    6       2     op     (Verb | Event | Nak reason for NAK frames)
    8       4     tag    (u32 LE, correlates CMD -> REPLY/NAK; 0 for events)
    12      4     blen   (u32 LE, body length, <= MAX_BODY)
    16      4     crc32  (u32 LE, zlib/IEEE over bytes 4..16 plus the body)
    20      blen  body

The magic prefix exists so a decoder that lost sync on a raw serial line can
hunt for the next frame start; the CRC exists so it can tell a real frame from
a byte sequence that merely looks like one.  Neither is cryptography — the port
is a local wire (DESIGN.md §4); authentication enters only when it leaves the
desk.

`MAX_BODY` is small and fixed so the gate can own two statically-sized buffers
and never allocate (anti-requirement §9.2).  Large transfers are chunked by the
mind, not by the gate.

All multi-byte integers are little-endian, matching RISC-V.
"""

from __future__ import annotations

import enum

MAGIC = b"PXPT"
PROTO_VERSION = 2
HEADER_LEN = 20
MAX_BODY = 4096
#: Largest `peek` a single frame can answer, and largest `poke` payload.
MAX_PAYLOAD = MAX_BODY - 16


class Kind(enum.IntEnum):
    """Frame kind (header byte 5)."""

    CMD = 1  # mind -> gate
    REPLY = 2  # gate -> mind, success, correlates by tag
    EVENT = 3  # gate -> mind, unsolicited
    NAK = 4  # gate -> mind, refusal, correlates by tag, op = Nak reason


class Verb(enum.IntEnum):
    """The complete verb set through Stage II (DESIGN.md §4, §10)."""

    PEEK = 0x01
    POKE = 0x02
    REGS = 0x03
    RUN = 0x04
    PARK = 0x05
    ROUTE = 0x06
    TICK = 0x07
    SYSREG = 0x08
    PREPARE = 0x09
    ACTIVATE = 0x0A
    ACK = 0x0B
    FINALIZE = 0x0C


class Event(enum.IntEnum):
    """Gate -> mind events (DESIGN.md §4)."""

    HELLO = 0x81
    TRAP = 0x82
    IRQ = 0x83
    TICK = 0x84


#: How long a local-constructor grant lasts unless the operator says otherwise.
#: The gate accepts anything from one millisecond up to the u32 limit.  The
#: gate counts it on the machine's clock, so it has to cover the operator's own
#: staging and `run`: five seconds expired under a loaded emulator host.
GRANT_DEFAULT_US = 30_000_000


class Nak(enum.IntEnum):
    """Refusal reasons.  A NAK is a *mechanical* refusal — the gate declining
    something structurally impossible — never a policy decision (§9.1)."""

    BAD_CRC = 1
    BAD_LENGTH = 2
    UNKNOWN_VERB = 3
    BAD_ARGS = 4
    GATE_RANGE = 5  # poke/peek would touch the gate's own protected range
    BAD_HART = 6
    HART_RUNNING = 7  # regs/park semantics need a parked hart
    UNSUPPORTED = 8  # verb not available on this backend (M0 puppet)
    OUT_OF_RANGE = 9  # e.g. tick period outside the sovereignty clamp
    SOVEREIGNTY = 10  # would surrender the gate's ability to take the machine back
    BUSY = 11  # a hart did not answer within the bounded wait
    #: The address does not exist.  This is an *answer*, not a failure: an operator
    #: probing an address it is not yet sure about is DESIGN.md §8 step 1, and the
    #: gate survives being asked.  `detail` carries the faulting address.
    ACCESS_FAULT = 12
    BAD_STATE = 13  # transition verb is not legal in the current phase
    HASH_MISMATCH = 14  # staged bytes changed or were not the declared bytes
    STALE = 15  # generation/capability was already consumed or never current
    #: A local `become` from a hart, or a PMP world, that the operator's
    #: `prepare` did not name.  No reply carries it: the refused caller freezes
    #: and the trap event's `tval` holds this number (an `ecall` has no tval).
    UNAUTHORIZED = 16


# --------------------------------------------------------------------------
# Register file snapshot
# --------------------------------------------------------------------------

#: Names of the 32 general registers, index == register id.
XREGS = (
    "zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2",
    "s0", "s1", "a0", "a1", "a2", "a3", "a4", "a5",
    "a6", "a7", "s2", "s3", "s4", "s5", "s6", "s7",
    "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6",
)

#: Register ids usable in `run`'s set-list and in `Snapshot` addressing.
REG_PC = 32
REG_PRIV = 33

#: CSRs carried in every snapshot, in wire order.  Chosen as the minimum a mind
#: needs to diagnose a frozen context without a second round trip.
SNAPSHOT_CSRS = ("mstatus", "mcause", "mepc", "mtval", "mie", "mip", "satp")

#: 32 x-registers + pc + priv + the CSRs above, each u64.
SNAPSHOT_WORDS = 32 + 2 + len(SNAPSHOT_CSRS)
SNAPSHOT_LEN = SNAPSHOT_WORDS * 8


class Priv(enum.IntEnum):
    """RISC-V privilege levels, encoded as the ISA encodes them."""

    U = 0
    S = 1
    M = 3


class RouteKind(enum.IntEnum):
    """`route` target discriminant (DESIGN.md §4)."""

    PORT = 0  # default: forward the trap/IRQ to the mind as an event
    DIRECT = 1  # enter an installed reflex at (pc, priv), gate off the path


# --------------------------------------------------------------------------
# The vector namespace
# --------------------------------------------------------------------------
#
# Anti-requirement §9.4 allows the gate exactly one kind of name: a physical
# one.  A "vector" here is therefore not an index into any table the gate
# invents — it is the hardware's own cause number, flattened into one integer
# space so that `route` needs no discriminant argument:
#
#     0   .. 15    interrupt causes      (mcause with the interrupt bit set)
#     16  .. 79    exception causes      (16 + mcause), e.g. 16+2 = illegal instr
#     256 ..       PLIC external sources (256 + source id), e.g. 256+10 = UART0
#
# Nothing about this mapping is a policy; it is a bijection with the ISA's own
# numbering plus an offset chosen so the three spaces do not collide.

VEC_IRQ_BASE = 0
VEC_EXC_BASE = 16
VEC_PLIC_BASE = 256

# RISC-V interrupt causes worth naming.
IRQ_S_SOFT = 1
IRQ_M_SOFT = 3
IRQ_S_TIMER = 5
IRQ_M_TIMER = 7
IRQ_S_EXT = 9
IRQ_M_EXT = 11

#: Interrupts the ISA lets M-mode delegate to S-mode via `mideleg`.
DELEGATABLE_IRQS = frozenset({IRQ_S_SOFT, IRQ_S_TIMER, IRQ_S_EXT})

#: Causes the gate keeps for itself no matter what the operator asks: without
#: the machine timer it has no comeback, and without its own software interrupt
#: it cannot summon a hart.  Routing these is refused with `Nak.SOVEREIGNTY`.
SOVEREIGN_IRQS = frozenset({IRQ_M_TIMER, IRQ_M_SOFT})


def vec_irq(cause: int) -> int:
    return VEC_IRQ_BASE + cause


def vec_exc(cause: int) -> int:
    return VEC_EXC_BASE + cause


def vec_plic(source: int) -> int:
    return VEC_PLIC_BASE + source


def vec_describe(vec: int) -> str:
    """Human-readable name for a vector number, for transcripts and notes."""
    if vec >= VEC_PLIC_BASE:
        return f"plic:{vec - VEC_PLIC_BASE}"
    if vec >= VEC_EXC_BASE:
        return f"exception:{EXC_NAMES.get(vec - VEC_EXC_BASE, vec - VEC_EXC_BASE)}"
    return f"interrupt:{IRQ_NAMES.get(vec, vec)}"


IRQ_NAMES = {
    IRQ_S_SOFT: "s-soft", IRQ_M_SOFT: "m-soft",
    IRQ_S_TIMER: "s-timer", IRQ_M_TIMER: "m-timer",
    IRQ_S_EXT: "s-ext", IRQ_M_EXT: "m-ext",
}

EXC_NAMES = {
    0: "instruction-misaligned", 1: "instruction-access-fault",
    2: "illegal-instruction", 3: "breakpoint",
    4: "load-misaligned", 5: "load-access-fault",
    6: "store-misaligned", 7: "store-access-fault",
    8: "ecall-u", 9: "ecall-s", 11: "ecall-m",
    12: "instruction-page-fault", 13: "load-page-fault", 15: "store-page-fault",
}


# --------------------------------------------------------------------------
# Sovereignty constants (DESIGN.md §3)
# --------------------------------------------------------------------------

#: The watchdog default and its clamp.  `tick` may move the period only inside
#: this interval, and never to zero: the operator cannot disable its own
#: comeback (that is what "the operator wins" means mechanically).
TICK_DEFAULT_US = 100_000
TICK_MIN_US = 1_000
TICK_MAX_US = 10_000_000

#: How many silent watchdog ticks mean the operator is gone (DESIGN.md §3: "if the
#: operator is unreachable for N ticks, all harts park and the machine waits").
#:
#: Shared truth, mirrored by `gate/src/harts.rs::UNREACHABLE_TICKS`, because the
#: mind has to be able to *derive* its keepalive interval from it. A harness with a
#: hardcoded interval is fine at the default period and wrong at every other one:
#: at `TICK_MIN_US` the window is 100 ms, and a mind pausing to think for a second
#: would have its own machine parked underneath it.
UNREACHABLE_TICKS = 100

#: Fraction of the backstop window the mind should aim to speak within. A quarter
#: leaves room for a slow round trip without making the keepalive chatty.
KEEPALIVE_FRACTION = 0.25


# --------------------------------------------------------------------------
# Body layouts.  Kept as data so tests, docs and the Rust side can be checked
# against one table rather than against prose.
#
# Each entry is a tuple of (field_name, struct_format_fragment).  "bytes" means
# a variable-length tail; "snapshot" means SNAPSHOT_LEN bytes of register file;
# "regsets" means the u16/u16/u64 triples used by `run`.
# --------------------------------------------------------------------------

CMD_BODY: dict[Verb, tuple[tuple[str, str], ...]] = {
    Verb.PEEK: (("addr", "u64"), ("length", "u32")),
    Verb.POKE: (("addr", "u64"), ("length", "u32"), ("data", "bytes")),
    Verb.REGS: (("hart", "u32"),),
    Verb.RUN: (("hart", "u32"), ("priv", "u8"), ("_pad", "u8"),
               ("nsets", "u16"), ("sets", "regsets")),
    Verb.PARK: (("hart", "u32"),),
    Verb.ROUTE: (("vec", "u16"), ("kind", "u8"), ("priv", "u8"), ("pc", "u64")),
    Verb.TICK: (("period_us", "u32"),),
    Verb.SYSREG: (("hart", "u32"), ("csr", "u16"), ("rw", "u8"),
                  ("_pad", "u8"), ("value", "u64")),
    # Both fields or neither.  Neither means only the port may activate; both
    # name the one hart that may also `become` locally, and for how long.
    Verb.PREPARE: (("constructor", "u32"), ("lifetime_us", "u32")),
    Verb.ACTIVATE: (("capability", "u64"), ("descriptor", "bytes")),
    Verb.ACK: (("generation", "u64"),),
    Verb.FINALIZE: (("generation", "u64"),),
}

REPLY_BODY: dict[Verb, tuple[tuple[str, str], ...]] = {
    Verb.PEEK: (("data", "bytes"),),
    Verb.POKE: (),
    Verb.REGS: (("snapshot", "snapshot"),),
    Verb.RUN: (),
    Verb.PARK: (("snapshot", "snapshot"),),
    Verb.ROUTE: (),
    Verb.TICK: (("period_us", "u32"),),
    Verb.SYSREG: (("value", "u64"),),
    Verb.PREPARE: (("generation", "u64"), ("capability", "u64")),
    Verb.ACTIVATE: (),
    Verb.ACK: (),
    Verb.FINALIZE: (),
}

EVENT_BODY: dict[Event, tuple[tuple[str, str], ...]] = {
    # `hello` carries a *pointer* to the device tree, not the blob: the DTB is
    # larger than MAX_BODY and the mind can `peek` it.  Keeping it out of the
    # frame also keeps the gate from having to know what a DTB is (§9).
    Event.HELLO: (
        ("proto_ver", "u16"), ("gate_ver", "u16"),
        ("nharts", "u32"), ("boot_hart", "u32"), ("_pad", "u32"),
        ("gate_start", "u64"), ("gate_len", "u64"),
        ("dtb_addr", "u64"), ("dtb_len", "u32"), ("tick_us", "u32"),
    ),
    Event.TRAP: (
        ("hart", "u32"), ("_pad", "u32"),
        ("cause", "u64"), ("tval", "u64"), ("epc", "u64"),
        ("snapshot", "snapshot"),
    ),
    Event.IRQ: (("n", "u32"), ("hart", "u32")),
    Event.TICK: (("count", "u64"), ("running_mask", "u64")),
}

NAK_BODY: tuple[tuple[str, str], ...] = (("detail", "u64"),)

#: Verbs whose *effect* is a state change the transcript must be able to replay
#: byte-for-byte.  (peek/regs are observations; the rest mutate the world.)
MUTATING = frozenset({
    Verb.POKE, Verb.RUN, Verb.PARK, Verb.ROUTE, Verb.TICK, Verb.SYSREG,
    Verb.PREPARE, Verb.ACTIVATE, Verb.ACK, Verb.FINALIZE,
})

#: Verbs whose *reply* reports observed machine state rather than a function of
#: the command.  This is a different question from `MUTATING` and `park` is why:
#: parking a hart is unambiguously a mutation, but the register file it hands
#: back is wherever that hart happened to be when the interrupt landed.  A hart
#: spinning in `wfi; j -4` is at one of two addresses depending on host timing,
#: and no amount of `-icount` fixes that, because the moment the operator decides
#: to park is on the *mind's* clock.
#:
#: DESIGN.md §16 states the limit plainly: "The transcript replays *operations*
#: exactly; *decisions* may not replay." So a replay must re-execute every
#: mutation and may only compare the results that are actually reproducible.
#: Getting this wrong in either direction is bad: comparing observations makes
#: honest replays fail, and not comparing mutations makes broken ones pass.
RESULT_IS_OBSERVATION = frozenset({Verb.PEEK, Verb.REGS, Verb.PARK})


def verb_name(op: int) -> str:
    try:
        return Verb(op).name.lower()
    except ValueError:
        return f"verb:0x{op:02x}"


def event_name(op: int) -> str:
    try:
        return Event(op).name.lower()
    except ValueError:
        return f"event:0x{op:02x}"
