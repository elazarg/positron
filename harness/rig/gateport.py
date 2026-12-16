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
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Callable, Iterator, Mapping, Protocol

from ..become import WorldDescriptor
from ..protocol import codec, schema
from ..protocol.codec import Frame, FrameDecoder, Snapshot
from ..protocol.schema import Kind, Nak, Priv, RouteKind, Verb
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
        self._workdir: str | None = self.cfg.workdir
        self._dec = FrameDecoder()
        self._events: list[Event] = []
        self._tag = 0
        self._hello: Hello | None = None
        self._last_sent = 0.0
        self._log = None
        self._dtb: object | None = None
        self._last_tick = 0.0
        self._event_sink: Callable[[Event], None] | None = None
        self._keepalives = 0
        #: One port, one conversation at a time. Reentrant because a verb's
        #: own frame pump legitimately re-enters from the same thread.
        self._port_lock = threading.RLock()

    # -- lifecycle ---------------------------------------------------------

    @classmethod
    def launch(cls, cfg: GatePortConfig | None = None) -> "GatePortRig":
        rig = cls(cfg)
        rig.hello()
        return rig

    @property
    def machine(self) -> Machine:
        if self.cfg.serial_path is not None:
            raise RigClosed("a physical serial gate has no host-managed QEMU machine")
        if self._machine is None:
            workdir = self.cfg.workdir or tempfile.mkdtemp(prefix="positron-gate-")
            self._workdir = workdir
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
            self._machine = Machine(mcfg, workdir)
            self._machine.start()
        return self._machine

    def hello(self) -> Hello:
        if self._hello is None:
            self._hello = self._boot()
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
        self._workdir = self.cfg.workdir or tempfile.mkdtemp(prefix="positron-metal-")
        os.makedirs(self._workdir, exist_ok=True)
        try:
            wire = SerialWire(self.cfg.serial_path, self.cfg.baud)
        except (OSError, ValueError) as exc:
            raise RigClosed(
                f"cannot open serial gate at {self.cfg.serial_path}: {exc}"
            ) from exc
        wire.settimeout(0.05)
        self._sock = wire
        try:
            self._log = open(os.path.join(self._workdir, "port.bin"), "wb")
            frame = self._await_kind(Kind.EVENT, schema.Event.HELLO, self.cfg.timeout)
        except BaseException:
            self.close()
            raise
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
        self._events.clear()
        return self.hello()

    def close(self) -> None:
        if self._sock is not None:
            try:
                # Ingest bytes already waiting in the host socket before it is
                # closed. An installed transcript sink observes these even when
                # the operator never issued a final `events` command.
                try:
                    self._pump(0.0)
                except RigClosed:
                    pass
                self._sock.close()
            finally:
                self._sock = None
        if self._log is not None:
            self._log.close()
            self._log = None
        if self._machine is not None:
            self._machine.stop()
            self._machine = None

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

    def _pump(self, timeout: float) -> list[Frame]:
        """Read whatever the wire has, sorting events aside from replies."""
        if self._sock is None:
            raise RigClosed("the port is closed")
        out: list[Frame] = []
        deadline = time.monotonic() + timeout
        while True:
            try:
                # The QEMU socket has a 50 ms transaction timeout. Even a
                # zero-duration poll would otherwise block until a heartbeat.
                if (timeout <= 0 and isinstance(self._sock, socket.socket)
                        and not select.select([self._sock], [], [], 0)[0]):
                    return out
                data = self._sock.recv(65536)
            except (socket.timeout, TimeoutError, BlockingIOError):
                data = b""
            except OSError as exc:
                raise RigClosed(f"the port dropped: {exc}") from exc
            if data:
                if self._log is not None:
                    self._log.write(b"<" + data)
                for frame in self._dec.feed(data):
                    if frame.kind is Kind.EVENT:
                        self._absorb(frame)
                    else:
                        out.append(frame)
            if out or time.monotonic() >= deadline:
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
        self._queue_event(Event(ev.name.lower(), fields))

    def _queue_event(self, event: Event) -> None:
        self._events.append(event)
        if self._event_sink is not None:
            self._event_sink(event)

    def _await_kind(self, kind: Kind, op: int, timeout: float) -> Frame:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for frame in self._pump(0.2):
                if frame.kind is kind and frame.op == op:
                    return frame
            if kind is Kind.EVENT:
                for i, ev in enumerate(self._events):
                    if ev.name == schema.Event(op).name.lower():
                        self._events.pop(i)
                        return Frame(kind, op, 0, codec.encode_event(
                            schema.Event(op),
                            **{k: v for k, v in ev.fields.items() if k != "cause_name"}))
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
                            Nak.BAD_ARGS,
                            f"{verb.name.lower()}: the gate refused with reason "
                            f"{frame.op}, which this harness does not know "
                            f"(detail 0x{detail:x})", detail) from None
                    raise VerbError(reason, _nak_text(verb, reason, detail), detail)
                if frame.kind is Kind.REPLY:
                    return codec.decode_reply(verb, frame.body)
        raise RigClosed(f"{verb.name.lower()} got no answer in {self.cfg.timeout}s")

    # -- the Stage-I verbs -------------------------------------------------

    def peek(self, addr: int, length: int) -> bytes:
        if length > schema.MAX_PAYLOAD:
            return self.peek_chunked(addr, length)
        return self._txn(Verb.PEEK, codec.encode_cmd(Verb.PEEK, addr=addr, length=length))

    def poke(self, addr: int, data: bytes) -> None:
        if len(data) > schema.MAX_PAYLOAD:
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
        # Holds the same lock as `_txn`: the keepalive thread reads frames off
        # the very same port a verb is waiting on an answer from.
        with self._port_lock:
            self._keepalive()
            self._pump(timeout)
            out, self._events = self._events, []
            if any(ev.name == "tick" for ev in out):
                self._last_tick = time.monotonic()
            self._check_liveness()
            return out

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

    def _keepalive(self) -> None:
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
        """
        if self._hello is None:
            return
        interval = self.keepalive_interval
        if interval <= 0 or time.monotonic() - self._last_sent < interval:
            return
        try:
            self._txn(Verb.SYSREG, codec.encode_cmd(
                Verb.SYSREG, hart=self._hello.boot_hart, csr=0xF14, rw="r", value=0))
            self._keepalives += 1
        except (VerbError, RigClosed):
            pass

    @property
    def keepalive_count(self) -> int:
        return self._keepalives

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
        poll_s = min(0.25, max(0.005, self.keepalive_interval / 2))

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
                stopped.wait(poll_s)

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
        if held_events:
            self._events[0:0] = held_events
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
                     f"{self._dec.bad_crc} bad CRCs")
        return "\n".join(lines)

    @property
    def dtb(self):
        """The device tree, peeked and parsed on first use.

        The gate reports `dtb_len = 0` because it does not know what a device tree
        is. So the mind reads the FDT header itself — magic, then `totalsize` —
        which is exactly the division of labour DESIGN.md §3 asks for.
        """
        if self._dtb is None and self._hello is not None and self._hello.dtb_addr:
            from .. import dtb as dtblib

            head = self.peek(self._hello.dtb_addr, 8)
            if head[:4] == b"\xd0\x0d\xfe\xed":
                total = int.from_bytes(head[4:8], "big")
                blob = self.peek_chunked(self._hello.dtb_addr, total)
                self._dtb = dtblib.Dtb.parse(blob)
        return self._dtb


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
    "pmpaddr8": 0x3B8,
    # Structurally checked gate control, not a raw hardware CSR.  The value is
    # `base | log2(size)`; zero restores the ordinary trusted layout.
    "pmpcell": 0x7C0,
    "pmpio": 0x7C1,
    "pmpshared": 0x7C2,
    "cycle": 0xC00, "time": 0xC01, "instret": 0xC02,
    "mvendorid": 0xF11, "marchid": 0xF12, "mimpid": 0xF13, "mhartid": 0xF14,
}
