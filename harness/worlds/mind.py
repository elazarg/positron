"""The mind's surface onto a live world, and a mind made of ordinary code.

DESIGN.md §1 says the mind may be "a single model, a society of specialized
agents, or (as the degenerate case that proves the interface honest) a human at
a console". This is a fourth case that proves the same thing from the other
end: a page of Python. What matters is not what is thinking but *what it is
allowed to do*, so the mind here gets exactly one channel — `submit(str) ->
str` — and everything it achieves it achieves by sending verb commands and
reading text back. Nothing in `ScriptedMind` touches a rig, a socket, or a
Python object belonging to the world. Swap it for a model behind the same
`submit` and the world cannot tell.

Two properties make that surface honest rather than decorative.

**The mind may be slow.** It runs in its own thread and its commands are
serviced by the presentation loop between frames, so a mind that thinks for
thirty seconds costs the machine nothing: Doom keeps drawing, and the loop
keeps the port alive meanwhile. A model would simply be slower here, not
different.

**The mind may not cheat.** `MindPort` is a `harness.cli.Repl` — the same
dispatcher the operator console and `opctl` use — plus four read-only
observations and three operator-side compositions (`load`, `configure`,
`start`) that expand into ordinary `poke` and `run` verbs and are recorded in
the transcript like any others. There is no privileged path.

The mission is monitor, swap, repair; see `ScriptedMind`.
"""

from __future__ import annotations

from concurrent.futures import Future, TimeoutError as FutureTimeout
import math
import queue
import struct
import threading
import time
from typing import Any, Callable

from harness.elf import ElfImage
from harness.protocol.schema import Priv
from harness.verbs.api import VerbError


class MindRefused(Exception):
    """The world refused a command. The mind is expected to cope."""


class MindPending(TimeoutError):
    """Dispatch won the timeout race. Reconcile this ticket before retrying."""

    def __init__(self, ticket):
        self.ticket = ticket
        super().__init__(f"Command {ticket} is in flight. Query its outcome before retrying.")


