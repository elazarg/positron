"""The verb API — backend-agnostic (PLAN.md §1).

The same core eight verbs drive QEMU's gdbstub at M0 and the real gate port from
M1 on; Stage II adds four transition verbs on capable backends. Nothing above
this layer — the MCP server, the CLI, planner0, the
benchmark, the transcript — knows which backend it is talking to.

A backend advertises what it can actually do via `Rig.capabilities`.  M0's
puppet cannot `route` or `tick`, and says so; callers get `VerbUnsupported`
rather than a fiction, and the transcript records the refusal.  That honesty is
the point: PLAN.md M0 item 4 requires the unsupported verbs be "recorded as
such".
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Callable, Mapping

from ..become import WorldDescriptor
from ..protocol import schema
from ..protocol.codec import Snapshot
from ..protocol.schema import GRANT_DEFAULT_US, Nak, Priv, RouteKind


class _RigFailure(Exception):
    # An acknowledged prefix is a lower bound. The failing frame may itself
    # have taken effect, in particular when its reply was lost.
    poke_progress: tuple[int, int] | None = None

    def __str__(self) -> str:
        message = super().__str__()
        if self.poke_progress is None:
            return message
        done, requested = self.poke_progress
        return f"partial poke, {done} of {requested} bytes acknowledged. {message}"


class VerbError(_RigFailure):
    """A verb was refused.  Carries the gate's mechanical reason."""

    def __init__(self, reason: Nak, message: str = "", detail: int = 0):
        super().__init__(message or reason.name.lower())
        self.reason = reason
        self.detail = detail

    def report(self) -> str:
        state = "PARTIAL" if self.poke_progress else "REFUSED"
        return f"{state} ({self.reason.name.lower()}): {self}"


class VerbUnsupported(VerbError):
    """This backend cannot perform this verb at all."""

    def __init__(self, verb: str, backend: str):
        super().__init__(Nak.UNSUPPORTED, f"{verb} is unsupported on backend {backend!r}")
        self.verb = verb
        self.backend = backend


class RigClosed(_RigFailure):
    """The machine went away (QEMU exited, port dropped)."""


# --------------------------------------------------------------------------
# Values crossing the API
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RouteTarget:
    """`route`'s second argument: back to the port, or straight into a reflex."""

    kind: RouteKind
    pc: int = 0
    priv: Priv = Priv.S

    @classmethod
    def port(cls) -> "RouteTarget":
        return cls(RouteKind.PORT)

    @classmethod
    def direct(cls, pc: int, priv: Priv = Priv.S) -> "RouteTarget":
        return cls(RouteKind.DIRECT, pc, priv)

    def to_json(self) -> dict:
        if self.kind is RouteKind.PORT:
            return {"kind": "port"}
        return {"kind": "direct", "pc": self.pc, "priv": int(self.priv)}

    @classmethod
    def from_json(cls, d: Mapping) -> "RouteTarget":
        if d["kind"] == "port":
            return cls.port()
        return cls.direct(d["pc"], Priv(d.get("priv", 1)))


@dataclass(frozen=True)
class Hello:
    """The gate's opening event: what the machine is, before any decision.

    Note the device tree is a *pointer*, not a blob (see schema.EVENT_BODY):
    the mind peeks and parses it.  The gate never learns what a DTB is.
    """

    proto_ver: int
    gate_ver: int
    nharts: int
    boot_hart: int
    gate_start: int
    gate_len: int
    dtb_addr: int
    dtb_len: int
    tick_us: int
    backend: str = "unknown"

    def to_json(self) -> dict:
        return dict(self.__dict__)


@dataclass(frozen=True)
class Event:
    """A gate -> mind event, uniformly shaped for the transcript."""

    name: str  # "hello" | "trap" | "irq" | "tick" | backend-specific
    fields: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        out = {"event": self.name}
        for k, v in self.fields.items():
            out[k] = v.to_json() if isinstance(v, Snapshot) else v
        return out


@dataclass(frozen=True)
class TransitionIdentity:
    """The fresh identity allocated by `prepare`, before bytes are sealed."""

    generation: int
    capability: int

    def to_json(self) -> dict:
        return {"generation": self.generation, "capability": self.capability}


# --------------------------------------------------------------------------
# Capabilities
# --------------------------------------------------------------------------

CAP_PEEK = "peek"
CAP_POKE = "poke"
CAP_REGS = "regs"
CAP_RUN = "run"
CAP_PARK = "park"
CAP_ROUTE = "route"
CAP_TICK = "tick"
CAP_SYSREG = "sysreg"
CAP_PREPARE = "prepare"
CAP_ACTIVATE = "activate"
CAP_ACK = "ack"
CAP_FINALIZE = "finalize"
#: Not a verb: the workshop's reset button (PLAN.md M0 item 5).  Available on
#: the puppet, and on any backend that can power-cycle the machine.
CAP_RESET = "reset"
#: The backend can deliver `trap` events without the mind polling for them.
CAP_TRAP_EVENTS = "trap-events"

ALL_VERB_CAPS = (
    CAP_PEEK, CAP_POKE, CAP_REGS, CAP_RUN, CAP_PARK, CAP_ROUTE, CAP_TICK, CAP_SYSREG,
    CAP_PREPARE, CAP_ACTIVATE, CAP_ACK, CAP_FINALIZE,
)


# --------------------------------------------------------------------------
# The interface
# --------------------------------------------------------------------------


