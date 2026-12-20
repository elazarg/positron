"""The real port — framed verbs over the gate's UART (M1).

This is the backend the design is actually about. Everything the mind does here
crosses a 20-byte-framed wire to 1.8 kloc of machine-resident Rust that
executes verbs and forwards events, and there is nothing else on the machine.

What changes from the M0 puppet, and why it matters:

* `route` and `tick` **work**. The puppet had to refuse both, so M0 could not
  demonstrate the sovereignty invariant at all; here the watchdog is real, on the
  machine, in M-mode, and a hostile S-mode reflex cannot mask it.
* A trap event arrives because the *gate* froze the context, not because the
  harness planted a breakpoint. The mind is talking to the machine rather than to
  a debugger pretending to be one.
* `run(priv=M)` is refused with `Nak.SOVEREIGNTY`. Under the recoverable
  constitution the gate will not place a hart at M-mode, because M-mode code can
  mask the gate out of existence. See `gate/src/harts.rs`.

The transport is deliberately dull: one outstanding command at a time, a
monotonic tag, and events queued as they arrive. Pipelining would buy latency the
mind cannot use — it decides in milliseconds — and would cost the one thing the
transcript needs, which is an unambiguous order.
"""

from __future__ import annotations

import os
import select
import socket
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from typing import Callable, Iterator, Mapping, Protocol

from ..become import WorldDescriptor
from ..protocol import codec, schema
from ..protocol.codec import Frame, FrameDecoder, Snapshot
from ..protocol.schema import Kind, Nak, Priv, Verb
from ..verbs.api import (
    ALL_VERB_CAPS,
    CAP_RESET,
    CAP_TRAP_EVENTS,
    Event,
    Hello,
    Rig,
    RigClosed,
    RouteTarget,
    TransitionIdentity,
    VerbError,
    reg_sets,
)
from .machine import Machine, MachineConfig

#: What a flattened device tree may claim as its own size before the mind
#: declines to read it. The header is machine data: believing a `totalsize` of
#: 0xffffffff means a million 4 KiB round trips and four gigabytes held in the
#: harness, on the word of eight bytes nothing has checked. The puppet applies
#: the same bounds (`puppet.py::_find_dtb`).
DTB_MIN_LEN = 64
DTB_MAX_LEN = 1 << 20


class UnknownNak(int):
    """A refusal reason this harness has no name for.

    The gate is allowed to be newer than the harness. `VerbError.reason` is
    read through `.name` by the transcript, the shell and replay, so this
    stands where a `Nak` would and says `unknown_nak_<n>` instead of borrowing
    the name of a reason the gate did not give.
    """

    @property
    def name(self) -> str:
        return f"UNKNOWN_NAK_{int(self)}"

    @property
    def value(self) -> int:
        return int(self)

    def __repr__(self) -> str:
        return f"<UnknownNak {int(self)}>"


class _Wire(Protocol):
    def settimeout(self, timeout: float | None) -> None: ...
    def sendall(self, data: bytes) -> None: ...
    def recv(self, length: int) -> bytes: ...
    def close(self) -> None: ...


@dataclass
class GatePortConfig:
    machine: MachineConfig = field(default_factory=MachineConfig)
    workdir: str | None = None
    #: Where the gate image is. Built by `tools/build.py gate`.
    kernel: str | None = None
    #: How long to wait for a reply before deciding the machine is not answering.
    timeout: float = 10.0
    #: A POSIX tty carrying the physical gate protocol.  When absent, launch the
    #: QEMU workshop and connect to its Unix serial socket.
    serial_path: str | None = None
    baud: int = 115200
    #: Send something harmless if the port has been quiet this long, so the gate's
    #: unreachable-operator backstop (DESIGN.md §3) does not fire on a merely
    #: *quiet* operator. This is an obligation the gate places on the mind, and it
    #: is the only one.
    #:
    #: `None` means **derive it from the watchdog period the gate reported**, which
    #: is the only correct answer: the backstop window is `tick_us ×
    #: UNREACHABLE_TICKS`, so a fixed interval is right at one period and wrong at
    #: every other. At `TICK_MIN_US` the window is 100 ms, and a hardcoded 2 s
    #: keepalive would have the gate park the machine while the mind was mid-thought.
    #: Set a number to override; set 0 to disable (and then expect the backstop).
    keepalive_s: float | None = None
    #: How many watchdog periods of silence mean the machine is gone rather than
    #: busy.  Zero disables the check.
    liveness_factor: float = 40.0