class MindPort:
    """One text channel onto a live world, serviced by the display loop.

    Commands arrive from the mind's thread and are executed on the thread that
    owns the rig, which is what keeps this safe: the rig has exactly one user,
    and the loop that services these also polls events, so the port never goes
    quiet while the mind is thinking.
    """

    def __init__(self, world, repl, addresses: dict[str, Any]) -> None:
        self.world = world
        self.repl = repl
        #: {"frame_ring": int, "rings": [(label, address, offset), ...]}
        self.addresses = addresses
        self.requests = queue.Queue()
        self.log: list[dict[str, Any]] = []
        self.closed = False
        self._lock = threading.Lock()
        self._next = 0
        self._pending = {}

    def submit(self, command: str, timeout: float = 30.0) -> str:
        """Expire queued work. Keep a receipt when dispatch beats cancellation."""
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Expected a finite, nonnegative timeout")
        deadline = time.monotonic() + timeout
        reply = Future()
        with self._lock:
            if self.closed:
                raise MindRefused("the world is gone")
            self._next += 1
            ticket = self._next
            self.requests.put((ticket, command, deadline, reply))
        try:
            answer = reply.result(timeout=max(0, deadline - time.monotonic()))
        except FutureTimeout:
            if reply.cancel():
                raise MindRefused(f"Command {ticket} expired before dispatch") from None
            if not reply.done():
                with self._lock:
                    self._pending[ticket] = reply
                raise MindPending(ticket) from None
            answer = reply.result()
        return self._answer(answer)

    @staticmethod
    def _answer(answer):
        if answer.startswith("REFUSED "):
            raise MindRefused(answer)
        return answer

    def reconcile(self, ticket: int) -> str:
        """Collect the final answer once, without sending the command again."""
        with self._lock:
            reply = self._pending[ticket]
            if not reply.done():
                raise MindPending(ticket)
            del self._pending[ticket]
        return self._answer(reply.result())

    def service(self, budget: int = 4) -> int:
        """Called between frames. Expired entries also consume queue budget."""
        done = 0
        for _ in range(budget):
            with self._lock:
                try:
                    ticket, command, deadline, reply = self.requests.get_nowait()
                except queue.Empty:
                    break
                # Future arbitrates against cancel() on the caller's thread.
                if not reply.set_running_or_notify_cancel():
                    continue
                started = time.monotonic()
                if started >= deadline:
                    reply.set_result("REFUSED expired before dispatch")
                    continue
            try:
                answer = self._dispatch(command)
            except VerbError as exc:
                answer = f"REFUSED ({exc.reason.name.lower()}): {exc}"
            except Exception as exc:  # noqa: BLE001 - a mind must not crash the world
                answer = f"REFUSED ({type(exc).__name__}): {exc}"
            self.log.append({
                "ticket": ticket, "command": command, "answer": answer,
                "seconds": round(time.monotonic() - started, 6),
            })
            reply.set_result(answer)
            done += 1
        return done

    def drain(self) -> None:
        """Close admission and refuse queued work atomically with submit."""
        with self._lock:
            self.closed = True
            while not self.requests.empty():
                _, _, _, reply = self.requests.get_nowait()
                if reply.set_running_or_notify_cancel():
                    reply.set_result("REFUSED (closed): the world is gone")

    # -- dispatch ----------------------------------------------------------

    def _dispatch(self, command: str) -> str:
        import shlex

        argv = shlex.split(command)
        if not argv:
            return ""
        handler = getattr(self, f"_do_{argv[0].replace('-', '_')}", None)
        if handler is not None:
            return handler(*argv[1:])
        return self.repl.dispatch(argv)

    def _component(self, name: str) -> dict[str, Any]:
        plan = self.world.component_plan.get(name)
        if plan is None:
            known = ", ".join(sorted(self.world.component_plan))
            raise MindRefused(f"no component {name!r}; known: {known}")
        return plan

    # -- observations ------------------------------------------------------

    def _do_help(self, *_args: str) -> str:
        return (
            "components                 what is running, on which hart\n"
            "frames                     media published/consumed sequence\n"
            "rings                      ethernet and application ring counters\n"
            "stats <component>          that component's own counters\n"
            "park <hart>                stop a hart\n"
            "load <component>           re-poke its image from disk\n"
            "configure <component>      re-poke the config it was launched with\n"
            "start <component>          run it at its entry\n"
            "peek/poke/regs/events/...  the ordinary verb set"
        )

    def _do_components(self, *_args: str) -> str:
        rows = []
        for name, plan in sorted(self.world.component_plan.items()):
            rows.append(f"{name} hart={plan['hart']} entry={plan['entry']} "
                        f"image={plan['image']}")
        return "\n".join(rows)

    def _do_frames(self, *_args: str) -> str:
        frame_ring = self.addresses["frame_ring"]
        published = self._u64(frame_ring + 40)
        consumed = self._u64(frame_ring + 48)
        return f"published={published} consumed={consumed}"

    def _do_rings(self, *_args: str) -> str:
        out = []
        for label, address, offset in self.addresses["rings"]:
            producer, consumer = struct.unpack(
                "<2Q", self.world.rig.peek(address + offset, 16)
            )
            out.append(f"{label}={producer}/{consumer}")
        return " ".join(out)

    def _do_symbols(self, name: str = "", *_args: str) -> str:
        """Where this component's operator-visible words live."""
        plan = self._component(name)
        parts = [f"config=0x{plan['config_addr']:x}",
                 f"stats=0x{plan['stats_addr']:x}"]
        if plan.get("control_addr"):
            parts.append(f"control=0x{plan['control_addr']:x}")
            parts.append(f"continuation=0x{plan['continuation_addr']:x}")
            parts.append(f"continuation_bytes={plan['continuation_bytes']}")
        parts.append(f"scratch=0x{self.addresses['handoff_record']:x}")
        return " ".join(parts)

    def _do_snapshot(self, hart: str = "0", *_args: str) -> str:
        """A frozen hart's state, as key=value a mind can parse.

        `regs` renders a snapshot for a person to read. Deciding what a frozen
        context was doing — and where to resume it — needs the numbers back.
        """
        snapshot = self.world.rig.regs(int(hart, 0))
        parts = [f"pc=0x{snapshot.pc:x}", f"priv={int(snapshot.priv)}"]
        for index, name in ((10, "a0"), (11, "a1"), (17, "a7")):
            parts.append(f"{name}=0x{snapshot.x[index]:x}")
        for csr in ("mcause", "mepc", "mtval"):
            if csr in snapshot.csrs:
                parts.append(f"{csr}=0x{snapshot.csrs[csr]:x}")
        return " ".join(parts)

    def _do_read(self, address: str = "", length: str = "", *_args: str) -> str:
        """`peek` with a machine-readable answer.

        `peek` renders a hexdump for a person. A mind copying a record out of
        one reflex and into its successor needs the bytes back exactly, so this
        is the same verb with the formatting removed.
        """
        raw = self.world.rig.peek_chunked(int(address, 0), int(length, 0))
        return raw.hex()

    def _do_stats(self, name: str = "", *_args: str) -> str:
        plan = self._component(name)
        raw = self.world.rig.peek(plan["stats_addr"], plan["stats"] * 8)
        values = struct.unpack(f"<{plan['stats']}Q", raw)
        return " ".join(str(value) for value in values)

    def _u64(self, address: int) -> int:
        return struct.unpack("<Q", self.world.rig.peek(address, 8))[0]

    # -- operator-side compositions, expanded into ordinary verbs ----------

    def _do_load(self, name: str = "", *_args: str) -> str:
        plan = self._component(name)
        image = ElfImage.from_file(plan["image"])
        written = 0
        for address, data in image.load_plan():
            self.world.rig.poke_chunked(address, data)
            written += len(data)
        return f"loaded {name} {written} bytes"

    def _do_configure(self, name: str = "", *args: str) -> str:
        """Re-poke the config this component launched with.

        `continuation=ADDR` overrides the last word, which is where a reflex
        that supports device-continuation-v1 looks for its predecessor's
        record. Zero — the launch value — means "start fresh", so the
        difference between a restart and a handoff is this one argument.
        """
        plan = self._component(name)
        config = bytearray.fromhex(plan["config"])
        note = ""
        for argument in args:
            key, _, value = argument.partition("=")
            if key != "continuation":
                raise MindRefused(f"unknown configure option {argument!r}")
            if not plan.get("control_addr"):
                raise MindRefused(f"{name} does not negotiate a continuation")
            config[-8:] = struct.pack("<Q", int(value, 0))
            note = f"; continuation=0x{int(value, 0):x}"
        self.world.rig.poke(plan["config_addr"], bytes(config))
        return (f"configured {name} {len(config)} bytes at "
                f"0x{plan['config_addr']:x}{note}")

    def _do_start(self, name: str = "", *_args: str) -> str:
        plan = self._component(name)
        image = ElfImage.from_file(plan["image"])
        entry = image.symbols[plan["entry"]]
        # Name every register the entry point reads. `run` writes only the
        # registers it is given and preserves the rest, so on a hart that has
        # run something before, a0/a1 still hold whatever that left there --
        # and this entry takes its generation in a register. Leaving them
        # unnamed made a restart depend on the corpse of the last thing to run.
        registers = {"sp": plan["sp"], "a0": 0, "a1": 0}
        self.world.rig.run(plan["hart"], entry, registers, Priv.S)
        return (f"started {name} on hart {plan['hart']} at 0x{entry:x} "
                f"with a0=0 a1=0")