class Rig(abc.ABC):
    """A machine the operator can act on. Stage I has eight verbs; Stage II twelve."""

    #: Short backend identity, e.g. "puppet-qemu-rsp" or "gateport-uart".
    name: str = "rig"
    #: Subset of the CAP_* constants this backend really implements.
    capabilities: frozenset[str] = frozenset()
    #: Largest independent poke call, if the backend splits larger ones.
    poke_limit: int | None = None

    # -- lifecycle ---------------------------------------------------------

    @abc.abstractmethod
    def hello(self) -> Hello:
        """The machine as it is at power-on, before any operator decision."""

    def close(self) -> None:
        """Release the machine.  Idempotent."""

    def reset(self) -> Hello:
        """Power-cycle back to the `hello` state.  The workshop's reset button."""
        raise VerbUnsupported("reset", self.name)

    def set_event_sink(self, sink: Callable[[Event], None] | None) -> bool:
        """Observe events when the backend ingests them.

        Backends without an asynchronous receive queue return ``False`` and keep
        the ordinary ``poll_events`` behavior.  A queued transport can opt in so
        a transcriber does not lose an event merely because the session closed
        before the caller explicitly drained it.
        """
        return False

    # -- the Stage-I verbs -------------------------------------------------

    @abc.abstractmethod
    def peek(self, addr: int, length: int) -> bytes:
        """Read physical memory / MMIO."""

    @abc.abstractmethod
    def poke(self, addr: int, data: bytes) -> None:
        """Write physical memory / MMIO."""

    @abc.abstractmethod
    def regs(self, hart: int) -> Snapshot:
        """Register file of a parked or frozen hart."""

    @abc.abstractmethod
    def run(self, hart: int, pc: int, regs: Mapping[str, int] | None = None,
            priv: Priv = Priv.M) -> None:
        """Unpark a hart into the given state at the given privilege."""

    @abc.abstractmethod
    def park(self, hart: int) -> Snapshot:
        """Force a hart back to the gate; return its state."""

    def route(self, vec: int, target: RouteTarget) -> None:
        """Bind a trap/IRQ vector to the port or to an installed reflex."""
        raise VerbUnsupported("route", self.name)

    def tick(self, period_us: int) -> int:
        """Adjust the sovereignty watchdog inside its clamp; return the actual."""
        raise VerbUnsupported("tick", self.name)

    def sysreg(self, csr: int | str, rw: str = "r", value: int | None = None,
               hart: int = 0) -> int:
        """Privileged register access not reachable by `poke`."""
        raise VerbUnsupported("sysreg", self.name)

    def prepare(self, constructor: int | None = None,
                lifetime_us: int = GRANT_DEFAULT_US) -> TransitionIdentity:
        """Allocate one fresh successor generation and linear capability.

        With no `constructor` only the operator's own `activate` can use the
        identity. Naming a hart grants that hart, in the PMP world it holds at
        this moment and for `lifetime_us`, the right to invoke the local
        `become`. The capability is a small sequential number, not a secret:
        the grant, not the number, is the authority. Any other caller of the
        local aperture freezes with `tval = Nak.UNAUTHORIZED`.
        """
        raise VerbUnsupported("prepare", self.name)

    def activate(self, capability: int, descriptor: WorldDescriptor) -> None:
        """Seal a structurally valid descriptor and enter its provisional world."""
        raise VerbUnsupported("activate", self.name)

    def ack(self, generation: int) -> None:
        """End the provisional successor's rollback window."""
        raise VerbUnsupported("ack", self.name)

    def finalize(self, generation: int) -> None:
        """Release the acknowledged predecessor."""
        raise VerbUnsupported("finalize", self.name)

    # -- events ------------------------------------------------------------

    @abc.abstractmethod
    def poll_events(self, timeout: float = 0.0) -> list[Event]:
        """Drain pending gate -> mind events.  Never blocks longer than `timeout`."""

    # -- convenience, implemented once for every backend -------------------

    def supports(self, cap: str) -> bool:
        return cap in self.capabilities

    def peek_chunked(self, addr: int, length: int,
                     chunk: int = schema.MAX_PAYLOAD) -> bytes:
        """`peek` a region larger than one frame, transparently.

        A backend that returns fewer bytes than asked is a broken backend, and the
        loop must say so rather than spin: this is reachable straight from the
        agent's own `peek` tool, so an infinite loop here hangs the operator with
        no diagnosis.
        """
        out = bytearray()
        while len(out) < length:
            n = min(chunk, length - len(out))
            got = self.peek(addr + len(out), n)
            if not got:
                raise VerbError(
                    Nak.BAD_LENGTH,
                    f"{self.name} returned 0 of {n} bytes at 0x{addr + len(out):x}; "
                    f"a short peek cannot be retried into progress",
                )
            out += got
        return bytes(out)

    def poke_chunked(self, addr: int, data: bytes,
                     chunk: int = schema.MAX_PAYLOAD) -> None:
        if self.poke_limit is not None:
            chunk = min(chunk, self.poke_limit)
        if chunk <= 0:
            raise ValueError("poke chunk must be positive")
        for off in range(0, len(data), chunk):
            try:
                self.poke(addr + off, data[off : off + chunk])
            except _RigFailure as exc:
                if off:
                    exc.poke_progress = (off, len(data))
                raise

    def unsupported(self, verb: str) -> VerbUnsupported:
        return VerbUnsupported(verb, self.name)


def reg_sets(pc: int, regs: Mapping[str, int] | None) -> list[tuple[int, int]]:
    """Turn `run`'s (pc, {name: value}) into the wire's (reg_id, value) list."""
    sets: list[tuple[int, int]] = [(schema.REG_PC, pc)]
    for name, val in (regs or {}).items():
        if name == "pc":
            sets[0] = (schema.REG_PC, val)
            continue
        if name not in schema.XREGS:
            raise VerbError(Nak.BAD_ARGS, f"unknown register {name!r}")
        idx = schema.XREGS.index(name)
        if idx == 0:
            raise VerbError(Nak.BAD_ARGS, "x0 is hardwired to zero")
        sets.append((idx, val))
    return sets