class GatePortRig(Rig):
    name = "gateport-uart"
    poke_limit = schema.MAX_PAYLOAD

    def __init__(self, cfg: GatePortConfig | None = None):
        self.cfg = cfg or GatePortConfig()
        # Every verb, for the first time in the project.
        caps = set(ALL_VERB_CAPS) | {CAP_TRAP_EVENTS}
        if self.cfg.serial_path is None:
            caps.add(CAP_RESET)
        self.capabilities = frozenset(caps)
        if self.cfg.serial_path is not None:
            self.name = "gateport-serial"
        self._machine: Machine | None = None
        self._sock: _Wire | None = None
        self._scratch: tempfile.TemporaryDirectory[str] | None = None
        self._dec = FrameDecoder()
        self._frame_deadline: float | None = None
        self._events: list[Event] = []
        self._tag = 0
        self._hello: Hello | None = None
        self._last_sent = 0.0
        self._log = None
        self._dtb: object | None = None
        self._last_tick = 0.0
        self._event_sink: Callable[[Event], None] | None = None
        #: The delivery queue is appended to by whichever thread is pumping and
        #: handed over by whichever thread polls; those need not be the same.
        self._events_lock = threading.Lock()
        #: Keepalive reads, counted three ways so a lease is evidence rather
        #: than hope: sent, answered by the gate, and given up on.
        self._keepalives = 0
        self._ka_sent = 0
        self._ka_unanswered = 0
        #: Tag of the one keepalive read still waiting for its answer, if any.
        self._ka_tag: int | None = None
        self._ka_deadline = 0.0
        self._last_answer = 0.0
        self._dtb_problem: str | None = None
        #: One port, one conversation at a time. Reentrant because a verb's
        #: own frame pump legitimately re-enters from the same thread.
        self._port_lock = threading.RLock()

    # -- lifecycle ---------------------------------------------------------

    @classmethod
    def launch(cls, cfg: GatePortConfig | None = None) -> "GatePortRig":
        rig = cls(cfg)
        rig.hello()
        return rig

    def _workdir(self, prefix: str) -> str:
        if self.cfg.workdir:
            return self.cfg.workdir
        if self._scratch is None:
            self._scratch = tempfile.TemporaryDirectory(prefix=prefix)
        return self._scratch.name

    @property
    def machine(self) -> Machine:
        if self.cfg.serial_path is not None:
            raise RigClosed("a physical serial gate has no host-managed QEMU machine")
        if self._machine is None:
            kernel = self.cfg.kernel or self.cfg.machine.kernel or _default_gate()
            mcfg = MachineConfig(
                machine=self.cfg.machine.machine,
                cpu=self.cfg.machine.cpu,
                harts=self.cfg.machine.harts,
                memory_mb=self.cfg.machine.memory_mb,
                icount_shift=None,
                bios=None,
                kernel=kernel,
                extra_args=self.cfg.machine.extra_args,
                qemu=self.cfg.machine.qemu,
                exit_with_parent=self.cfg.machine.exit_with_parent,
                serial="socket",
                paused=True,
            )
            self._machine = Machine(mcfg, self._workdir("positron-gate-"))
            self._machine.start()
        return self._machine

    def hello(self) -> Hello:
        if self._hello is None:
            try:
                self._hello = self._boot()
            except BaseException:
                # launch() and __enter__ both fail before the caller owns us.
                self.close()
                raise
        return self._hello

    def _boot(self) -> Hello:
        if self.cfg.serial_path is not None:
            return self._boot_serial()

        m = self.machine
        # Connect *before* releasing the machine: the gate sends `hello` as soon
        # as it can talk, and a harness that attached afterwards would have
        # missed the only description of the machine it is ever given.
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(m.serial_sock_path)
                s.settimeout(0.05)
                self._sock = s
                break
            except (FileNotFoundError, ConnectionRefusedError, OSError):
                s.close()  # one socket per attempt, closed on the way out
                time.sleep(0.02)
        if self._sock is None:
            raise RigClosed(f"no serial socket at {m.serial_sock_path}")

        self._log = open(os.path.join(m.workdir, "port.bin"), "wb")
        m.qmp.execute("cont")

        frame = self._await_kind(Kind.EVENT, schema.Event.HELLO, self.cfg.timeout)
        f = codec.decode_event(schema.Event.HELLO, frame.body)
        return Hello(
            proto_ver=f["proto_ver"], gate_ver=f["gate_ver"], nharts=f["nharts"],
            boot_hart=f["boot_hart"], gate_start=f["gate_start"], gate_len=f["gate_len"],
            dtb_addr=f["dtb_addr"], dtb_len=f["dtb_len"], tick_us=f["tick_us"],
            backend=self.name,
        )

    def _boot_serial(self) -> Hello:
        from .ttywire import SerialWire

        assert self.cfg.serial_path is not None
        workdir = self._workdir("positron-metal-")
        os.makedirs(workdir, exist_ok=True)
        try:
            wire = SerialWire(self.cfg.serial_path, self.cfg.baud)
        except (OSError, ValueError) as exc:
            raise RigClosed(
                f"cannot open serial gate at {self.cfg.serial_path}: {exc}"
            ) from exc
        self._sock = wire
        wire.settimeout(0.05)
        self._log = open(os.path.join(workdir, "port.bin"), "wb")
        frame = self._await_kind(Kind.EVENT, schema.Event.HELLO, self.cfg.timeout)
        f = codec.decode_event(schema.Event.HELLO, frame.body)
        return Hello(
            proto_ver=f["proto_ver"], gate_ver=f["gate_ver"], nharts=f["nharts"],
            boot_hart=f["boot_hart"], gate_start=f["gate_start"], gate_len=f["gate_len"],
            dtb_addr=f["dtb_addr"], dtb_len=f["dtb_len"], tick_us=f["tick_us"],
            backend=self.name,
        )

    def reset(self) -> Hello:
        if self.cfg.serial_path is not None:
            raise RigClosed(
                "physical reset is not wired: leave this listener running, then "
                "cold-reset or power-cycle the board"
            )
        self.close()
        self._hello = None
        self._dec = FrameDecoder()
        self._frame_deadline = None
        with self._events_lock:
            self._events.clear()
        # Everything timed against the previous machine is void. A stale
        # `_last_tick` in particular would have the liveness check declare the
        # new machine dead for the old one's silence, on the first poll.
        self._last_tick = 0.0
        self._last_sent = 0.0
        self._last_answer = 0.0
        self._ka_tag = None
        return self.hello()

    def close(self) -> None:
        try:
            with ExitStack() as cleanup:
                if self._scratch is not None:
                    cleanup.callback(self._scratch.cleanup)
                if self._machine is not None:
                    cleanup.callback(self._machine.stop)
                if self._log is not None:
                    cleanup.callback(self._log.close)
                if self._sock is None:
                    return
                cleanup.callback(self._sock.close)
                if self._hello is None:
                    return
                # Ingest bytes already waiting in the host socket before it is
                # closed. An installed transcript sink observes these even when
                # the operator never issued a final `events` command.
                try:
                    self._pump(0.0)
                except RigClosed:
                    pass
        finally:
            self._sock = None
            self._log = None
            self._machine = None
            self._scratch = None

    def __enter__(self) -> "GatePortRig":
        self.hello()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def set_event_sink(self, sink: Callable[[Event], None] | None) -> bool:
        self._event_sink = sink
        return True

    # -- the wire ----------------------------------------------------------

    def _send(self, verb: Verb, body: bytes) -> int:
        if self._sock is None:
            raise RigClosed("the port is closed")
        self._tag = (self._tag + 1) & 0xFFFF_FFFF
        frame = codec.encode_frame(Kind.CMD, int(verb), self._tag, body)
        try:
            self._sock.sendall(frame)
        except OSError as exc:
            raise RigClosed(f"the port dropped: {exc}") from exc
        if self._log is not None:
            self._log.write(b">" + frame)
        self._last_sent = time.monotonic()
        return self._tag

    def _readable_now(self) -> bool:
        """Whether a read would return at once. Unknown counts as yes."""
        fileno = getattr(self._sock, "fileno", None)
        if fileno is None:
            return True
        try:
            return bool(select.select([fileno()], [], [], 0)[0])
        except (OSError, ValueError):
            return True  # let the read itself say what is wrong with the port

    def _frames(self, data: bytes) -> list[Frame]:
        """Allow a whole frame's line time before searching a stalled body.

        Base the deadline on the first header. More bytes may be watchdog
        events arriving behind a torn reply and must not keep renewing it.
        """
        size = len(self._dec.buf) + len(data)
        frames = self._dec.feed(data)
        if len(self._dec.buf) < schema.HEADER_LEN:
            self._frame_deadline = None
        elif self._frame_deadline is None or len(self._dec.buf) != size:
            # A different header now leads the buffer. 8N1 takes ten bits
            # per byte. Leave headroom for scheduling and USB aggregation.
            line_s = 0.0
            if self.cfg.serial_path is not None:
                line_s = (schema.HEADER_LEN + schema.MAX_BODY) * 10 / self.cfg.baud
            budget = max(1.5 * line_s, min(0.75, self.cfg.timeout / 2))
            self._frame_deadline = time.monotonic() + budget
        elif time.monotonic() >= self._frame_deadline:
            recovered = self._dec.recover()
            if recovered:
                self._frame_deadline = None
                frames.extend(recovered)
        return frames

    def _pump(self, timeout: float, settling: bool = False) -> list[Frame]:
        """Read whatever the wire has, sorting events aside from replies.

        Returns as soon as a reply or refusal arrives, or after `timeout`. With
        `settling`, also as soon as the outstanding keepalive is answered.

        A read that returns nothing is not a timeout. Sockets and ttys say
        "the other end is gone" with a zero-length read, and treating that as
        quiet spins on a dead descriptor until the verb timeout and then
        reports that the machine did not answer, when in fact nobody was
        asked.
        """
        if self._sock is None:
            raise RigClosed("the port is closed")
        out: list[Frame] = []
        deadline = time.monotonic() + timeout
        while True:
            # The wire has a 50 ms transaction timeout. Even a zero-duration
            # poll would otherwise block until a heartbeat.
            data: bytes | None = None
            if timeout > 0 or self._readable_now():
                try:
                    data = self._sock.recv(65536)
                except (socket.timeout, TimeoutError, BlockingIOError):
                    pass
                except OSError as exc:
                    raise RigClosed(f"the port dropped: {exc}") from exc
            if data is not None and not data:
                raise RigClosed(
                    "the port dropped: the other end closed it (end of stream)")
            if data and self._log is not None:
                self._log.write(b"<" + data)
            for frame in self._frames(data or b""):
                if frame.kind is Kind.EVENT:
                    self._absorb(frame)
                elif frame.tag == self._ka_tag and (
                        frame.kind is Kind.NAK or
                        (frame.kind is Kind.REPLY and frame.op == Verb.SYSREG)):
                    # The gate answered a keepalive read. A refusal counts:
                    # the backstop asks whether the gate *heard* a frame.
                    self._ka_tag = None
                    self._keepalives += 1
                    self._last_answer = time.monotonic()
                else:
                    out.append(frame)
            if out or time.monotonic() >= deadline:
                return out
            if settling and self._ka_tag is None:
                return out

    def _absorb(self, frame: Frame) -> None:
        try:
            ev = schema.Event(frame.op)
        except ValueError:
            self._queue_event(Event("unknown-event", {"op": frame.op}))
            return
        try:
            fields = codec.decode_event(ev, frame.body)
        except Exception as exc:  # noqa: BLE001 - a short body is a wire problem
            # A truncated event body is a fact about the wire, not a Python error to
            # let escape as a bare struct.error nothing classifies.
            self._queue_event(Event("malformed-event", {
                "op": frame.op, "blen": len(frame.body), "error": str(exc)}))
            return
        if ev is schema.Event.TRAP:
            fields["cause_name"] = _cause_name(fields["cause"])
        elif ev is schema.Event.TICK:
            # Stamped when heard, not when somebody drains the queue: a lease
            # that renews without polling must not make the gate look dead.
            self._last_tick = time.monotonic()
        self._queue_event(Event(ev.name.lower(), fields))

    def _queue_event(self, event: Event) -> None:
        with self._events_lock:
            self._events.append(event)
        if self._event_sink is not None:
            self._event_sink(event)

    def _take_events(self) -> list[Event]:
        with self._events_lock:
            out, self._events = self._events, []
        return out

    def requeue_events(self, events: list[Event]) -> None:
        """Put back, at the head of the queue, events a helper took but did not use."""
        if events:
            with self._events_lock:
                self._events[0:0] = events

    def _await_kind(self, kind: Kind, op: int, timeout: float) -> Frame:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for frame in self._pump(0.2):
                if frame.kind is kind and frame.op == op:
                    return frame
            if kind is Kind.EVENT:
                with self._events_lock:
                    for i, ev in enumerate(self._events):
                        if ev.name == schema.Event(op).name.lower():
                            self._events.pop(i)
                            return Frame(kind, op, 0, codec.encode_event(
                                schema.Event(op),
                                **{k: v for k, v in ev.fields.items()
                                   if k != "cause_name"}))
        raise RigClosed(f"the gate never sent {schema.event_name(op)}")

    def _txn(self, verb: Verb, body: bytes = b""):
        """One command, one answer. Refusals come back as `VerbError`.

        Serialised against every other port user. The port is one 16550 with a
        request/response protocol on it, and two threads interleaving their
        frames on it does not corrupt a byte — it corrupts the *pairing*, so
        one caller consumes the other's answer and both eventually time out
        with `peek got no answer`. That has been the same bug three times: the
        ANSI display against the keepalive, the pixel-channel port going quiet,
        and the mind's commands against the keepalive. The rule was a comment
        enumerating who may touch the rig; it is now a lock, so a second user
        waits its turn instead of destroying the session.
        """
        with self._port_lock:
            return self._txn_locked(verb, body)

    def _txn_locked(self, verb: Verb, body: bytes = b""):
        # One outstanding command at a time, keepalives included: a read still
        # waiting for its answer is collected (or given up on) before the verb
        # goes out, so the two never share the gate's receive path.
        self._settle_keepalive(self.cfg.timeout)
        tag = self._send(verb, body)
        deadline = time.monotonic() + self.cfg.timeout
        while time.monotonic() < deadline:
            for frame in self._pump(0.2):
                if frame.tag != tag:
                    continue  # a straggler from a timed-out earlier command
                if frame.kind is Kind.NAK:
                    detail = codec.decode_nak(frame.body)
                    try:
                        reason = Nak(frame.op)
                    except ValueError:
                        # A gate that knows a reason this harness does not is newer
                        # than this harness. Say so rather than relabel it: a
                        # refusal reported as the wrong reason is worse than one
                        # reported as unknown.
                        raise VerbError(
                            UnknownNak(frame.op),  # type: ignore[arg-type]
                            f"{verb.name.lower()}: the gate refused with reason "
                            f"{frame.op}, which this harness does not know "
                            f"(detail 0x{detail:x})", detail) from None
                    raise VerbError(reason, _nak_text(verb, reason, detail), detail)
                if frame.kind is Kind.REPLY and frame.op == verb:
                    return codec.decode_reply(verb, frame.body)
        raise RigClosed(f"{verb.name.lower()} got no answer in {self.cfg.timeout}s")

    # -- the Stage-I verbs -------------------------------------------------

    def peek(self, addr: int, length: int) -> bytes:
        if length > schema.MAX_PAYLOAD:
            return self.peek_chunked(addr, length)
        return self._txn(Verb.PEEK, codec.encode_cmd(Verb.PEEK, addr=addr, length=length))

    def poke(self, addr: int, data: bytes) -> None:
        if len(data) > self.poke_limit:
            return self.poke_chunked(addr, data)
        self._txn(Verb.POKE, codec.encode_cmd(Verb.POKE, addr=addr, data=data))

    def regs(self, hart: int) -> Snapshot:
        return self._txn(Verb.REGS, codec.encode_cmd(Verb.REGS, hart=hart))

    def run(self, hart: int, pc: int, regs: Mapping[str, int] | None = None,
            priv: Priv = Priv.M) -> None:
        # `Priv.M`, matching `Rig.run`'s declared default and every other backend.
        # Defaulting to `Priv.S` here would make `rig.run(hart, pc)` behave
        # differently depending on whether it went through the transcribing wrapper
        # (which forwards an explicit `Priv.M` and gets `SOVEREIGNTY`) or straight
        # to the backend (which would run it in S-mode). A backend-agnostic API
        # whose defaults are not backend-agnostic is not one.
        sets = reg_sets(pc, regs)
        self._txn(Verb.RUN, codec.encode_cmd(Verb.RUN, hart=hart, priv=int(priv), sets=sets))

    def park(self, hart: int) -> Snapshot:
        return self._txn(Verb.PARK, codec.encode_cmd(Verb.PARK, hart=hart))

    def route(self, vec: int, target: RouteTarget) -> None:
        self._txn(Verb.ROUTE, codec.encode_cmd(
            Verb.ROUTE, vec=vec, kind=int(target.kind),
            priv=int(target.priv), pc=target.pc))

    def tick(self, period_us: int) -> int:
        got = self._txn(Verb.TICK, codec.encode_cmd(Verb.TICK, period_us=period_us))
        # The backstop window moved, so the derived keepalive must move with it.
        # Lowering the period without this is how a mind gets its own machine parked
        # underneath it while it is still talking.
        if self._hello is not None and got != self._hello.tick_us:
            self._hello = replace(self._hello, tick_us=got)
        return got

    def sysreg(self, csr: int | str, rw: str = "r", value: int | None = None,
               hart: int = 0) -> int:
        num = CSR_NUMBERS.get(csr) if isinstance(csr, str) else csr
        if num is None:
            raise VerbError(Nak.BAD_ARGS, f"unknown CSR name {csr!r}")
        if rw == "w" and value is None:
            # The puppet raises here; writing zero because the caller forgot the
            # value would be the worst of both worlds.
            raise VerbError(Nak.BAD_ARGS, "sysreg write needs a value")
        return self._txn(Verb.SYSREG, codec.encode_cmd(
            Verb.SYSREG, hart=hart, csr=num, rw=rw, value=value or 0))

    def prepare(self, constructor: int | None = None,
                lifetime_us: int = schema.GRANT_DEFAULT_US) -> TransitionIdentity:
        generation, capability = self._txn(
            Verb.PREPARE, codec.encode_cmd(
                Verb.PREPARE, constructor=constructor, lifetime_us=lifetime_us)
        )
        return TransitionIdentity(generation, capability)

    def activate(self, capability: int, descriptor: WorldDescriptor) -> None:
        self._txn(
            Verb.ACTIVATE,
            codec.encode_cmd(
                Verb.ACTIVATE,
                capability=capability,
                descriptor=descriptor.encode(),
            ),
        )

    def ack(self, generation: int) -> None:
        self._txn(
            Verb.ACK,
            codec.encode_cmd(Verb.ACK, generation=generation),
        )

    def finalize(self, generation: int) -> None:
        self._txn(
            Verb.FINALIZE,
            codec.encode_cmd(Verb.FINALIZE, generation=generation),
        )

    # -- events ------------------------------------------------------------

    def poll_events(self, timeout: float = 0.0) -> list[Event]:
        """Drain events, for at most `timeout` seconds (`Rig.poll_events`).

        Three things used to make that bound false, and each is closed here.

        * The keepalive was a full transaction, so a zero-timeout poll could
          wait the whole verb timeout for its answer. It is now sent and left:
          whichever pump next sees the answer counts it.
        * The port lock was taken unconditionally, so a poll queued behind
          another thread's verb. It now waits for the lock no longer than the
          poll itself may take, and otherwise hands over what is already
          queued. The thread holding the lock is talking to the gate, which is
          all a keepalive would have achieved.
        * A long poll sent one keepalive and then listened in silence, so
          `events 60` parked the machine it was watching. It now listens in
          slices and renews between them.
        """
        budget = max(0.0, timeout)
        deadline = time.monotonic() + budget
        # Holds the same lock as `_txn`: a poll reads frames off the very same
        # port a verb is waiting on an answer from.
        if budget > 0:
            locked = self._port_lock.acquire(timeout=budget)
        else:
            locked = self._port_lock.acquire(blocking=False)
        if not locked:
            return self._take_events()
        try:
            while True:
                self._keepalive()
                remaining = deadline - time.monotonic()
                self._pump(max(0.0, min(remaining, self._poll_slice())))
                if time.monotonic() >= deadline:
                    break
            out = self._take_events()
            self._check_liveness()
            return out
        finally:
            self._port_lock.release()

    def _poll_slice(self) -> float:
        """How long to listen before checking whether a keepalive is due."""
        interval = self.keepalive_interval
        if interval <= 0:
            return 0.2
        return max(0.005, min(0.2, interval / 2))

    def _check_liveness(self) -> None:
        """Notice that the machine has stopped talking.

        The heartbeat is the sovereignty invariant's pulse, and its *absence* is
        the only signal a mind gets that the gate is no longer there. Without this
        check a wedged gate looks exactly like a quiet one: `poll_events` returns
        `[]`, every verb times out one at a time, and nothing ever says the word
        "gone".

        Deliberately generous — `liveness_factor` periods, not one — because a
        heartbeat is emitted once per watchdog period by whichever hart gets there
        first, and a busy machine can be a little late.
        """
        if self._hello is None or not self._hello.tick_us or self.cfg.liveness_factor <= 0:
            return
        if self._last_tick == 0.0:
            self._last_tick = time.monotonic()
            return
        budget = (self._hello.tick_us / 1e6) * self.cfg.liveness_factor
        silent = time.monotonic() - self._last_tick
        if silent > budget:
            raise RigClosed(
                f"no watchdog tick for {silent:.1f}s (period {self._hello.tick_us} us, "
                f"allowed {budget:.1f}s). The gate has stopped serving the port: its "
                "heartbeat is the only evidence the machine is still there, and it "
                "has gone quiet."
            )

    @property
    def keepalive_interval(self) -> float:
        """How long the mind may stay quiet before the gate doubts it exists."""
        if self.cfg.keepalive_s is not None:
            return self.cfg.keepalive_s
        period_us = self._hello.tick_us if self._hello else schema.TICK_DEFAULT_US
        window = (period_us / 1e6) * schema.UNREACHABLE_TICKS
        return max(0.02, window * schema.KEEPALIVE_FRACTION)

    def _keepalive(self, force: bool = False) -> bool:
        """Keep the gate's unreachable-operator backstop from firing on silence.

        DESIGN.md §3 promises that "if the operator is unreachable for N ticks, all
        harts park and the machine waits". The gate cannot distinguish an operator
        that is gone from one that is merely thinking, so the mind has to say
        something occasionally.

        **It must be an observation, not a mutation.** `tick` would not do: it sets
        the watchdog period, and a mutation issued below the transcribing wrapper
        never appears in the transcript at all. That would contradict DESIGN.md §2
        claim 4 ("every mutation the machine ever underwent is a frame in the port
        transcript") and make replay non-reproducible, because how many were sent
        would depend on how long the mind happened to pause.

        `sysreg mhartid` is a read of a read-only register: it keeps the wire warm
        and changes nothing, so it is honest to leave out of the transcript.

        **It is sent, not awaited.** The answer is collected by whichever pump
        sees it next and counted then, so this never blocks its caller, and a
        read the gate did not answer is counted as unanswered instead of being
        swallowed. At most one is outstanding: a second is not sent until the
        first is answered or given up on, and no verb is sent across one.
        Returns whether a read went out. A port that cannot be written to is
        `RigClosed`, as it is for a verb.
        """
        if self._hello is None or self._sock is None:
            return False
        interval = self.keepalive_interval
        if interval <= 0 or self._keepalive_outstanding():
            return False
        if not force and time.monotonic() - self._last_sent < interval:
            return False
        self._ka_tag = self._send(Verb.SYSREG, codec.encode_cmd(
            Verb.SYSREG, hart=self._hello.boot_hart, csr=0xF14, rw="r", value=0))
        self._ka_sent += 1
        # One interval, not one verb timeout: at the default period the verb
        # timeout *is* the backstop window, and waiting that long on a frame
        # the wire dropped would spend the whole lease on one lost read.
        self._ka_deadline = time.monotonic() + min(self.cfg.timeout, max(interval, 0.05))
        return True

    def _keepalive_outstanding(self) -> bool:
        if self._ka_tag is None:
            return False
        if time.monotonic() >= self._ka_deadline:
            self._ka_tag = None
            self._ka_unanswered += 1
            return False
        return True

    def _settle_keepalive(self, wait: float) -> None:
        """Collect the outstanding keepalive answer, for at most `wait` seconds.

        With `wait` zero this takes only what has already arrived.
        """
        deadline = time.monotonic() + wait
        while self._keepalive_outstanding():
            remaining = deadline - time.monotonic()
            # Anything else that arrives here answers no command in flight: it
            # is a straggler from a verb that already timed out.
            self._pump(max(0.0, min(0.2, remaining)), settling=True)
            if remaining <= 0:
                return

    def renew_lease(self, wait: float | None = None) -> bool:
        """Say one harmless thing to the gate now; report whether it answered.

        The gate parks every hart when it hears no valid frame for
        `UNREACHABLE_TICKS` watchdog periods. That window is a lease the
        operator holds on the running machine, and every frame renews it. This
        is the explicit renewal, for a session that is alive but has nothing to
        say: an interactive shell waiting at its prompt, an MCP server waiting
        for its model. `IdleLease` calls it; it is counted in `lease_status`.

        `False` means no answer arrived within `wait` (by default, one
        keepalive interval): the read stays outstanding and is counted when it
        is answered or given up on. Disabled keepalives (`keepalive_s=0`) renew
        nothing, on purpose: that setting is how the backstop is demonstrated.
        """
        with self._port_lock:
            if self._hello is None or self._sock is None or self.keepalive_interval <= 0:
                return False
            answered = self._keepalives
            self._settle_keepalive(0.0)
            self._keepalive(force=True)
            self._settle_keepalive(self.cfg.timeout if wait is None else wait)
            return self._keepalives > answered

    @property
    def keepalive_count(self) -> int:
        """Keepalive reads the gate answered."""
        return self._keepalives

    @property
    def lease_window(self) -> float:
        """Seconds of operator silence after which the gate parks every hart."""
        period_us = self._hello.tick_us if self._hello else schema.TICK_DEFAULT_US
        return (period_us / 1e6) * schema.UNREACHABLE_TICKS

    def lease_status(self) -> dict:
        """The port's own count of keepalive reads: sent, answered, given up on."""
        return {
            "window_s": self.lease_window,
            "interval_s": self.keepalive_interval,
            "sent": self._ka_sent,
            "answered": self._keepalives,
            "unanswered": self._ka_unanswered,
            "outstanding": self._ka_tag is not None,
            "last_answer_age_s": (
                round(time.monotonic() - self._last_answer, 3)
                if self._last_answer else None),
        }

    @contextmanager
    def keepalive_while_idle(self) -> Iterator[None]:
        """Sustain the port while the caller is thinking outside the rig.

        Ordinary calls and ``poll_events`` already run ``_keepalive``. A model
        subprocess can spend seconds without making either call, which would let
        the unreachable-operator backstop park a healthy world mid-thought.
        This bounded helper polls from one background thread for exactly that
        idle interval.

        Concurrent rig operations are safe here: both this and `_txn` take the
        port lock, so a caller that issues them is serialised rather than
        corrupted. Asking callers not to would be a request rather than an
        invariant, and bugs walk through requests. What
        is worth choosing deliberately is whether to run this at all: a
        session that already talks to the rig keeps the port alive by doing so,
        and does not need a second thread doing it too.

        Semantic events observed while the caller is idle are put back at the
        head of the delivery queue after the thread stops.  Watchdog ticks are
        liveness observations, not operator work, so retaining them would grow
        the queue without bound during a long inference.  All events have already
        reached the transcript sink; re-queueing a trap does not record it twice,
        it only keeps the helper from eating the event that woke the operator.
        """

        self.hello()
        stopped = threading.Event()
        failures: list[BaseException] = []
        held_events: list[Event] = []
        # Keep the final renewal's answer budget independent of how often
        # the transport needs to be drained while we wait.
        heartbeat = self.lease_window / schema.UNREACHABLE_TICKS
        poll_s = max(0.005, min(0.25, self.keepalive_interval / 2, 3 * heartbeat))
        read_s = _idle_read_pause(self, poll_s)

        def sustain() -> None:
            while not stopped.is_set():
                try:
                    held_events.extend(
                        event
                        for event in self.poll_events(0.0)
                        if event.name != "tick"
                    )
                except BaseException as exc:  # noqa: BLE001
                    failures.append(exc)
                    return
                stopped.wait(read_s)

        thread = threading.Thread(
            target=sustain,
            name="positron-gate-keepalive",
            daemon=True,
        )
        thread.start()
        try:
            yield
        finally:
            stopped.set()
            thread.join(max(1.0, poll_s * 4))
        if thread.is_alive():
            raise RigClosed("idle keepalive thread did not stop")
        self.requeue_events(held_events)
        if not failures:
            # A read sent in the last moments of the wait belongs to the wait.
            # Collect its answer here so `keepalive_count` taken on either side
            # of this block counts the reads the gate answered during it.
            try:
                with self._port_lock:
                    self._settle_keepalive(min(0.25, max(poll_s, 0.02)))
            except RigClosed as exc:
                failures.append(exc)
        if failures:
            raise failures[0]

    # -- what the operator should know about this backend ------------------

    def describe(self) -> str:
        h = self._hello
        lines = [f"backend {self.name}",
                 f"  capabilities : {', '.join(sorted(self.capabilities))}",
                 "  refused      : run(priv=M) and route(.., M) — the recoverable",
                 "                 constitution keeps M-mode for the gate (§11)"]
        if h is not None:
            lines.append(f"  gate         : v{h.gate_ver}, "
                         f"0x{h.gate_start:x} + 0x{h.gate_len:x}, watchdog {h.tick_us} us")
        if self.cfg.serial_path is not None:
            lines.append(f"  transport    : {self.cfg.serial_path} at {self.cfg.baud} baud")
        lines.append(f"  wire         : {self._dec.dropped} bytes dropped, "
                     f"{self._dec.bad_crc} bad CRCs, {self._dec.torn} torn prefixes")
        lines.append(f"  keepalives   : {self._ka_sent} sent, {self._keepalives} answered, "
                     f"{self._ka_unanswered} unanswered "
                     f"(the gate parks every hart after {self.lease_window:g} s of silence)")
        if self._dtb_problem is not None:
            lines.append(f"  device tree  : NOT READ: {self._dtb_problem}")
        return "\n".join(lines)

    @property
    def dtb(self):
        """The device tree, peeked and parsed on first use.

        The gate reports `dtb_len = 0` because it does not know what a device tree
        is. So the mind reads the FDT header itself — magic, then `totalsize` —
        which is exactly the division of labour DESIGN.md §3 asks for.
        """
        if (self._dtb is None and self._dtb_problem is None
                and self._hello is not None and self._hello.dtb_addr):
            from .. import dtb as dtblib

            addr = self._hello.dtb_addr
            head = self.peek(addr, 8)
            if head[:4] == b"\xd0\x0d\xfe\xed":
                total = int.from_bytes(head[4:8], "big")
                if not DTB_MIN_LEN <= total <= DTB_MAX_LEN:
                    # The length is the machine's claim about itself, and the
                    # mind is about to act on it one frame per 4 KiB. Decline,
                    # and say so where `describe` will show it: "no device
                    # tree" and "a device tree I refused to read" are
                    # different facts.
                    self._dtb_problem = (
                        f"the FDT header at 0x{addr:x} claims totalsize "
                        f"0x{total:x}, outside {DTB_MIN_LEN}..{DTB_MAX_LEN} bytes")
                    return None
                blob = self.peek_chunked(addr, total)
                self._dtb = dtblib.Dtb.parse(blob)
        return self._dtb


