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
dispatcher the operator console and `opctl` use — plus read-only observations
and three operator-side compositions (`load`, `configure`, `start`) that
expand into ordinary `peek`, `poke` and `run` verbs and are recorded in the
transcript like any others. There is no privileged path.

**The mind is told what happened, not what was hoped.** An answer comes back in
one of four forms, and they are different facts:

- plain text: the command finished;
- ``REFUSED ...``: the command was rejected and is known to have changed
  nothing, either because nothing was sent or because the gate said no;
- ``PARTIAL ...``: a composition stopped part way. The machine changed, or may
  have. The answer says which bytes were read back as written, which are
  uncertain and which were never sent;
- ``UNKNOWN ...``: one verb was sent and its effect was not observed. Either
  the port failed with it in flight, or the gate answered `busy`: it stopped
  waiting for a hart to take the request, and the request may still land.

`load` is the composition this matters for. It is several writes, so it can
stop after the first of them, and "refused" would then describe a machine that
holds half an image. It therefore inspects the bytes actually in memory before
it writes, reads each write back, and when it is asked again it reconciles
against what is really there instead of assuming a clean slate.

The mission is monitor, swap, repair; see `ScriptedMind`.
"""

from __future__ import annotations

from concurrent.futures import Future, TimeoutError as FutureTimeout
import hashlib
import math
import queue
import struct
import threading
import time
from typing import Any, Callable

from harness.devices.virtio_net import VirtioNetContinuation, VirtioNetError
from harness.elf import ElfImage
from harness.protocol import schema
from harness.protocol.schema import Nak, Priv
from harness.verbs.api import RigClosed, VerbError


class MindRefused(Exception):
    """The world refused a command, and it changed nothing.

    Raised for a rejection before anything was sent and for a verb the gate
    answered with a refusal. The mind is expected to cope.
    """


class MindUnsettled(Exception):
    """The machine changed, or may have, and the command did not finish.

    Deliberately not a `MindRefused`: a mind that treats this as "nothing
    happened" will act on a machine that is not the one it believes in.
    """


class MindPartial(MindUnsettled):
    """A composition stopped part way. The answer carries what is known."""


class MindUncertain(MindUnsettled):
    """A verb was sent and its effect was not observed.

    The port failed with it in flight, or the gate gave up waiting for a hart
    (`busy`) without withdrawing the request.
    """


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
        #: Every `load` attempt per component, oldest first: what was found in
        #: memory, what was written, and what was left unsettled. A retry
        #: reads the last entry to say what became of it.
        self.loads: dict[str, list[dict[str, Any]]] = {}
        self._load_chunks: dict[str, dict[str, Any]] = {}
        self._effect: dict[str, Any] | None = None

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
        if answer.startswith("PARTIAL "):
            raise MindPartial(answer)
        if answer.startswith("UNKNOWN "):
            raise MindUncertain(answer)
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
            self._effect = None
            try:
                answer = self._dispatch(command)
            except VerbError as exc:
                if exc.reason is Nak.BUSY:
                    # Not a refusal. The gate stopped waiting for a hart to
                    # take the request; it did not withdraw it. A `run`
                    # answered this way has been seen to start the hart two
                    # seconds later, so "changed nothing" would be false.
                    answer = (f"UNKNOWN (busy): {exc}; the gate stopped "
                              f"waiting for the hart and the request may "
                              f"still take effect")
                else:
                    answer = f"REFUSED ({exc.reason.name.lower()}): {exc}"
            except RigClosed as exc:
                # The port failed with this verb in flight. A refusal would
                # say the machine is unchanged, and nothing observed that.
                answer = (f"UNKNOWN (RigClosed): {exc}; the port failed with "
                          f"this command in flight and its effect was not "
                          f"observed")
            except Exception as exc:  # noqa: BLE001 - a mind must not crash the world
                answer = f"REFUSED ({type(exc).__name__}): {exc}"
            entry = {
                "ticket": ticket, "command": command, "answer": answer,
                "seconds": round(time.monotonic() - started, 6),
            }
            if self._effect is not None:
                entry["effect"] = self._effect
            self.log.append(entry)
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
            "load <component>           make memory match its image on disk:\n"
            "                           inspect, write what differs, read back\n"
            "verify <component>         compare memory with the image; writes nothing\n"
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

    #: States a chunk of an image can be left in by one `load` attempt.
    #:
    #: ``present``     inspected before writing and already equal to the image
    #: ``written``     poked, acknowledged, and read back equal to the image
    #: ``unverified``  poked and acknowledged; the read-back did not happen
    #: ``mismatch``    read back, and the bytes are not the image's
    #: ``uncertain``   the poke was sent and no answer came; it may have landed
    #: ``rejected``    the gate refused the poke and the old bytes are still there
    #: ``unsent``      this attempt never reached it
    LOAD_STATES = ("present", "written", "unverified", "mismatch", "uncertain",
                   "rejected", "unsent")
    #: States in which this attempt changed the machine, or may have.
    LOAD_TOUCHED = ("written", "unverified", "mismatch", "uncertain")

    def _image_chunks(self, name: str) -> tuple[list[tuple[int, bytes]], str]:
        """The image as wire-sized writes, and its identity.

        Everything here happens before a byte is sent, so every failure is a
        refusal in the strict sense: the machine is exactly as it was.
        """
        plan = self._component(name)
        try:
            image = ElfImage.from_file(plan["image"])
            segments = image.load_plan()
        except Exception as exc:  # noqa: BLE001 - reported, with what it means
            raise MindRefused(
                f"{name}: nothing was sent: {type(exc).__name__}: {exc}"
            ) from exc
        chunks = []
        digest = hashlib.sha256()
        for address, data in segments:
            digest.update(address.to_bytes(8, "little"))
            digest.update(len(data).to_bytes(8, "little"))
            digest.update(data)
            for offset in range(0, len(data), schema.MAX_PAYLOAD):
                chunks.append((address + offset, data[offset:offset + schema.MAX_PAYLOAD]))
        return chunks, "sha256:" + digest.hexdigest()

    @staticmethod
    def _ranges(chunks: list[tuple[int, bytes]], states: list[str]) -> list[dict[str, Any]]:
        """Adjacent chunks in one state, merged, so a megabyte is a few rows."""
        ranges: list[dict[str, Any]] = []
        for (address, data), state in zip(chunks, states, strict=True):
            last = ranges[-1] if ranges else None
            if (last and last["state"] == state
                    and last["address"] + last["length"] == address):
                last["length"] += len(data)
            else:
                ranges.append({"address": address, "length": len(data), "state": state})
        return ranges

    def _do_load(self, name: str = "", *_args: str) -> str:
        """Make memory match the component's image, and say how far it got.

        A load is many writes and may stop after any of them. So each chunk is
        inspected first, written only if it differs, and read back; the answer
        accounts for every byte of the image in one of `LOAD_STATES`. Nothing
        is assumed about what an earlier attempt left behind: a retry finds
        out by reading, and reports what became of the bytes the last attempt
        could not vouch for.
        """
        chunks, digest = self._image_chunks(name)
        rig = self.world.rig
        states = ["unsent"] * len(chunks)
        found: list[bool | None] = [None] * len(chunks)
        error = stage = ""
        writes_sent = 0
        for index, (address, data) in enumerate(chunks):
            try:
                stage = "inspect"
                before = rig.peek(address, len(data))
                found[index] = before == data
                if found[index]:
                    states[index] = "present"
                    continue
                stage = "write"
                writes_sent += 1
                rig.poke(address, data)
                states[index] = "unverified"
                stage = "verify"
                states[index] = (
                    "written" if rig.peek(address, len(data)) == data else "mismatch"
                )
            except VerbError as exc:
                error = f"{stage} at 0x{address:x}: gate refused ({exc.reason.name.lower()}): {exc}"
                if stage == "write":
                    # The gate answered, so it can be asked what is there now.
                    try:
                        after = rig.peek(address, len(data))
                    except Exception:  # noqa: BLE001 - then it stays unknown
                        states[index] = "uncertain"
                    else:
                        states[index] = (
                            "written" if after == data
                            else "rejected" if after == before else "mismatch"
                        )
                break
            except Exception as exc:  # noqa: BLE001 - reported, with what it means
                error = f"{stage} at 0x{address:x}: {type(exc).__name__}: {exc}"
                if stage == "write":
                    states[index] = "uncertain"
                break

        counts = {state: 0 for state in self.LOAD_STATES}
        for (_address, data), state in zip(chunks, states, strict=True):
            counts[state] += len(data)
        total = sum(counts.values())
        if counts["present"] + counts["written"] == total:
            outcome = "loaded"
        elif not any(counts[state] for state in self.LOAD_TOUCHED):
            outcome = "refused"
        else:
            outcome = "partial"

        history = self.loads.setdefault(name, [])
        previous = self._load_chunks.get(name)
        reconciled: dict[str, dict[str, int]] = {}
        stale = ""
        if previous and previous["outcome"] != "loaded":
            if previous["image"] != digest:
                stale = "the image on disk changed since the previous attempt"
            else:
                for (_address, data), was, now in zip(
                    chunks, previous["states"], found, strict=True
                ):
                    if was in ("present", "written") or now is None:
                        continue
                    row = reconciled.setdefault(was, {"landed": 0, "absent": 0})
                    row["landed" if now else "absent"] += len(data)
        progress: dict[str, Any] = {
            "command": "load", "component": name, "attempt": len(history) + 1,
            "outcome": outcome, "image": digest, "image_bytes": total,
            "bytes": counts, "writes_sent": writes_sent,
            "ranges": self._ranges(chunks, states),
        }
        if error:
            progress["error"] = error
        if reconciled:
            progress["reconciled_previous_attempt"] = reconciled
        if stale:
            progress["previous_attempt"] = stale
        history.append(progress)
        self._load_chunks[name] = {"image": digest, "states": states, "outcome": outcome}
        self._effect = progress

        tally = " ".join(f"{state}={counts[state]}" for state in self.LOAD_STATES)
        note = ""
        if reconciled:
            note = "; previous attempt reconciled from the actual bytes: " + ", ".join(
                f"{was} {row['landed']} landed/{row['absent']} absent"
                for was, row in sorted(reconciled.items())
            )
        elif stale:
            note = f"; {stale}, so it was not reconciled"
        if outcome == "loaded":
            return (f"loaded {name} {total} bytes: {counts['written']} written, "
                    f"{counts['present']} already present, every byte read "
                    f"back{note}")
        ranges = ", ".join(
            f"0x{row['address']:x}+{row['length']}={row['state']}"
            for row in progress["ranges"]
        )
        if outcome == "refused":
            return (f"REFUSED (load): {name} was not changed by this attempt "
                    f"({writes_sent} write(s) sent, none took effect): {error}; "
                    f"image={total} {tally}{note}")
        return (f"PARTIAL load {name}: {error or 'read-back does not match the image'}; "
                f"image={total} {tally}; {ranges}{note}; `load {name}` again "
                f"reconciles from the actual bytes")

    def _do_verify(self, name: str = "", *_args: str) -> str:
        """Compare memory with the component's image. Writes nothing.

        What a worker that did not make the last attempt can ask: this port's
        memory of a load does not outlive the port, and the machine's does. A
        running component's own counters and stack live in its image and will
        differ; this is meant for a parked one.
        """
        chunks, _digest = self._image_chunks(name)
        states = [
            "present" if self.world.rig.peek(address, len(data)) == data else "mismatch"
            for address, data in chunks
        ]
        matching = sum(len(data) for (_a, data), state in zip(chunks, states) if state == "present")
        total = sum(len(data) for _address, data in chunks)
        ranges = ", ".join(
            f"0x{row['address']:x}+{row['length']}={row['state']}"
            for row in self._ranges(chunks, states)
        )
        return (f"verify {name}: image={total} matching={matching} "
                f"differing={total - matching}; {ranges}")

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
        #
        # a7 is zeroed for a different reason: it is evidence. A reflex that
        # inherits a record puts a magic number there for its acknowledge
        # ecall, and a hart that ran one before still holds it. Zeroing it
        # here means that finding the magic afterwards shows *this* start
        # reached the acknowledge, not some earlier occupant.
        registers = {"sp": plan["sp"], "a0": 0, "a1": 0, "a7": 0}
        self.world.rig.run(plan["hart"], entry, registers, Priv.S)
        return (f"started {name} on hart {plan['hart']} at 0x{entry:x} "
                f"with a0=0 a1=0 a7=0")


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

    #: The reflex to replace is the NIC's, `virtio-net`. Doom's frames do not
    #: flow through it — the display reflex reads the ring directly — so
    #: replacing it is invisible to the game, which is the point, and is also
    #: why a rising frame counter says nothing about the handoff. The TCP
    #: session lives in `terminal-stream`, which is not touched, so it
    #: survives; the launcher's stream probe depends on that.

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

    def _note(self, step: str, ok: bool, detail: str,
              data: dict[str, Any] | None = None) -> None:
        """Record a step. `data` is what was measured, for whoever scores it.

        `ok` and `detail` are the mind's own reading. The numbers go beside
        them so that a verdict can be computed from the measurements and does
        not have to take the mind's sentence for it.
        """
        finding: dict[str, Any] = {"step": step, "ok": ok, "detail": detail}
        if data is not None:
            finding["data"] = data
        self.findings.append(finding)
        self.report(f"[{'ok ' if ok else 'FAIL'}] {step}: {detail}")

    def run(self) -> list[dict[str, Any]]:
        try:
            self._monitor()
            self._swap()
            self._repair()
        except MindPending as exc:
            self._note("mission", False, str(exc))
        except MindUnsettled as exc:
            # Not a refusal: the machine changed, or may have. Say so in those
            # words, so that nobody reads this as "nothing happened".
            self._note("mission", False, f"left unsettled: {exc}")
        except MindRefused as exc:
            self._note("mission", False, f"refused: {exc}")
        return self.findings

    def _rings(self) -> dict[str, list[int]]:
        """`rings` as numbers: {label: [producer, consumer]}."""
        rings = {}
        for part in self.port.submit("rings").split():
            label, _, pair = part.partition("=")
            producer, _, consumer = pair.partition("/")
            try:
                rings[label] = [int(producer), int(consumer)]
            except ValueError:
                # An answer that cannot be read is a missing sample, and is
                # scored as one; it is not a reason to lose the mission.
                continue
        return rings

    def _start(self, target: str) -> None:
        """Start a component, and do not resend a start that may have landed.

        `UNKNOWN` here means the hart may be running, now or shortly. Sending
        `start` again would run it twice from its entry; giving up would leave
        a machine nobody looked at. So the uncertainty is recorded and the
        caller goes on to do what it does anyway, which is to observe the
        component and act on what it finds.
        """
        try:
            self.port.submit(f"start {target}")
        except MindUncertain as exc:
            self._note(
                "start", False,
                f"whether {target} started was not observed ({exc}); looking "
                f"at the hart instead of starting it a second time",
            )

    def _load(self, target: str) -> bool:
        """Load an image, and continue from a load that stopped part way.

        A partial load is not a reason to give up and not a reason to carry on
        as if it had worked. Asking again makes the port read what is really
        in memory and write only what is missing. If that also stops short the
        component must not be started: half an image is not a reflex.
        """
        try:
            self.port.submit(f"load {target}")
            return True
        except MindPartial as first:
            try:
                answer = self.port.submit(f"load {target}")
            except MindPartial as second:
                self._note(
                    "load", False,
                    f"{target} is partly loaded and a second attempt did not "
                    f"finish it, so it was not started. First: {first}. "
                    f"Second: {second}",
                )
                return False
            self._note(
                "load", True,
                f"the first attempt stopped part way ({first}); the second "
                f"reconciled from the actual bytes: {answer}",
            )
            return True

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

        Be as exact about what is *measured*. The mind can read counters; it
        cannot put a frame on the cable. So it reports that the successor is
        ready and that no ring sequence is behind the record, and it records
        the numbers. Whether traffic then crosses the successor is measured by
        whoever holds the other end of the cable, and scored from that.
        """
        target = "virtio-net"
        fields = dict(
            part.split("=", 1)
            for part in self.port.submit(f"symbols {target}").split()
        )
        control = fields["control"]
        before = self._frames()
        rings_before = self._rings()

        self.port.submit(f"poke {control} {self._u64_hex(self.CONTROL_QUIESCE)}")
        if not self._await_control(control, self.CONTROL_QUIESCED):
            self._note("handoff", False, "the reflex never reported itself quiesced")
            return
        record = self.port.submit(
            f"read {fields['continuation']} {fields['continuation_bytes']}"
        )
        quiesced_at = self._frames()
        hart = self._hart(target)
        evidence: dict[str, Any] = {
            "target": target, "hart": hart,
            "record_hex": record, "record": self._decode_record(record),
            "rings_before": rings_before,
            "frames": {"before": before, "quiesced": quiesced_at},
        }

        self.port.submit(f"park {hart}")
        if not self._load(target):
            return
        self.port.submit(f"poke {fields['scratch']} {record}")
        self.port.submit(f"configure {target} continuation={fields['scratch']}")
        self._start(target)

        stats = self._await_ready(target)
        if stats[0] == "1" and stats[1] == "0":
            # Ready with nothing frozen: something answered the acknowledge.
            # The only evidence left that the record was used is what the
            # successor did with it.
            self._note_inherited(target, stats, evidence)
            self._note_handoff(target, hart, stats, evidence)
            return
        if stats[1] == "0":
            # Neither ready nor failed. That is what a successor waiting on
            # its acknowledge looks like, and it is also what one that never
            # ran looks like, so look before saying which. `start` zeroed a7;
            # finding the acknowledge magic there now means this successor
            # executed load_continuation, got a record back, and reached the
            # ecall. A zero error slot alone means nothing of the kind.
            state = self._snapshot(hart)
            if self._at_acknowledge(state):
                self._note(
                    "record-validated", True,
                    f"successor is frozen on its acknowledge ecall at "
                    f"pc=0x{state['pc']:x} with PXACKNOW in a7, which `start` "
                    f"had zeroed. It reaches that ecall only after "
                    f"load_continuation accepted the {len(record) // 2}-byte "
                    f"record: magic, version, length, flags, CRC32, a feature "
                    f"word equal to F_MAC, a MAC that fits 48 bits, and all "
                    f"four ring indices agreeing with the live shared rings. "
                    f"Not yet checked: the record's MAC against the device's "
                    f"own, which start_device does only after the acknowledge",
                    {"evidence": "acknowledge-ecall", "pc": state["pc"],
                     "mcause": state["mcause"], "a7": state["a7"],
                     "a7_zeroed_at_start": True, "successor_error": 0},
                )
                if self._rendezvous(target, hart, state, evidence):
                    return
            else:
                self._note(
                    "record-validated", False,
                    f"no evidence the successor ran its validation: it is "
                    f"neither ready nor failed, and hart {hart} is not waiting "
                    f"on the acknowledge (mcause={state['mcause']} "
                    f"a7=0x{state['a7']:x}). A successor that never ran "
                    f"reports the same zero error slot",
                    {"evidence": "none", "mcause": state["mcause"],
                     "a7": state["a7"], "successor_error": 0},
                )
            # Neither ready nor failed, and not resumed: the successor is
            # frozen mid-entry or never started. If it inherited a record it
            # took the fenced path, which ends in an ecall asking the gate to
            # end the rollback window and grant the withheld MMIO range.
            # Outside a prepared Stage-II transition nothing answers that
            # ecall, and an unrouted exception freezes the hart rather than
            # killing it.
            #
            # So the state copies (the record crossed the gap) but the
            # *consuming* of it is deliberately not available to an in-world
            # restart. A real handoff has to go through prepare/activate/
            # ack/finalize, which replaces the world rather than one reflex.
            evidence.update(successor_ready=False, successor_error=0)
            self._note(
                "handoff", False,
                "state arrived but ownership did not: the successor did not "
                "come up on the inherited record. acknowledge_transition is "
                "a commit boundary that grants the withheld MMIO range, not "
                "cleanup an in-world restart may skip -- "
                "device-continuation-v1 is fenced behind Stage-II, so an "
                "in-world reflex swap cannot consume it",
                evidence,
            )
        else:
            evidence.update(successor_ready=False, successor_error=int(stats[1]))
            self._note("handoff", False,
                       f"successor rejected the record: error={stats[1]}", evidence)
        # Leave the machine working rather than half-transitioned: start the
        # successor clean. The link resets, which is the cost the continuation
        # record exists to avoid.
        self.port.submit(f"park {hart}")
        if not self._load(target):
            return
        self.port.submit(f"configure {target}")
        self._start(target)
        stats = self._await_ready(target)
        self._note("fallback", stats[0] == "1" and stats[1] == "0",
                   f"{target} restarted without continuity: ready={stats[0]} "
                   f"error={stats[1]}")

    #: `a7` the reflex puts on its acknowledge ecall: "PXACKNOW".
    ACK_MAGIC = 0x5058_4143_4B4E_4F57
    #: RISC-V mcause for an environment call from S-mode.
    ECALL_FROM_S = 9

    @staticmethod
    def _decode_record(record: str) -> dict[str, int] | None:
        """The sequences and counters in a continuation record, or None.

        Decoded so they can be compared with the rings afterwards. A record
        this cannot parse is carried across anyway: judging it is the
        successor's job, and its refusal is the result worth having.
        """
        try:
            decoded = VirtioNetContinuation.decode(bytes.fromhex(record))
        except (ValueError, VirtioNetError):
            return None
        return {
            "rx_producer": decoded.rx_producer, "rx_consumer": decoded.rx_consumer,
            "tx_producer": decoded.tx_producer, "tx_consumer": decoded.tx_consumer,
            "nic_rx": decoded.nic_rx, "nic_tx": decoded.nic_tx,
            "drops": decoded.drops,
        }

    def _snapshot(self, hart: int) -> dict[str, int]:
        state = dict(
            part.split("=", 1)
            for part in self.port.submit(f"snapshot {hart}").split()
        )
        return {
            "pc": int(state["pc"], 0),
            "mcause": int(state.get("mcause", "0"), 0),
            "a7": int(state.get("a7", "0"), 0),
        }

    def _at_acknowledge(self, state: dict[str, int]) -> bool:
        return state["mcause"] == self.ECALL_FROM_S and state["a7"] == self.ACK_MAGIC

    def _note_inherited(self, target: str, stats: list[str],
                        evidence: dict[str, Any]) -> None:
        """Did a successor that came up unaided actually take the record?

        start_device copies the predecessor's packet counters into its own
        only from an inherited record, and a freshly loaded image starts them
        at zero. Counters at or above the record's, when the record's are not
        zero, are therefore evidence the record was used. Zero counters prove
        nothing either way, and that is reported as no evidence.
        """
        record = evidence["record"]
        counters = [int(value) for value in stats[2:4]]
        carried = (
            record is not None and len(counters) == 2
            and record["nic_rx"] + record["nic_tx"] > 0
            and counters[0] >= record["nic_rx"] and counters[1] >= record["nic_tx"]
        )
        data = {"evidence": "inherited-counters" if carried else "none",
                "record": record, "stats": [int(value) for value in stats],
                "successor_error": int(stats[1])}
        if carried:
            self._note(
                "record-validated", True,
                f"{target} came up with rx={counters[0]} tx={counters[1]}, "
                f"at or above the record's rx={record['nic_rx']} "
                f"tx={record['nic_tx']}; a fresh start counts from zero and "
                f"only an inherited record sets them", data,
            )
        else:
            self._note(
                "record-validated", False,
                f"{target} is ready, but nothing shows it used the record: "
                f"its counters are rx={counters[0] if counters else '?'} "
                f"tx={counters[1] if len(counters) > 1 else '?'} against a "
                f"record of {record}", data,
            )

    def _note_handoff(self, target: str, hart: int, stats: list[str],
                      evidence: dict[str, Any], suffix: str = "") -> None:
        """Report the handoff from measurements, and keep the measurements."""
        after = self._frames()
        rings_after = self._rings()
        record = evidence["record"]
        frames = evidence["frames"]
        frames["after"] = after
        evidence.update(
            rings_after=rings_after, stats_after=[int(value) for value in stats],
            successor_ready=stats[0] == "1" and stats[1] == "0",
            successor_error=int(stats[1]),
        )
        behind = None
        if record is not None and "eth_rx" in rings_after and "eth_tx" in rings_after:
            now = {
                "rx_producer": rings_after["eth_rx"][0],
                "rx_consumer": rings_after["eth_rx"][1],
                "tx_producer": rings_after["eth_tx"][0],
                "tx_consumer": rings_after["eth_tx"][1],
            }
            behind = [name for name, value in now.items() if value < record[name]]
        if behind is None:
            sequences = ("the ring sequences could not be compared with the "
                         "record, so nothing is claimed about the stream")
        elif behind:
            sequences = f"REWOUND: {', '.join(behind)} fell behind the record"
        else:
            sequences = (
                f"no ring sequence is behind the record (at quiesce rx="
                f"{record['rx_producer']}/{record['rx_consumer']} tx="
                f"{record['tx_producer']}/{record['tx_consumer']}; now rx="
                f"{rings_after['eth_rx'][0]}/{rings_after['eth_rx'][1]} tx="
                f"{rings_after['eth_tx'][0]}/{rings_after['eth_tx'][1]})"
            )
        self._note(
            "handoff",
            evidence["successor_ready"] and behind == [] and after > frames["before"],
            f"{target} handed off on hart {hart}: successor ready with no "
            f"error after rebuilding the device queues; {sequences}; the "
            f"application's frames went {frames['before']} -> "
            f"{frames['quiesced']} -> {after}. Not measured here: whether "
            f"traffic crosses the successor, which needs the other end of the "
            f"cable{suffix}",
            evidence,
        )

    def _rendezvous(self, target: str, hart: int, state: dict[str, int],
                    evidence: dict[str, Any]) -> bool:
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

        The caller has already established that `state` is the acknowledge
        ecall; a hart frozen on anything else is not answered.
        """
        pc = state["pc"]
        # Resume after the ecall with a0=0, the result the inline assembly
        # reads as success. `run` writes only the registers it is named, so the
        # rest of the frozen call frame is preserved exactly.
        self.port.submit(f"run {hart} 0x{pc + 4:x} a0=0 priv=S")
        stats = self._await_ready(target)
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
        self._note_handoff(
            target, hart, stats, evidence,
            ". No authority changed hands: this world declares isolation "
            "none, so nothing was withheld to grant",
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
                                   f"error={broken.split()[1]}",
                   {"target": target, "found": broken.split()})
        before = self._frames()
        hart = self._hart(target)
        self.port.submit(f"park {hart}")
        if not self._load(target):
            return
        self.port.submit(f"configure {target}")
        self._start(target)
        time.sleep(1.0)
        stats = self.port.submit(f"stats {target}").split()
        after = self._frames()
        self._note(
            "repair", stats[0] == "1" and stats[1] == "0" and after > before,
            f"{target} restarted on hart {hart}: ready={stats[0]} error={stats[1]}; "
            f"frames {before} -> {after}",
            {"target": target, "hart": hart, "found": broken.split(),
             "stats_after": stats},
        )


def start(port: MindPort, report: Callable[[str], None]) -> tuple[threading.Thread, ScriptedMind]:
    """Run the scripted mind in its own thread against `port`."""
    mind = ScriptedMind(port, report)
    thread = threading.Thread(target=mind.run, name="positron-mind", daemon=True)
    thread.start()
    return thread, mind
