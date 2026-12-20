"""`TranscribingRig` — the wrapper that makes DESIGN.md §2.4 true.

Every verb the mind issues passes through here on its way to a real backend,
and leaves a record behind.  Two properties matter more than anything else in
this file:

1. **It follows the backend's call boundaries.** A multi-frame poke is
   split at the same offsets as on the bare rig, so an interrupted transfer
   still leaves records for every acknowledged chunk. Return values are
   returned by identity, and exceptions are re-raised as the same object.  A
   wrapper that altered behaviour under observation would invalidate every
   measurement taken through it — the transcript would describe a machine that
   was never run.
2. **Refusals are recorded.**  A backend that cannot `route` raises
   `VerbUnsupported`; that produces a record with ok=False and error
   "unsupported", not a missing record.  PLAN.md M0 item 4 requires exactly
   this, and a history with holes in it is not a history.

The record is written *after* the inner call returns, because a record asserts
what happened, and before the call nothing has.  The cost is that a harness
killed mid-verb loses that one record while the machine may already have been
mutated; the transcript's last line is therefore a lower bound on what the
machine underwent, never an upper one.  Callers who need the stronger property
should `park` before doing anything they cannot afford to lose.

The one place this wrapper does change what the caller sees is when the
transcript itself cannot be written (full disk, closed file, an argument that
is not JSON-encodable): the write raises after the verb has already taken
effect.  That is deliberate.  A session that can no longer record what it is
doing to the machine should stop loudly rather than continue blind, and the
exception is plainly not a `VerbError`, so a caller can tell the two apart.

`poll_events` is deliberately not recorded as a command: *when* the mind chose
to drain the queue is not replayable and not interesting, while the events
themselves are, and each becomes an `evt` record.

A `hello` event is recorded like any other, with one exception.  A backend that
reports events as it ingests them shows this wrapper the `hello` frame that its
own `hello()` or `reset()` is waiting for; that one is the command's result and
is recorded there.  Every other `hello` is the machine announcing itself
unasked (the gate rebooted, the board was power-cycled) and becomes an `evt`
record, because a reboot nobody recorded is exactly the kind of history a later
reader cannot reconstruct.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from ..become import WorldDescriptor
from ..protocol.codec import Snapshot
from ..protocol.schema import GRANT_DEFAULT_US, Priv
from ..transcript.writer import Transcript, TranscriptError
from .api import (
    Event,
    Hello,
    Rig,
    RigClosed,
    RouteTarget,
    TransitionIdentity,
    VerbError,
    VerbUnsupported,
)


class TranscribingRig(Rig):
    """A `Rig` that forwards every verb to `inner` and writes down all of it."""

    def __init__(self, inner: Rig, transcript: Transcript,
                 *, record_events: bool = True, close_transcript: bool = False) -> None:
        self.inner = inner
        self.poke_limit = getattr(inner, "poke_limit", None)
        self.transcript = transcript
        self.record_events = record_events
        self.close_transcript = close_transcript
        self._noted_close = False
        self._observed: list[Event] = []
        #: True while a `hello`/`reset` is in flight and has not yet been shown
        #: the `hello` frame it is waiting for.
        self._awaiting_hello = False
        self._has_event_sink = inner.set_event_sink(self._observe_event)

    def _observe_event(self, event: Event) -> None:
        # `hello()` already records the opening event as its result, and the
        # backend consumes that one frame while bootstrapping the connection.
        # Only that one: a later `hello` is a reboot, and a reboot is history.
        if event.name == "hello" and self._awaiting_hello:
            self._awaiting_hello = False
            return
        self._observed.append(event)

    def _handshake(self, name: str, thunk: Callable[[], Any]) -> Any:
        """Run `hello` or `reset`, which consume the machine's opening frame."""
        self._awaiting_hello = True
        try:
            return self._call(name, {}, thunk)
        finally:
            self._awaiting_hello = False

    def _flush_observed(self) -> None:
        pending, self._observed = self._observed, []
        if self.record_events:
            for event in pending:
                self.transcript.event(event.name, event.fields)

    # -- identity passes straight through ----------------------------------

    @property
    def name(self) -> str:  # type: ignore[override]
        return self.inner.name

    @property
    def capabilities(self) -> frozenset[str]:  # type: ignore[override]
        return self.inner.capabilities

    # -- the recording itself ----------------------------------------------

    def _call(self, name: str, args: dict, thunk: Callable[[], Any]) -> Any:
        """Run one verb, record its outcome, and hand back exactly what it gave."""
        try:
            result = thunk()
        except VerbUnsupported as exc:
            self.transcript.cmd(name, args, ok=False, error="unsupported",
                                meta={"backend": self.inner.name, "message": str(exc)})
            self._flush_observed()
            raise
        except VerbError as exc:
            self.transcript.cmd(name, args, ok=False, error=exc.reason.name.lower(),
                                meta={"detail": exc.detail, "message": str(exc)})
            self._flush_observed()
            raise
        except RigClosed as exc:
            # The machine went away mid-verb.  The last thing a transcript can
            # honestly say is *when* it went away.
            self.transcript.cmd(name, args, ok=False, error="rig-closed",
                                meta={"message": str(exc)})
            self._flush_observed()
            raise
        except Exception as exc:
            # Not a refusal — a broken backend.  Still history.
            self.transcript.cmd(name, args, ok=False, error="exception",
                                meta={"type": type(exc).__name__, "message": str(exc)})
            self._flush_observed()
            raise
        self.transcript.cmd(name, args, result=result)
        self._flush_observed()
        return result

    # -- lifecycle ---------------------------------------------------------

    def hello(self) -> Hello:
        return self._handshake("hello", self.inner.hello)

    def reset(self) -> Hello:
        return self._handshake("reset", self.inner.reset)

    def close(self) -> None:
        try:
            self.inner.close()
        finally:
            if self._has_event_sink:
                try:
                    self._flush_observed()
                except TranscriptError:
                    pass
                self.inner.set_event_sink(None)
                self._has_event_sink = False
            if not self._noted_close:
                self._noted_close = True
                try:
                    self.transcript.note("rig closed", backend=self.inner.name)
                except TranscriptError:
                    pass  # the transcript was closed first; `close` stays idempotent
            if self.close_transcript:
                self.transcript.close()

    # -- the Stage-I verbs -------------------------------------------------

    def peek(self, addr: int, length: int) -> bytes:
        return self._call("peek", {"addr": addr, "length": length},
                          lambda: self.inner.peek(addr, length))

    def poke(self, addr: int, data: bytes) -> None:
        if self.poke_limit is not None and len(data) > self.poke_limit:
            return self.poke_chunked(addr, data, self.poke_limit)
        return self._call("poke", {"addr": addr, "data": data},
                          lambda: self.inner.poke(addr, data))

    def regs(self, hart: int) -> Snapshot:
        return self._call("regs", {"hart": hart}, lambda: self.inner.regs(hart))

    def run(self, hart: int, pc: int, regs: Mapping[str, int] | None = None,
            priv: Priv = Priv.M) -> None:
        args = {"hart": hart, "pc": pc, "regs": dict(regs or {}), "priv": int(priv)}
        return self._call("run", args, lambda: self.inner.run(hart, pc, regs, priv))

    def park(self, hart: int) -> Snapshot:
        return self._call("park", {"hart": hart}, lambda: self.inner.park(hart))

    def route(self, vec: int, target: RouteTarget) -> None:
        return self._call("route", {"vec": vec, "target": target.to_json()},
                          lambda: self.inner.route(vec, target))

    def tick(self, period_us: int) -> int:
        return self._call("tick", {"period_us": period_us},
                          lambda: self.inner.tick(period_us))

    def sysreg(self, csr: int | str, rw: str = "r", value: int | None = None,
               hart: int = 0) -> int:
        args = {"csr": csr, "rw": rw, "value": value, "hart": hart}
        return self._call("sysreg", args,
                          lambda: self.inner.sysreg(csr, rw, value, hart))

    def prepare(self, constructor: int | None = None,
                lifetime_us: int = GRANT_DEFAULT_US) -> TransitionIdentity:
        # A remote-only prepare records `{}` exactly as it always has, so old
        # transcripts and new ones spell the same command the same way.
        if constructor is None:
            return self._call("prepare", {}, self.inner.prepare)
        args = {"constructor": constructor, "lifetime_us": lifetime_us}
        return self._call(
            "prepare", args, lambda: self.inner.prepare(constructor, lifetime_us))

    def activate(self, capability: int, descriptor: WorldDescriptor) -> None:
        args = {"capability": capability, "descriptor": descriptor.to_json()}
        return self._call(
            "activate",
            args,
            lambda: self.inner.activate(capability, descriptor),
        )

    def ack(self, generation: int) -> None:
        return self._call("ack", {"generation": generation},
                          lambda: self.inner.ack(generation))

    def finalize(self, generation: int) -> None:
        return self._call("finalize", {"generation": generation},
                          lambda: self.inner.finalize(generation))

    # -- events ------------------------------------------------------------

    def poll_events(self, timeout: float = 0.0) -> list[Event]:
        events = self.inner.poll_events(timeout)
        if self._has_event_sink:
            self._flush_observed()
        elif self.record_events:
            for ev in events:
                self.transcript.event(ev.name, ev.fields)
        return events