#: The text of every transcript note the lease writes. A reader recovers the
#: number of keepalive reads from these notes alone: sum `renewals`, or read
#: `total_renewals` off the last one.
LEASE_NOTE = "operator lease"

LEASE_RULE = (
    "An interactive session holds a lease on the machine. The gate parks every "
    "hart after {window:g} s without a valid frame; while this session waits "
    "for its operator it renews that lease in the background, every "
    "{interval:g} s, with a read of a read-only register. Renewals are counted "
    "here and summarised in the transcript as `{note}` notes, never recorded "
    "as operator commands. The renewals come from this process: if it dies or "
    "wedges inside a command they stop, and the gate's backstop parks the "
    "machine as designed."
)


def _idle_read_pause(raw, pause: float) -> float:
    """Leave scheduling room before the gate abandons a blocked UART frame.

    QEMU can fill its Unix socket in about 280 one-byte writes. A single
    380-byte trap then needs a reader within UART_STALL_US (50 ms in
    gate/src/platform.rs), even with a 100 ms heartbeat. This affects the
    workshop's reads only. Renewal and command deadlines do not change.
    """
    if isinstance(raw, GatePortRig) and raw.cfg.serial_path is None:
        return min(pause, 0.010)
    return pause


class IdleLease:
    """The operator's lease on the machine, held while a session waits.

    **The rule.** The gate cannot tell an operator that has gone from one that
    is thinking, so it parks every hart after `UNREACHABLE_TICKS` watchdog
    periods without a valid frame (DESIGN.md §3). A human at `positron shell`
    and a model behind `positron mcp` both think for longer than that, and
    while they do the session is blocked on its input and sends nothing. So
    the session, not the human, is the lease holder:

    * While the session is **waiting** - for a line from its operator, or
      inside a host-side step it has declared with `idle()` - one background
      thread renews the lease with `rig.renew_lease()`, once per keepalive
      interval.
    * While the session is **executing a command** nothing is renewed in the
      background. The command's own frames are the renewal, and a session that
      wedges inside a command stops talking, exactly as a dead one does.
    * If the **process dies**, the thread dies with it, the renewals stop, and
      the gate parks the machine one window later. Operator loss stays
      detectable; quiet human input alone no longer looks like it.

    The QEMU UART can back up while the operator is thinking. The gate
    abandons a stalled frame and counts it in `portdrops`. The lease's
    `drain` reads while the session waits so a trap arriving at a prompt
    can reach the operator intact.

    **Nothing here is silent.** Every renewal is counted as sent and as
    answered or unanswered, `status()` and `line()` show the counts, and the
    transcript gets a `LEASE_NOTE` note when a wait ends (and once a minute
    during a long one) carrying the renewals since the last note, the running
    total, and the port's own totals (`port_keepalives`), which also include
    the reads a long `events` or `watch` sent from inside a command. A session
    killed outright loses at most the last minute of that count; one that
    closes leaves the final totals. Sessions that never wait (benchmarks
    driving a rig straight through) write no lease note: their count is in
    `GatePortRig.lease_status()` and `describe`, not in their transcript.
    Keepalive reads are observations of a read-only register:
    they are not written as `cmd` records, because how many were sent depends
    on how long somebody paused, and a transcript whose commands depended on
    that could not be replayed. The notes keep the count recoverable without
    making it part of the replayed history.

    `service()` is the whole mechanism in one deterministic step; the thread
    only calls it on a schedule. Tests drive it directly with their own clock.
    """

    def __init__(self, raw, transcript=None, *,
                 drain: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 note_every_s: float = 60.0):
        self.raw = raw
        self._renew: Callable[[], bool] | None = getattr(raw, "renew_lease", None)
        self._transcript = transcript
        self._drain = drain
        self._clock = clock
        self._note_every_s = note_every_s
        self.sent = 0
        self.answered = 0
        self.unanswered = 0
        #: Why the lease can no longer be renewed, once that is known.
        self.lost: str | None = None
        self.idle_s = 0.0
        self._noted = (0, 0)
        self._alerted = (0, None)
        self._last_attempt: float | None = None
        self._last_answer: float | None = None
        self._last_note = clock()
        self._depth = 0
        self._began = 0.0
        self._idle = threading.Event()
        self._stop = threading.Event()
        #: Held by whichever side currently owns the port and the transcript.
        self._turn = threading.Lock()
        self._thread: threading.Thread | None = None

    # -- what the backend asks for ----------------------------------------

    @property
    def interval(self) -> float:
        """Seconds between renewals; zero when this backend needs none."""
        if self._renew is None:
            return 0.0
        return float(getattr(self.raw, "keepalive_interval", 0.0) or 0.0)

    @property
    def window(self) -> float:
        return float(getattr(self.raw, "lease_window", 0.0) or 0.0)

    @property
    def needed(self) -> bool:
        return self.interval > 0

    @property
    def pause(self) -> float:
        """Seconds between visits to the port while the session waits.

        Renewing is a quarter-window matter; reading is not. The emulated port
        holds about seven heartbeats, and a gate that finds it full abandons
        the frame and counts it (`portdrops`) instead of waiting. So the port
        is read at least every three heartbeats, renewal due or not.
        """
        interval = self.interval
        if interval <= 0:
            return 0.25
        heartbeat = self.window / schema.UNREACHABLE_TICKS
        pause = max(0.005, min(0.25, interval / 2, 3 * heartbeat if heartbeat > 0 else 0.25))
        return _idle_read_pause(self.raw, pause)

    # -- the mechanism ----------------------------------------------------

    def service(self) -> bool:
        """One step: renew if a renewal is due. Returns whether one was tried."""
        if self._renew is None or self.lost is not None:
            return False
        interval = self.interval
        if interval <= 0:
            return False
        now = self._clock()
        tried = False
        if self._last_attempt is None or now - self._last_attempt >= interval:
            tried = True
            self._last_attempt = now
            self.sent += 1
            try:
                answered = bool(self._renew())
            except RigClosed as exc:
                self.unanswered += 1
                self.lost = str(exc)
                return True
            if answered:
                self.answered += 1
                self._last_answer = now
            else:
                self.unanswered += 1
        if self._drain is not None:
            try:
                self._drain()
            except RigClosed as exc:
                self.lost = str(exc)
                return tried
        if self._note_every_s > 0 and now - self._last_note >= self._note_every_s:
            self._note("still waiting")
        return tried

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._idle.is_set():
                with self._turn:
                    if self._idle.is_set() and not self._stop.is_set():
                        try:
                            self.service()
                        except Exception as exc:  # noqa: BLE001 - reported, not hidden
                            self.lost = f"{type(exc).__name__}: {exc}"
            self._stop.wait(self.pause)

    @contextmanager
    def idle(self) -> Iterator[None]:
        """Hold the lease while the caller waits on something that is not the rig."""
        if not self.needed:
            yield
            return
        if self._depth == 0:
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="positron-operator-lease", daemon=True)
                self._thread.start()
            self._began = self._clock()
            self._idle.set()
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if self._depth == 0:
                self._idle.clear()
                # A renewal in flight finishes before the session touches the
                # port or the transcript again: the two never interleave.
                with self._turn:
                    self.idle_s += self._clock() - self._began
                    self._note("wait ended")

    def close(self) -> None:
        """Stop renewing and leave the totals in the transcript. Idempotent."""
        if self._stop.is_set():
            return
        self._stop.set()
        self._idle.clear()
        if self._thread is not None:
            self._thread.join(max(1.0, self.interval * 2))
        with self._turn:
            self._note("session closing", final=True)

    # -- what a reader sees ------------------------------------------------

    def _note(self, why: str, final: bool = False) -> None:
        answered, unanswered = self.answered, self.unanswered
        renewals = answered - self._noted[0]
        missed = unanswered - self._noted[1]
        self._last_note = self._clock()
        if not final and not renewals and not missed:
            return
        if final and (self._renew is None or self._thread is None):
            # Nothing was ever leased: a backend with no backstop, or a session
            # that never waited (a benchmark driving the rig straight through).
            return
        self._noted = (answered, unanswered)
        if self._transcript is None:
            return
        fields = {
            "why": why, "renewals": renewals, "unanswered": missed,
            "total_renewals": answered, "total_unanswered": unanswered,
            "idle_s": round(self.idle_s, 3),
            "window_s": self.window, "interval_s": self.interval,
        }
        port = getattr(self.raw, "lease_status", None)
        if callable(port):
            # Every keepalive read the port has sent this session, including
            # the ones a long `events` or `watch` sent from inside a command.
            counts = port()
            fields["port_keepalives"] = {
                key: counts[key] for key in ("sent", "answered", "unanswered")}
        if self.lost is not None:
            fields["lost"] = self.lost
        try:
            self._transcript.note(LEASE_NOTE, **fields)
        except Exception:  # noqa: BLE001 - a closed transcript must not mask the session's own error
            pass

    def status(self) -> dict:
        now = self._clock()
        out = {
            "needed": self.needed,
            "held": self.needed and self.lost is None and not self._stop.is_set(),
            "holder_pid": os.getpid(),
            "window_s": self.window,
            "interval_s": self.interval,
            "renewals": self.answered,
            "sent": self.sent,
            "unanswered": self.unanswered,
            "idle_s": round(self.idle_s, 3),
            "last_renewal_age_s": (
                None if self._last_answer is None else round(now - self._last_answer, 3)),
            "lost": self.lost,
        }
        port = getattr(self.raw, "lease_status", None)
        if callable(port):
            out["port_keepalives"] = port()
        return out

    def line(self) -> str:
        """One line for a prompt, a tool result, or a log."""
        if self._renew is None:
            return (f"lease: not needed - backend {getattr(self.raw, 'name', '?')} "
                    "has no unreachable-operator backstop")
        if self.interval <= 0:
            return ("lease: NOT HELD - keepalives are disabled by configuration; the gate "
                    f"parks every hart after {self.window:g} s of operator silence")
        st = self.status()
        age = st["last_renewal_age_s"]
        text = (
            f"lease: {'held' if st['held'] else 'NOT HELD'} by this session (pid "
            f"{st['holder_pid']}); the gate parks every hart after {st['window_s']:g} s "
            f"of silence, renewed every {st['interval_s']:g} s while waiting; "
            f"{st['renewals']} renewals answered, {st['unanswered']} unanswered"
            + ("" if age is None else f"; last answered {age:g} s ago"))
        if self.lost is not None:
            text += f"; LOST: {self.lost}"
        return text

    def rule(self) -> str:
        return LEASE_RULE.format(
            window=self.window, interval=self.interval, note=LEASE_NOTE)

    def take_alert(self) -> str | None:
        """Something the operator should be told once, or `None`."""
        seen = (self.unanswered, self.lost)
        if seen == self._alerted:
            return None
        previous, self._alerted = self._alerted, seen
        if self.lost is not None and previous[1] is None:
            return f"lease LOST while waiting: {self.lost}"
        missed = self.unanswered - previous[0]
        if missed > 0:
            return (f"lease: {missed} renewal(s) went unanswered while waiting "
                    f"({self.answered} answered so far)")
        return None