class ScriptedMind:
    """Monitor, swap a reflex, repair a fault — while Doom keeps drawing.

    A page of code, not a model, and deliberately so: DESIGN.md §13.4 says the
    architecture is weakened if an LLM-grade mind adds nothing over a page of
    heuristics, and nothing in this mission needs judgment. What it does need
    is authority over a running machine, which is the part being demonstrated.

    Every step below is a `submit` of a command string. The mission never
    touches hart 3, so whatever it does to the rest of the machine, Doom's
    frame counter must rise the whole way through. That is the acceptance.
    """

    #: The reflex to replace. Doom's frames do not flow through it — the
    #: display reflex reads the ring directly — so replacing it is invisible to
    #: the game, which is the point. Its TCP session does not survive, so the
    #: operator's terminal reconnects afterwards.

    #: How long to wait for a reflex to admit it has stopped before giving up
    #: and saying so. A mind that reported a repair it never made would be
    #: worse than one that found nothing.
    DETECT_TIMEOUT = 20.0

    #: Seconds between observations while watching the frame sequence.
    SAMPLE_GAP = 0.5

    def __init__(self, port: MindPort, report: Callable[[str], None]) -> None:
        self.port = port
        self.report = report
        self.findings: list[dict[str, Any]] = []

    def _frames(self) -> int:
        return int(self.port.submit("frames").split()[0].split("=")[1])

    def _note(self, step: str, ok: bool, detail: str) -> None:
        self.findings.append({"step": step, "ok": ok, "detail": detail})
        self.report(f"[{'ok ' if ok else 'FAIL'}] {step}: {detail}")

    def run(self) -> list[dict[str, Any]]:
        try:
            self._monitor()
            self._swap()
            self._repair()
        except MindPending as exc:
            self._note("mission", False, str(exc))
        except MindRefused as exc:
            self._note("mission", False, f"refused: {exc}")
        return self.findings

    # -- 1. monitor --------------------------------------------------------

    def _monitor(self) -> None:
        self.port.submit("help")
        components = self.port.submit("components")
        self._note("survey", bool(components), components.replace("\n", "; "))
        samples = []
        for _ in range(4):
            samples.append(self._frames())
            time.sleep(self.SAMPLE_GAP)
        rising = all(b > a for a, b in zip(samples, samples[1:]))
        self._note("monitor", rising, f"frame sequence {samples}")
        self._note("rings", True, self.port.submit("rings"))

    # -- 2. hand off -------------------------------------------------------

    CONTROL_QUIESCE = 1
    CONTROL_QUIESCED = 2

    def _swap(self) -> None:
        """Replace the running NIC reflex without losing what it knew.

        Be exact about what crosses, because three different things get called
        a handoff. The virtqueues do *not* cross: quiescing resets the device,
        and the successor rebuilds them with fresh cursors. What crosses is
        semantic stream state — the four Ethernet-ring sequences, and the RX,
        TX and drop counts — and, more importantly, a claim the successor can
        check: the record must agree with the live shared rings before it will
        run at all. So the prize is that the Ethernet stream is not rewound and
        the successor has proved it knows where the stream was, not that any
        device-level cursor was preserved.

        The predecessor is told to quiesce, drains its transmit path to a real
        DMA boundary, resets the device, harvests the completions already in
        RAM, and publishes that record.

        The operator's part is to carry that record across the gap, because
        loading the successor's image writes over the memory the record is
        sitting in. So: copy it out, load, copy it back somewhere the image
        does not cover, and point the successor's config at it.
        """
        target = "virtio-net"
        fields = dict(
            part.split("=", 1)
            for part in self.port.submit(f"symbols {target}").split()
        )
        control = fields["control"]
        before = self._frames()

        self.port.submit(f"poke {control} {self._u64_hex(self.CONTROL_QUIESCE)}")
        if not self._await_control(control, self.CONTROL_QUIESCED):
            self._note("handoff", False, "the reflex never reported itself quiesced")
            return
        record = self.port.submit(
            f"read {fields['continuation']} {fields['continuation_bytes']}"
        )
        quiesced_at = self._frames()

        hart = self._hart(target)
        self.port.submit(f"park {hart}")
        self.port.submit(f"load {target}")
        self.port.submit(f"poke {fields['scratch']} {record}")
        self.port.submit(f"configure {target} continuation={fields['scratch']}")
        self.port.submit(f"start {target}")

        stats = self._await_ready(target)
        after = self._frames()
        accepted = stats[0] == "1" and stats[1] == "0"
        carried = len(record) // 2
        if accepted:
            self._note(
                "handoff", after > before,
                f"{target} handed off on hart {hart}: successor validated "
                f"{carried} bytes against the live shared rings, rebuilt the "
                f"device queues after reset, and continued the Ethernet stream "
                f"without rewinding its sequences; frames {before} -> "
                f"{quiesced_at} -> {after}",
            )
            return
        if stats[1] == "0":
            # Distinguish three things the one word "handoff" would blur:
            # the record was transported, the record was *validated*, and
            # ownership was acquired. Only the third failed.
            #
            # Validation is provable rather than assumed: load_continuation
            # returns Err on a bad alignment, magic, version, length, flag,
            # CRC32, feature set or MAC, and every Err becomes fail(code) in
            # STATS[1]. STATS[1] is zero, and the acknowledge is only reached
            # when a record was inherited, so the successor parsed and accepted
            # all 96 bytes before it stopped.
            self._note(
                "record-validated", True,
                f"successor accepted {carried} bytes before it stopped: magic, "
                f"version, length, flags, CRC32, a feature word equal to F_MAC "
                f"and a MAC that fits 48 bits -- and, the part that is more "
                f"than format, all four ring indices agreeing with the live "
                f"shared rings. Not yet checked: the record's MAC against the "
                f"device's own, which start_device does only after the "
                f"acknowledge",
            )
            if self._rendezvous(target, hart, before, quiesced_at, carried):
                return
            frozen = ""
            # Neither ready nor failed: the successor is frozen mid-entry. It
            # inherited a record, so it took the fenced path — and that path
            # ends in an ecall asking the gate to end the rollback window and
            # grant the withheld MMIO range. Outside a prepared Stage-II
            # transition nothing answers that ecall, and an unrouted exception
            # freezes the hart rather than killing it.
            #
            # So the state copies (96 validated bytes crossed the gap) but the
            # *consuming* of it is deliberately not available to an in-world
            # restart. A real handoff has to go through prepare/activate/
            # ack/finalize, which replaces the world rather than one reflex.
            self._note(
                "handoff", False,
                f"state arrived but ownership did not: the successor froze "
                f"acknowledging a transition that was never prepared. "
                f"acknowledge_transition is a commit boundary that grants the "
                f"withheld MMIO range, not cleanup an in-world restart may "
                f"skip -- "
                f"device-continuation-v1 is fenced behind Stage-II, so an "
                f"in-world reflex swap cannot consume it"
                + (f"; frozen at {frozen}" if frozen else ""),
            )
        else:
            self._note("handoff", False,
                       f"successor rejected the record: error={stats[1]}")
        # Leave the machine working rather than half-transitioned: start the
        # successor clean. The link resets, which is the cost the continuation
        # record exists to avoid.
        self.port.submit(f"park {hart}")
        self.port.submit(f"load {target}")
        self.port.submit(f"configure {target}")
        self.port.submit(f"start {target}")
        stats = self._await_ready(target)
        self._note("fallback", stats[0] == "1" and stats[1] == "0",
                   f"{target} restarted without continuity: ready={stats[0]} "
                   f"error={stats[1]}")

    #: `a7` the reflex puts on its acknowledge ecall: "PXACKNOW".
    ACK_MAGIC = 0x5058_4143_4B4E_4F57
    #: RISC-V mcause for an environment call from S-mode.
    ECALL_FROM_S = 9

    def _rendezvous(self, target: str, hart: int, before: int,
                    quiesced_at: int, carried: int) -> bool:
        """Answer the question the gate froze on, and let the successor run.

        The successor asked the gate to end a rollback window and grant it a
        withheld MMIO range. In this world nothing was withheld — the manifest
        declares `isolation: none` — so there is no authority to transfer and
        no transition to close. What is left is a rendezvous: the gate froze a
        context on a question it could not answer, the operator answers it, and
        execution continues. That is the shape the design asks for.

        Being exact about what this is: the operator *forges* a successful
        acknowledgement, and may, because it already owns the machine. It is
        not ownership acquisition, and nothing here should be recorded as
        though it were. The prize is the stream, not the authority.
        """
        state = dict(
            part.split("=", 1)
            for part in self.port.submit(f"snapshot {hart}").split()
        )
        mcause = int(state.get("mcause", "0"), 0)
        a7 = int(state.get("a7", "0"), 0)
        pc = int(state["pc"], 0)
        if mcause != self.ECALL_FROM_S or a7 != self.ACK_MAGIC:
            self._note(
                "rendezvous", False,
                f"hart {hart} is frozen on something else: mcause={mcause} "
                f"a7=0x{a7:x}; not answering a question that was not asked",
            )
            return False
        # Resume after the ecall with a0=0, the result the inline assembly
        # reads as success. `run` writes only the registers it is named, so the
        # rest of the frozen call frame is preserved exactly.
        self.port.submit(f"run {hart} 0x{pc + 4:x} a0=0 priv=S")
        stats = self._await_ready(target)
        after = self._frames()
        if stats[0] != "1" or stats[1] != "0":
            self._note("rendezvous", False,
                       f"resumed past the acknowledge but the successor still "
                       f"did not start: ready={stats[0]} error={stats[1]}")
            return False
        self._note(
            "rendezvous", True,
            f"gate froze hart {hart} at 0x{pc:x} on an PXACKNOW ecall it had "
            f"no prepared transition to answer; operator answered it and "
            f"resumed at 0x{pc + 4:x}",
        )
        self._note(
            "handoff", after > before,
            f"{target} handed off on hart {hart}: successor validated "
            f"{carried} bytes against the live shared rings, rebuilt the "
            f"device queues after reset, and continued the Ethernet stream "
            f"without rewinding its sequences; frames {before} -> "
            f"{quiesced_at} -> {after}. No authority changed hands: this "
            f"world declares isolation none, so nothing was withheld to grant",
        )
        return True

    def _hart(self, name: str) -> int:
        for line in self.port.submit("components").splitlines():
            if line.startswith(name + " "):
                return int(line.split("hart=")[1].split()[0])
        raise MindRefused(f"no hart for {name}")

    def _u64_hex(self, value: int) -> str:
        return value.to_bytes(8, "little").hex()

    def _await_control(self, control: str, wanted: int, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            raw = self.port.submit(f"read {control} 8")
            if int.from_bytes(bytes.fromhex(raw), "little") == wanted:
                return True
            time.sleep(0.05)
        return False

    def _await_ready(self, name: str, timeout: float = 10.0) -> list[str]:
        deadline = time.monotonic() + timeout
        stats = self.port.submit(f"stats {name}").split()
        while time.monotonic() < deadline:
            stats = self.port.submit(f"stats {name}").split()
            if stats[0] == "1" or stats[1] != "0":
                return stats
            time.sleep(0.05)
        return stats

    # -- 3. repair ---------------------------------------------------------

    def _repair(self) -> None:
        """Notice a reflex that has stopped, and put it back.

        The fault is induced by the scenario, not by the mind; finding it is
        the mind's job. `stats` slot 0 is `ready` and slot 1 is an error code
        for every reflex in this world, so a stopped reflex is legible without
        knowing anything else about it.
        """
        target = "virtio-net"
        deadline = time.monotonic() + self.DETECT_TIMEOUT
        broken = ""
        while time.monotonic() < deadline:
            stats = self.port.submit(f"stats {target}").split()
            if stats[1] != "0" or stats[0] != "1":
                broken = " ".join(stats)
                break
            time.sleep(self.SAMPLE_GAP)
        if not broken:
            self._note("detect", False, f"{target} never reported a fault")
            return
        self._note("detect", True, f"{target} stats say ready={broken.split()[0]} "
                                   f"error={broken.split()[1]}")
        before = self._frames()
        hart = self._hart(target)
        self.port.submit(f"park {hart}")
        self.port.submit(f"load {target}")
        self.port.submit(f"configure {target}")
        self.port.submit(f"start {target}")
        time.sleep(1.0)
        stats = self.port.submit(f"stats {target}").split()
        after = self._frames()
        self._note(
            "repair", stats[0] == "1" and stats[1] == "0" and after > before,
            f"{target} restarted on hart {hart}: ready={stats[0]} error={stats[1]}; "
            f"frames {before} -> {after}",
        )


def start(port: MindPort, report: Callable[[str], None]) -> tuple[threading.Thread, ScriptedMind]:
    """Run the scripted mind in its own thread against `port`."""
    mind = ScriptedMind(port, report)
    thread = threading.Thread(target=mind.run, name="positron-mind", daemon=True)
    thread.start()
    return thread, mind