def _default_gate() -> str:
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(here, "build", "gate", "gate.elf")
    if not os.path.exists(path):
        raise RigClosed(
            f"no gate image at {path}. Build it: python3 tools/build.py gate"
        )
    return path


def _cause_name(cause: int) -> str:
    if cause >> 63:
        return schema.IRQ_NAMES.get(cause & ((1 << 63) - 1), f"interrupt:{cause & 0xFF}")
    return schema.EXC_NAMES.get(cause, f"exception:{cause}")


def _nak_text(verb: Verb, reason: Nak, detail: int) -> str:
    why = {
        Nak.GATE_RANGE: "that write would land inside the gate's own range; "
                        "nothing installable may rewrite the thing that guarantees "
                        "you can come back",
        Nak.SOVEREIGNTY: "that would surrender the gate's ability to take the machine "
                         "back. Under the recoverable constitution M-mode stays the "
                         "gate's (DESIGN.md §11)",
        Nak.HART_RUNNING: "that hart is running; park it first — its registers are not "
                          "a snapshot of anything while it executes",
        Nak.BAD_HART: "no such hart on this machine",
        Nak.BUSY: "the hart did not answer within the bounded wait",
        Nak.BAD_ARGS: "this gate cannot name that register, or the arguments do not "
                      "fit the verb",
        Nak.BAD_LENGTH: "the body length does not match the verb",
        Nak.UNKNOWN_VERB: "this gate has never heard of that verb",
        Nak.OUT_OF_RANGE: "outside what the gate can represent",
        Nak.ACCESS_FAULT: "that address does not exist on this machine — the gate "
                          "faulted reaching it and recovered. `detail` is the "
                          "address it got to",
    }.get(reason, "refused")
    return f"{verb.name.lower()}: {why} (detail 0x{detail:x})"


#: Names the mind may use for `sysreg`, mapped to the numbers the wire carries.
#: The gate's own table (`gate/src/csr.rs`) decides which of these it can serve.
CSR_NUMBERS: dict[str, int] = {
    "sstatus": 0x100, "sie": 0x104, "stvec": 0x105, "scounteren": 0x106,
    "sscratch": 0x140, "sepc": 0x141, "scause": 0x142, "stval": 0x143,
    "sip": 0x144, "satp": 0x180,
    "mstatus": 0x300, "misa": 0x301, "medeleg": 0x302, "mideleg": 0x303,
    "mie": 0x304, "mtvec": 0x305, "mcounteren": 0x306, "menvcfg": 0x30A,
    "mscratch": 0x340, "mepc": 0x341, "mcause": 0x342, "mtval": 0x343,
    "mip": 0x344,
    "pmpcfg0": 0x3A0, "pmpcfg2": 0x3A2,
    "pmpaddr0": 0x3B0, "pmpaddr1": 0x3B1, "pmpaddr2": 0x3B2, "pmpaddr3": 0x3B3,
    "pmpaddr4": 0x3B4, "pmpaddr5": 0x3B5, "pmpaddr6": 0x3B6, "pmpaddr7": 0x3B7,
    "pmpaddr8": 0x3B8, "pmpaddr9": 0x3B9, "pmpaddr10": 0x3BA,
    # Structurally checked gate control, not a raw hardware CSR.  The value is
    # `base | log2(size)`; zero restores the ordinary trusted layout.
    "pmpcell": 0x7C0,
    "pmpio": 0x7C1,
    "pmpshared": 0x7C2,
    # Frames the gate abandoned because nobody was reading the port.  Read-only.
    "portdrops": 0x7C3,
    "phase": 0x7C4, "authority": 0x7C5,
    "cycle": 0xC00, "time": 0xC01, "instret": 0xC02,
    "mvendorid": 0xF11, "marchid": 0xF12, "mimpid": 0xF13, "mhartid": 0xF14,
}
