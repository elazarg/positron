"""Tests for the transcript writer, the transcribing rig, replay and the differ.

The claim under test is DESIGN.md §2 claim 4: every mutation is a frame in the
transcript, replayable and diffable.  So the tests are built around a `FakeRig`
— a deterministic toy machine with a byte-addressed memory and a few harts —
which can be *perturbed* on demand.  A replayer that cannot notice a single
flipped byte in a poked payload is not evidence of anything.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Mapping
from unittest import mock

from harness.protocol.codec import Snapshot
from harness.protocol.schema import Nak, Priv, SNAPSHOT_CSRS, TICK_DEFAULT_US, XREGS
from harness.transcript import differ, integrity, replay as replay_mod
from harness.transcript.record import BlobStore, digest, sha256
from harness.transcript.replay import OBSERVE_WINDOW_S, load_rig, replay, validate
from harness.transcript.writer import (
    GAP_RECORD,
    SESSION_RECORD,
    Transcript,
    TranscriptError,
    TranscriptLocked,
    blob_root,
    read_transcript,
    scan,
)
from harness.verbs.api import (
    CAP_PEEK,
    CAP_POKE,
    CAP_REGS,
    CAP_RESET,
    CAP_RUN,
    CAP_PARK,
    CAP_SYSREG,
    Event,
    Hello,
    Rig,
    RouteTarget,
    VerbError,
    VerbUnsupported,
)


# --------------------------------------------------------------------------
# A toy machine
# --------------------------------------------------------------------------


class FakeHart:
    def __init__(self, hid: int):
        self.id = hid
        self.x = [0] * 32
        self.pc = 0
        self.priv = int(Priv.M)
        self.running = False
        self.csrs = {name: 0 for name in SNAPSHOT_CSRS}

    def snapshot(self) -> Snapshot:
        return Snapshot(tuple(self.x), self.pc, self.priv, dict(self.csrs))


class FakeRig(Rig):
    """A deterministic machine in a dict.  No QEMU, no clock, no I/O.

    `perturb_poke` corrupts the Nth (1-based) poke by flipping the low bit of
    its first byte — the smallest possible lie a backend can tell, and the one
    replay must still catch.

    `emit` makes the machine do something nobody asked for: it maps a verb name
    to events that are queued the first time that verb runs.  `late` holds
    (delay, event) pairs that only become visible `delay` seconds after the most
    recent verb, which is how a trap that is still on the wire looks to a
    caller.  `polls` records the timeout of every `poll_events`, so a test can
    see what an observation window cost.
    """

    name = "fake"
    capabilities = frozenset({CAP_PEEK, CAP_POKE, CAP_REGS, CAP_RUN, CAP_PARK,
                              CAP_SYSREG, CAP_RESET})

    def __init__(self, harts: int = 4, perturb_poke: int | None = None,
                 emit: Mapping[str, list[Event]] | None = None,
                 late: list[tuple[float, Event]] | None = None):
        self.nharts = harts
        self.perturb_poke = perturb_poke
        self.emit = {k: list(v) for k, v in (emit or {}).items()}
        self.late = list(late or [])
        self.polls: list[float] = []
        self.closed = False
        self.calls: list[tuple] = []
        self._last_call = time.monotonic()
        self._reset_state()

    def _reset_state(self) -> None:
        self.mem: dict[int, int] = {}
        self.harts = [FakeHart(i) for i in range(self.nharts)]
        self.pokes = 0
        self.events: list[Event] = []

    def _log(self, *call) -> None:
        """Note one verb, and let it provoke whatever `emit` says it provokes."""
        self.calls.append(call)
        self._last_call = time.monotonic()
        for event in self.emit.pop(call[0], ()):
            self._queue(event)

    def _queue(self, event: Event) -> None:
        self.events.append(event)

    # -- lifecycle ---------------------------------------------------------

    def hello(self) -> Hello:
        self._log("hello")
        return Hello(proto_ver=1, gate_ver=0, nharts=self.nharts, boot_hart=0,
                     gate_start=0x8000_0000, gate_len=0x1000,
                     dtb_addr=0x1000, dtb_len=64, tick_us=TICK_DEFAULT_US,
                     backend=self.name)

    def reset(self) -> Hello:
        self._log("reset")
        self._reset_state()
        return self.hello()

    def close(self) -> None:
        self.closed = True

    # -- verbs -------------------------------------------------------------

    def _hart(self, hart: int) -> FakeHart:
        if not 0 <= hart < self.nharts:
            raise VerbError(Nak.BAD_HART, f"no hart {hart}")
        return self.harts[hart]

    def peek(self, addr: int, length: int) -> bytes:
        self._log("peek", addr, length)
        return bytes(self.mem.get(addr + i, 0) for i in range(length))

    def poke(self, addr: int, data: bytes) -> None:
        self._log("poke", addr, bytes(data))
        self.pokes += 1
        payload = bytearray(data)
        if self.perturb_poke == self.pokes and payload:
            payload[0] ^= 0x01
        for i, b in enumerate(payload):
            self.mem[addr + i] = b

    def regs(self, hart: int) -> Snapshot:
        self._log("regs", hart)
        h = self._hart(hart)
        if h.running:
            raise VerbError(Nak.HART_RUNNING, f"hart {hart} is running")
        return h.snapshot()

    def run(self, hart: int, pc: int, regs: Mapping[str, int] | None = None,
            priv: Priv = Priv.M) -> None:
        self._log("run", hart, pc, dict(regs or {}), int(priv))
        h = self._hart(hart)
        h.pc = pc
        h.priv = int(priv)
        for name, value in (regs or {}).items():
            if name == "pc":
                h.pc = value
            elif name in XREGS:
                h.x[XREGS.index(name)] = value
            else:
                raise VerbError(Nak.BAD_ARGS, f"unknown register {name!r}")
        h.x[0] = 0
        h.running = True
        # A toy machine still produces events; the transcript must carry them.
        self.events.append(Event("tick", {"count": len(self.calls),
                                          "running_mask": self._mask()}))

    def park(self, hart: int) -> Snapshot:
        self._log("park", hart)
        h = self._hart(hart)
        h.running = False
        h.pc += 4  # it "executed" one instruction: parking is a mutation
        return h.snapshot()

    def sysreg(self, csr: int | str, rw: str = "r", value: int | None = None,
               hart: int = 0) -> int:
        self._log("sysreg", csr, rw, value, hart)
        h = self._hart(hart)
        key = str(csr)
        if rw == "w":
            h.csrs[key] = int(value or 0)
        return h.csrs.get(key, 0)

    def poll_events(self, timeout: float = 0.0) -> list[Event]:
        self.polls.append(timeout)
        if self.late and not self.events:
            # Something is still on its way. Wait for it as long as the caller
            # is willing to, and no longer.
            due = self._last_call + min(delay for delay, _ in self.late)
            time.sleep(max(0.0, min(timeout, due - time.monotonic())))
        now = time.monotonic()
        for item in list(self.late):
            if now >= self._last_call + item[0]:
                self.late.remove(item)
                self._queue(item[1])
        out, self.events = self.events, []
        return out

    def _mask(self) -> int:
        return sum(1 << h.id for h in self.harts if h.running)


class SinkRig(FakeRig):
    """A fake with the gate rig's event plumbing.

    Like `GatePortRig`, it shows an installed sink every event at the moment it
    is ingested, and its first `hello()` reads the machine's opening `hello`
    frame off the wire and keeps it as the result rather than leaving it queued.
    `reboot()` is the machine announcing itself again, unasked.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sink = None
        self.booted = False

    def set_event_sink(self, sink) -> bool:
        self.sink = sink
        return True

    def _queue(self, event: Event) -> None:
        super()._queue(event)
        if self.sink is not None:
            self.sink(event)

    def _hello_fields(self) -> dict:
        return {"proto_ver": 1, "gate_ver": 0, "nharts": self.nharts, "boot_hart": 0}

    def hello(self) -> Hello:
        if not self.booted:
            self.booted = True
            self._queue(Event("hello", self._hello_fields()))
            self.events.pop()  # consumed here: it is this call's result
        return super().hello()

    def reboot(self) -> None:
        self._queue(Event("hello", self._hello_fields()))


# --------------------------------------------------------------------------
# Shared scaffolding
# --------------------------------------------------------------------------

BIG = bytes(range(200))  # > INLINE_MAX, so it must be offloaded to a blob


def _perturbed_rig() -> FakeRig:
    """Factory form, for exercising the replay CLI's --rig module:Factory."""
    return FakeRig(perturb_poke=2)


@contextlib.contextmanager
def quiet():
    """Run a CLI without spraying its report over the test output."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        yield buf


def drive(rig: Rig) -> list:
    """One fixed session, used for record, replay and pass-through comparison."""
    out = []
    out.append(rig.hello())
    rig.poke(0x8000_0000, b"hello from positron\n")
    rig.poke(0x8000_1000, BIG)
    out.append(rig.peek(0x8000_0000, 19))
    out.append(rig.peek(0x8000_1000, 200))
    out.append(rig.regs(1))
    rig.run(1, 0x8000_0000, {"a0": 42, "sp": 0x8000_2000}, Priv.M)
    out.append(rig.poll_events())
    out.append(rig.park(1))
    out.append(rig.sysreg("mstatus", "w", 0x1800, 1))
    out.append(rig.sysreg("mstatus", "r", None, 1))
    try:
        rig.tick(1000)  # unsupported on the fake rig: a refusal is history
    except VerbUnsupported as exc:
        out.append(("unsupported", exc.verb))
    try:
        rig.regs(99)  # bad hart: a mechanical refusal
    except VerbError as exc:
        out.append(("refused", exc.reason))
    return out


class TranscriptCase(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="positron-transcript-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path(self, name: str = "session.jsonl") -> str:
        return os.path.join(self.dir, name)

    def record_session(self, path: str | None = None, rig: FakeRig | None = None):
        from harness.verbs.transcribe import TranscribingRig

        path = path or self.path()
        rig = rig or FakeRig()
        t = Transcript(path, meta={"backend": rig.name,
                                   "capabilities": sorted(rig.capabilities)})
        wrapped = TranscribingRig(rig, t)
        try:
            results = drive(wrapped)
            t.note("wrote the greeting, then parked hart 1", task="T1")
        finally:
            wrapped.close()
            t.close()
        return path, rig, results

    def lines(self, path: str) -> list[dict]:
        with open(path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def record(self, name: str, steps, rig: FakeRig | None = None) -> str:
        """Record whatever `steps(wrapped_rig)` does, and nothing else."""
        from harness.verbs.transcribe import TranscribingRig

        path = self.path(name)
        t = Transcript(path)
        try:
            steps(TranscribingRig(rig or FakeRig(), t))
        finally:
            t.close()
        return path


# --------------------------------------------------------------------------
# Writer
# --------------------------------------------------------------------------


class TestWriter(TranscriptCase):
    def test_header_and_sequence(self):
        path, rig, _ = self.record_session()
        recs = read_transcript(path)
        head = recs[0]
        self.assertEqual((head.seq, head.dir, head.name), (0, "note", SESSION_RECORD))
        self.assertEqual(head.args["backend"], "fake")
        self.assertIn(CAP_PEEK, head.args["capabilities"])
        self.assertEqual(head.args["schema"], 1)
        self.assertIn("t_iso", head.args)
        self.assertIn("git", head.args)
        self.assertEqual([r.seq for r in recs], list(range(len(recs))))

    def test_every_line_is_one_json_object(self):
        path, _, _ = self.record_session()
        with open(path, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.endswith(b"\n"))
        self.assertNotIn(b"\r", raw)  # LF only, even on a Windows host
        for line in raw.decode().splitlines():
            json.loads(line)

    def test_refusals_are_records_not_holes(self):
        path, _, _ = self.record_session()
        recs = read_transcript(path)
        refusals = [r for r in recs if not r.ok]
        names = {r.name: r for r in refusals}
        self.assertIn("tick", names, "an unsupported verb must leave a record")
        self.assertEqual(names["tick"].error, "unsupported")
        self.assertIsNone(names["tick"].result_digest)
        self.assertIn("regs", names)
        self.assertEqual(names["regs"].error, "bad_hart")

    def test_events_recorded(self):
        path, _, _ = self.record_session()
        evts = [r for r in read_transcript(path) if r.dir == "evt"]
        self.assertEqual([r.name for r in evts], ["tick"])
        self.assertEqual(evts[0].args["running_mask"], 0b10)

    def test_blob_offloading(self):
        path, _, _ = self.record_session()
        recs = read_transcript(path)
        pokes = [r for r in recs if r.name == "poke"]
        small, big = pokes[0].args["data"], pokes[1].args["data"]
        self.assertIn("hex", small)
        self.assertNotIn("blob", small)
        self.assertNotIn("hex", big, "a 200-byte poke must not be inlined")
        self.assertEqual(big["len"], 200)
        self.assertEqual(big["blob"], big["sha256"])
        store = BlobStore(blob_root(path))
        self.assertTrue(store.has(big["blob"]))
        self.assertEqual(store.get(big["blob"]), BIG)
        # The peek that read those bytes back is offloaded the same way.
        peek = [r for r in recs if r.name == "peek"][1]
        self.assertEqual(peek.result["blob"], digest(BIG))
        self.assertEqual(peek.result_digest, digest(BIG))

    def test_no_blob_dir_without_big_payloads(self):
        path = self.path("small.jsonl")
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 0, "data": b"\x01\x02"}, result=None)
        self.assertFalse(os.path.exists(blob_root(path)),
                         "a session with no large payload must not litter a blobs dir")

    def test_seq_property_and_resume(self):
        path = self.path("resume.jsonl")
        with Transcript(path) as t:
            self.assertEqual(t.seq, 1)  # header took seq 0
            t.note("first")
            self.assertEqual(t.seq, 2)
        with Transcript(path) as t:
            self.assertEqual(t.seq, 3, "reopening continues the same history")
            self.assertTrue(read_transcript(path)[2].args["resumed"])
            t.note("second")
        self.assertEqual([r.seq for r in read_transcript(path)], [0, 1, 2, 3])

    def test_closed_transcript_refuses_writes(self):
        from harness.transcript.writer import TranscriptError

        t = Transcript(self.path("closed.jsonl"))
        t.close()
        t.close()  # idempotent
        with self.assertRaises(TranscriptError):
            t.note("too late")

    def test_unencodable_record_costs_no_sequence_number(self):
        path = self.path("bad.jsonl")
        with Transcript(path) as t:
            with self.assertRaises(TypeError):
                t.note("nope", thing=object())
            self.assertEqual(t.seq, 1)
            t.note("recovered")
        recs = read_transcript(path)
        self.assertEqual([r.seq for r in recs], [0, 1])
        self.assertEqual(recs[1].args["text"], "recovered")

    def test_concurrent_writers_never_interleave_a_line(self):
        """The rig may poll events from one thread while verbs run in another."""
        path = self.path("threads.jsonl")
        with Transcript(path) as t:
            def spam(tag: int) -> None:
                for i in range(50):
                    t.event("tick", {"count": i, "running_mask": tag})

            threads = [threading.Thread(target=spam, args=(n,)) for n in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
        recs = read_transcript(path)
        self.assertEqual(len(recs), 1 + 8 * 50)
        self.assertEqual([r.seq for r in recs], list(range(len(recs))))

    def test_exit_records_the_exception(self):
        path = self.path("aborted.jsonl")
        with self.assertRaises(ValueError):
            with Transcript(path) as t:
                t.note("about to fail")
                raise ValueError("boom")
        last = read_transcript(path)[-1]
        self.assertEqual(last.args["text"], "session aborted")
        self.assertIn("boom", last.args["exception"])


# --------------------------------------------------------------------------
# The wrapper must not change the machine
# --------------------------------------------------------------------------


class TestTranscribingRig(TranscriptCase):
    def test_faithful_passthrough(self):
        from harness.verbs.transcribe import TranscribingRig

        bare = FakeRig()
        bare_results = drive(bare)

        watched_inner = FakeRig()
        t = Transcript(self.path("watched.jsonl"))
        watched = TranscribingRig(watched_inner, t)
        watched_results = drive(watched)
        t.close()

        self.assertEqual(bare_results, watched_results)
        self.assertEqual(bare.calls, watched_inner.calls,
                         "the wrapper must issue exactly the same calls")
        self.assertEqual(bare.mem, watched_inner.mem)
        self.assertEqual([h.snapshot() for h in bare.harts],
                         [h.snapshot() for h in watched_inner.harts])

    def test_identity_and_capabilities_pass_through(self):
        from harness.verbs.transcribe import TranscribingRig

        inner = FakeRig()
        t = Transcript(self.path("caps.jsonl"))
        self.addCleanup(t.close)
        w = TranscribingRig(inner, t)
        self.assertEqual(w.name, inner.name)
        self.assertEqual(w.capabilities, inner.capabilities)
        self.assertTrue(w.supports(CAP_POKE))
        self.assertFalse(w.supports("tick"))
        data = w.peek(0x1000, 4)
        self.assertIsInstance(data, bytes)
        w.close()
        self.assertTrue(inner.closed, "close must reach the machine")
        w.close()  # idempotent, and still idempotent once the transcript is gone
        t.close()
        w.close()

    def test_a_machine_that_went_away_is_recorded_as_such(self):
        from harness.verbs.api import RigClosed
        from harness.verbs.transcribe import TranscribingRig

        class DeadRig(FakeRig):
            def peek(self, addr: int, length: int) -> bytes:
                raise RigClosed("qemu exited")

        path = self.path("dead.jsonl")
        t = Transcript(path)
        w = TranscribingRig(DeadRig(), t)
        with self.assertRaises(RigClosed):
            w.peek(0x8000_0000, 4)
        t.close()
        last = read_transcript(path)[-1]
        self.assertEqual((last.name, last.ok, last.error), ("peek", False, "rig-closed"))

    def test_exception_object_is_reraised_unchanged(self):
        from harness.verbs.transcribe import TranscribingRig

        inner = FakeRig()
        t = Transcript(self.path("exc.jsonl"))
        self.addCleanup(t.close)
        w = TranscribingRig(inner, t)
        with self.assertRaises(VerbUnsupported) as ctx:
            w.route(9, RouteTarget.port())
        self.assertEqual(ctx.exception.verb, "route")
        self.assertEqual(ctx.exception.backend, "fake")

    def test_a_transcript_that_cannot_be_written_stops_the_session(self):
        """An unrecordable call raises — loudly, and not as a VerbError."""
        from harness.verbs.transcribe import TranscribingRig

        inner = FakeRig()
        t = Transcript(self.path("unwritable.jsonl"))
        self.addCleanup(t.close)
        w = TranscribingRig(inner, t)
        with self.assertRaises(TypeError) as ctx:
            w.sysreg(object(), "r", None, 0)  # args are not JSON-encodable
        self.assertNotIsInstance(ctx.exception, VerbError)
        self.assertEqual(inner.calls[-1][0], "sysreg", "the verb did happen")

    def test_chunked_helpers_record_each_chunk(self):
        from harness.verbs.transcribe import TranscribingRig

        inner = FakeRig()
        path = self.path("chunks.jsonl")
        t = Transcript(path)
        w = TranscribingRig(inner, t)
        w.poke_chunked(0x8000_0000, bytes(300), chunk=128)
        t.close()
        pokes = [r for r in read_transcript(path) if r.name == "poke"]
        self.assertEqual([r.args["addr"] for r in pokes],
                         [0x8000_0000, 0x8000_0080, 0x8000_0100])

    def test_ingested_event_is_recorded_without_explicit_poll(self):
        """A wire event is history even when the caller never drains its queue."""
        from harness.verbs.transcribe import TranscribingRig

        class SinkRig(FakeRig):
            def __init__(self):
                super().__init__()
                self.sink = None

            def set_event_sink(self, sink):
                self.sink = sink
                return True

            def peek(self, addr: int, length: int) -> bytes:
                value = super().peek(addr, length)
                event = Event("trap", {"hart": 2, "cause": 5})
                self.events.append(event)
                if self.sink is not None:
                    self.sink(event)
                return value

        path = self.path("unsolicited.jsonl")
        t = Transcript(path)
        w = TranscribingRig(SinkRig(), t)
        w.peek(0x8000_0000, 4)
        # Draining later must not transcribe the same observed event twice.
        self.assertEqual(len(w.poll_events()), 1)
        w.close()
        t.close()

        records = read_transcript(path)
        interesting = [(r.dir, r.name) for r in records
                       if r.name in {"peek", "trap"}]
        self.assertEqual(interesting, [("cmd", "peek"), ("evt", "trap")])


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------


class TestUnknownOutcomes(TranscriptCase):
    def test_lost_reply_cannot_establish_replay_or_equality(self):
        args = {"addr": 0x1000, "data": b"write"}
        with Transcript(self.path("refused")) as t:
            t.cmd("poke", args)
            t.cmd("poke", args, ok=False, error="gate_range")
        for error in ("rig-closed", "exception", "timeout", "unrecognized"):
            with self.subTest(error=error):
                path = self.path(error)
                with Transcript(path) as t:
                    t.cmd("poke", args)
                    t.cmd("poke", args, ok=False, error=error)
                rig = FakeRig()
                result = replay(path, rig, strict=False, observe_window=0)
                self.assertFalse(result.ok)
                self.assertIn("unknown outcome", result.detail)
                self.assertNotIn("refusal", result.detail)
                self.assertEqual(rig.calls, [])
                self.assertEqual(differ.compare(path, path).status, 2)
                diff = differ.compare(path, self.path("refused"))
                self.assertEqual(diff.status, 1)
                self.assertIn(f"unknown({error}) -> refused(gate_range)", "\n".join(diff.lines))

    def test_unsupported_is_not_a_match_for_a_different_refusal(self):
        with Transcript(self.path()) as t:
            t.cmd("tick", {"period_us": 1000}, ok=False, error="out_of_range")
        result = replay(self.path(), FakeRig(), observe_window=0)
        self.assertFalse(result.ok)
        self.assertIn("unsupported", result.detail)
        self.assertIn("out_of_range", result.detail)


class TestReplay(TranscriptCase):
    def test_round_trip(self):
        path, rig, _ = self.record_session()
        fresh = FakeRig()
        result = replay(path, fresh)
        self.assertTrue(result.ok, result.detail)
        self.assertIsNone(result.divergence)
        cmds = [r for r in read_transcript(path) if r.dir == "cmd"]
        self.assertEqual(result.compared, len(cmds))
        self.assertGreater(result.compared, 10)
        # And the machine really is in the same state afterwards.
        self.assertEqual(fresh.mem, rig.mem)
        self.assertEqual([h.snapshot() for h in fresh.harts],
                         [h.snapshot() for h in rig.harts])

    def test_replay_from_blobs(self):
        """The big poke replays out of the blob store, not out of the log."""
        path, rig, _ = self.record_session()
        for rec in read_transcript(path):
            if rec.name == "poke" and rec.args["data"]["len"] == 200:
                self.assertNotIn("hex", rec.args["data"])
        fresh = FakeRig()
        self.assertTrue(replay(path, fresh).ok)
        self.assertEqual(bytes(fresh.mem[0x8000_1000 + i] for i in range(200)), BIG)

    def test_divergence_on_a_flipped_byte(self):
        path, _, _ = self.record_session()
        result = replay(path, FakeRig(perturb_poke=2))
        self.assertFalse(result.ok)
        self.assertIsNotNone(result.divergence)
        self.assertEqual(result.divergence.name, "peek")
        self.assertEqual(result.divergence.args["addr"], 0x8000_1000)
        self.assertIn("result digest mismatch", result.detail)
        self.assertIn("first differing byte at offset 0", result.detail)
        self.assertIn("recorded", result.detail)

    def test_divergence_stops_at_the_first_one(self):
        path, _, _ = self.record_session()
        result = replay(path, FakeRig(perturb_poke=1))
        self.assertFalse(result.ok)
        recs = [r for r in read_transcript(path) if r.dir == "cmd"]
        first_peek = next(r for r in recs if r.name == "peek")
        self.assertEqual(result.divergence.seq, first_peek.seq)
        self.assertLess(result.compared, len(recs))

    def test_divergence_when_the_rig_refuses(self):
        class NarrowRig(FakeRig):
            """Introduces itself the same way, but only hart 0 really exists."""

            def _hart(self, hart: int) -> FakeHart:
                if hart:
                    raise VerbError(Nak.BAD_HART, f"no hart {hart}")
                return super()._hart(hart)

        path, _, _ = self.record_session()
        result = replay(path, NarrowRig())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "regs")
        self.assertEqual(result.divergence.args["hart"], 1)
        self.assertIn("bad_hart", result.detail)

    def test_divergence_when_the_machine_is_a_different_machine(self):
        """A 1-hart rig cannot replay a 4-hart transcript, and says so at hello."""
        path, _, _ = self.record_session()
        result = replay(path, FakeRig(harts=1))
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "hello")
        self.assertIn("nharts    : 4 recorded, 1 observed", result.detail)
        # ... but a cross-backend comparison may legitimately ignore hello.
        self.assertNotEqual(replay(path, FakeRig(harts=1), strict=False).divergence.name,
                            "hello")

    def test_divergence_when_the_rig_is_more_capable(self):
        class TickingRig(FakeRig):
            capabilities = FakeRig.capabilities | {"tick"}

            def tick(self, period_us: int) -> int:
                return period_us

        path, _, _ = self.record_session()
        result = replay(path, TickingRig())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "tick")
        self.assertIn("succeeded where the transcript recorded a refusal", result.detail)

    def test_snapshot_divergence_names_the_register(self):
        path = self.path("snap.jsonl")
        rig = FakeRig()
        from harness.verbs.transcribe import TranscribingRig

        t = Transcript(path)
        w = TranscribingRig(rig, t)
        w.run(0, 0x8000_0000, {"a0": 1}, Priv.M)
        w.park(0)
        t.close()

        class SkewedRig(FakeRig):
            def park(self, hart: int) -> Snapshot:
                snap = super().park(hart)
                return Snapshot(snap.x, snap.pc + 8, snap.priv, snap.csrs)

        result = replay(path, SkewedRig())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "park")
        self.assertIn("pc      :", result.detail)
        self.assertIn("0x0000000080000004 recorded", result.detail)

    def test_non_strict_tolerates_observations_only(self):
        path, _, _ = self.record_session()

        class DriftingPeek(FakeRig):
            def peek(self, addr: int, length: int) -> bytes:
                data = bytearray(super().peek(addr, length))
                if data:
                    data[0] ^= 0xFF  # an observation that cannot be reproduced
                return bytes(data)

        self.assertFalse(replay(path, DriftingPeek(), strict=True).ok)
        loose = replay(path, DriftingPeek(), strict=False)
        self.assertTrue(loose.ok, loose.detail)
        self.assertEqual(loose.tolerated, 2)

        # `park` is the case where "mutation" and "observation" come apart, and
        # the protocol says so explicitly (schema.RESULT_IS_OBSERVATION): parking
        # a hart mutates the machine and is always re-executed, but the register
        # file it hands back is wherever that hart happened to be when the
        # interrupt landed. A hart spinning in `wfi; j -4` is at one of two
        # addresses depending on host timing, and the moment the operator chose
        # to park is on the mind's clock, so no amount of -icount makes it
        # reproducible (DESIGN.md §16). Under strict=True it must still diverge —
        # that is `test_park_snapshot_divergence_names_the_register` above.
        class DriftingPark(FakeRig):
            def park(self, hart: int) -> Snapshot:
                snap = super().park(hart)
                return Snapshot(snap.x, snap.pc + 4, snap.priv, snap.csrs)

        self.assertFalse(replay(path, DriftingPark(), strict=True).ok,
                         "a park snapshot mismatch is a divergence under strict replay")
        loose_park = replay(path, DriftingPark(), strict=False)
        self.assertTrue(loose_park.ok, loose_park.detail)

        # What strict=False must never forgive is a mutation whose *reply* is a
        # deterministic function of the command. `tick` is the one such verb:
        # it answers with the period it actually installed, and a machine that
        # clamps differently is a different machine.
        from harness.protocol.schema import TICK_MIN_US
        from harness.verbs.api import CAP_TICK
        from harness.verbs.transcribe import TranscribingRig

        class TickingRig(FakeRig):
            capabilities = FakeRig.capabilities | {CAP_TICK}

            def tick(self, period_us: int) -> int:
                return max(TICK_MIN_US, period_us)

        tick_path = self.path("tick.jsonl")
        t = Transcript(tick_path)
        w = TranscribingRig(TickingRig(), t)
        w.tick(100_000)
        t.close()

        class DriftingTick(TickingRig):
            def tick(self, period_us: int) -> int:
                return super().tick(period_us) // 2

        never = replay(tick_path, DriftingTick(), strict=False)
        self.assertFalse(never.ok, "a mutation's deterministic reply is never tolerable")
        self.assertEqual(never.divergence.name, "tick")

    def test_a_named_volatile_region_is_tolerated_even_under_strict(self):
        """The mechanism that made strict replay usable at all.

        QEMU regenerates `/chosen/rng-seed` every boot, so a transcript that peeked
        the device tree could never replay strictly — and both demos fell back to
        `strict=False`, which tolerates every observation rather than one named
        one. A named region says which bytes and why, and the result reports both.
        """
        path = self.path("volatile.jsonl")
        from harness.verbs.transcribe import TranscribingRig

        rig = FakeRig()
        t = Transcript(path)
        TranscribingRig(rig, t).peek(0x1000, 16)
        t.close()

        class Drifting(FakeRig):
            def peek(self, addr, length):
                return bytes((b + 1) & 0xFF for b in super().peek(addr, length))

        # Unnamed: a divergence, as it should be.
        self.assertFalse(replay(path, Drifting(), strict=True).ok)

        # Named: tolerated, counted separately, and the reason is reported.
        result = replay(path, Drifting(), strict=True,
                        volatile=[(0x1000, 0x1010, "a seed, regenerated every boot")])
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.volatile, 1)
        self.assertEqual(result.tolerated, 0, "a named region is not a tolerance")
        self.assertIn("a seed", result.detail)

    def test_a_volatile_region_does_not_excuse_a_read_outside_it(self):
        path = self.path("volatile2.jsonl")
        from harness.verbs.transcribe import TranscribingRig

        t = Transcript(path)
        TranscribingRig(FakeRig(), t).peek(0x2000, 16)
        t.close()

        class Drifting(FakeRig):
            def peek(self, addr, length):
                return bytes((b + 1) & 0xFF for b in super().peek(addr, length))

        result = replay(path, Drifting(), strict=True,
                        volatile=[(0x1000, 0x1010, "elsewhere")])
        self.assertFalse(result.ok, "the named region is somewhere else entirely")

    def test_notes_are_never_replayed(self):
        path, _, _ = self.record_session()
        result = replay(path, FakeRig())
        notes = [r for r in read_transcript(path) if r.dir in ("note", "evt")]
        self.assertEqual(result.skipped, len(notes))

    def test_a_lost_blob_blames_the_transcript_not_the_machine(self):
        path, _, _ = self.record_session()
        os.remove(BlobStore(blob_root(path)).path(digest(BIG)))
        result = replay(path, FakeRig())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "poke")
        self.assertIn("the transcript is incomplete", result.detail)
        self.assertIn("is unavailable", result.detail)

    def test_unrecoverable_result_is_admitted_in_the_report(self):
        """An incomplete result must stop replay before even the first write."""
        from harness.verbs.transcribe import TranscribingRig

        path = self.path("bigpeek.jsonl")
        t = Transcript(path)
        w = TranscribingRig(FakeRig(), t)
        w.poke(0x8000_0000, b"\x01\x02\x03\x04")  # inline: still replayable
        w.peek(0x8000_0000, 200)                  # result is offloaded to a blob
        t.close()
        shutil.rmtree(blob_root(path))            # ... and the blob is lost

        class DriftingPeek(FakeRig):
            def peek(self, addr: int, length: int) -> bytes:
                return bytes(length)

        rig = DriftingPeek()
        result = replay(path, rig)
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "peek")
        self.assertIn("blob is missing", result.detail)
        self.assertEqual(rig.calls, [])

    def test_unknown_verb_is_reported(self):
        path = self.path("weird.jsonl")
        with Transcript(path) as t:
            t.cmd("teleport", {"where": "mars"}, result=1)
        result = replay(path, FakeRig())
        self.assertFalse(result.ok)
        self.assertIn("unknown verb 'teleport'", result.detail)

    def test_malformed_record_blames_the_transcript(self):
        """A record missing a field is a bad log, not a bad machine."""
        path = self.path("malformed.jsonl")
        with Transcript(path) as t:
            t.cmd("peek", {"addr": 0x8000_0000}, result=b"\x00")  # no "length"
        result = replay(path, FakeRig())
        self.assertFalse(result.ok)
        self.assertIn("the transcript is incomplete", result.detail)
        self.assertIn("malformed arguments", result.detail)


# --------------------------------------------------------------------------
# A session that died mid-write
# --------------------------------------------------------------------------


class TestCrashedSession(TranscriptCase):
    def test_both_commands_report_incomplete_tails_and_use_the_same_window(self):
        from harness.cli import main

        for cut in ("none", "half", "whole", "seal"):
            with self.subTest(cut=cut):
                path = self.path(cut + ".jsonl")
                with Transcript(path) as t:
                    t.cmd("poke", {"addr": 5, "data": b"abc"})
                    t.note("end")
                if cut == "half":
                    self.truncate_mid_line(path)
                elif cut == "whole":
                    with open(path, "rb") as f:
                        lines = f.readlines()
                    with open(path, "wb") as f:
                        f.writelines(lines[:-1])
                elif cut == "seal":
                    os.unlink(integrity.seal_path(path))
                expected = 0 if cut == "none" else 2
                rig = FakeRig()
                with quiet() as out, mock.patch("harness.rig.factory.open_rig", return_value=rig):
                    self.assertEqual(main(["replay", path, "--window", "0"]), expected)
                self.assertTrue(rig.closed)
                self.assertIn("watched 0s", out.getvalue())
                self.assertIn("INCOMPLETE" if expected else "OK", out.getvalue())
                with quiet():
                    self.assertEqual(replay_mod.main([
                        path, "--rig", f"{__name__}:FakeRig", "--window", "0"]), expected)
                    self.assertEqual(main(["replay", path, "--rig", "none"]), expected)

    def test_invalid_window_does_not_launch_a_rig(self):
        from harness.cli import main

        with quiet(), mock.patch("harness.rig.factory.open_rig") as opener:
            for arg in ("-1", "inf", "nan"):
                self.assertEqual(main(["replay", self.path(), "--window", arg]), 2)
            opener.assert_not_called()

    def truncate_mid_line(self, path: str) -> int:
        """Chop the file inside its last line, as a killed process would."""
        with open(path, "rb") as f:
            raw = f.read()
        last = raw.rsplit(b"\n", 2)[-2]
        cut = len(raw) - len(last) - 1 + len(last) // 2
        with open(path, "wb") as f:
            f.write(raw[:cut])
        return cut

    def test_truncated_transcript_still_parses(self):
        path, _, _ = self.record_session()
        whole = read_transcript(path)
        self.truncate_mid_line(path)
        sc = scan(path)
        self.assertTrue(sc.truncated)
        self.assertEqual(sc.corrupt, 0)
        self.assertEqual(len(sc.records), len(whole) - 1)
        self.assertEqual([r.seq for r in sc.records], [r.seq for r in whole[:-1]])
        self.assertTrue(any("truncated" in p for p in sc.problems))

    def test_strict_read_refuses_a_truncated_transcript(self):
        from harness.transcript.writer import TranscriptError

        path, _, _ = self.record_session()
        self.truncate_mid_line(path)
        with self.assertRaises(TranscriptError):
            read_transcript(path, tolerant=False)

    def test_truncated_transcript_still_replays_up_to_the_cut(self):
        path, _, _ = self.record_session()
        self.truncate_mid_line(path)
        result = replay(path, FakeRig())
        self.assertTrue(result.ok, result.detail)
        self.assertGreater(result.compared, 5)

    def test_reopening_never_appends_onto_a_torn_line(self):
        path, _, _ = self.record_session()
        self.truncate_mid_line(path)
        torn = scan(path)
        with Transcript(path) as t:
            t.note("picking up the pieces")
        sc = scan(path)
        self.assertFalse(sc.truncated)
        # The torn record is lost; every complete record before it survives,
        # and the new session's records parse. The loss is a declared gap now,
        # not an unexplained bad line: see TestTornReopen.
        self.assertEqual(sc.corrupt, 0)
        self.assertEqual(len(sc.gaps), 1)
        self.assertEqual([r.seq for r in sc.records][:len(torn.records)],
                         [r.seq for r in torn.records])
        self.assertEqual(sc.records[-1].args["text"], "picking up the pieces")


# --------------------------------------------------------------------------
# What the replayed machine did that nobody asked for
# --------------------------------------------------------------------------

TRAP = Event("trap", {"hart": 1, "cause": 2, "epc": 0x1000, "tval": 0})
HELLO = Event("hello", {"proto_ver": 1, "gate_ver": 0, "nharts": 4, "boot_hart": 0})


class TestObservationWindow(TranscriptCase):
    """Replay must notice a discrete event the recording does not have.

    REVIEW.md §2: a command-only history replayed on a machine that trapped was
    reported as "all results matched", because events were only ever polled
    for when the recording expected one.
    """

    def one_poke(self) -> str:
        return self.record("one.jsonl", lambda w: w.poke(0x1000, b"\x00\x00\x00\x00"))

    def test_a_quiet_machine_matches_and_the_result_states_the_window(self):
        result = replay(self.one_poke(), FakeRig())
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.window, OBSERVE_WINDOW_S)
        self.assertIn("no unrecorded discrete event", result.detail)
        self.assertIn(f"watched {OBSERVE_WINDOW_S:g}s after the last record", result.detail)

    def test_an_unrecorded_trap_is_a_divergence_that_names_it(self):
        rig = FakeRig(emit={"poke": [TRAP]})
        result = replay(self.one_poke(), rig)
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "poke")
        self.assertIn("discrete event the transcript does not record", result.detail)
        self.assertIn('trap {"cause":2,"epc":4096,"hart":1,"tval":0}', result.detail)
        self.assertIn("in the drain straight after this command", result.detail)
        self.assertEqual(rig.events, [], "the trap was read, not left queued")

    def test_it_is_reported_at_the_command_that_provoked_it(self):
        path = self.record("three.jsonl", lambda w: (
            w.poke(0x1000, b"a"), w.poke(0x2000, b"b"), w.peek(0x1000, 1)))
        rig = FakeRig(emit={"poke": [TRAP]})
        result = replay(path, rig)
        self.assertFalse(result.ok)
        self.assertEqual(result.compared, 1)
        self.assertEqual([call[0] for call in rig.calls], ["poke"],
                         "everything after a divergence is meaningless")

    def test_a_trap_still_on_the_wire_is_seen_within_the_window(self):
        rig = FakeRig(late=[(0.05, TRAP)])
        result = replay(self.one_poke(), rig, observe_window=0.5)
        self.assertFalse(result.ok)
        self.assertIn("within 0.5s after the last record", result.detail)
        self.assertIn("trap", result.detail)

    def test_the_window_bounds_what_a_match_claims(self):
        """Nobody waited, so the result may not say that nothing came."""
        rig = FakeRig(late=[(0.2, TRAP)])
        result = replay(self.one_poke(), rig, observe_window=0.0)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.window, 0.0)
        self.assertIn("watched 0s after the last record", result.detail)
        self.assertEqual(len(rig.late), 1, "the trap is still on its way")

    def test_stream_events_stay_exempt(self):
        noise = [Event("tick", {"count": 1}), Event("tick", {"count": 2}),
                 Event("uart", {"text": "x"})]
        rig = FakeRig(emit={"poke": noise}, late=[(0.02, Event("tick", {"count": 3}))])
        result = replay(self.one_poke(), rig, observe_window=0.1)
        self.assertTrue(result.ok, result.detail)

    def test_a_recorded_trap_is_claimed_wherever_it_lands(self):
        """Control: the same event on both sides matches, and only one of it."""
        path = self.record("trap.jsonl", lambda w: (
            w.poke(0x1000, b"a"), w.peek(0x1000, 1), w.poll_events()),
            FakeRig(emit={"peek": [TRAP]}))
        self.assertEqual([r.name for r in read_transcript(path) if r.dir == "evt"], ["trap"])
        # In replay it arrives one command earlier than the recording polled it.
        early = replay(path, FakeRig(emit={"poke": [TRAP]}))
        self.assertTrue(early.ok, early.detail)
        twice = replay(path, FakeRig(emit={"poke": [TRAP], "peek": [TRAP]}))
        self.assertFalse(twice.ok)
        self.assertEqual(twice.divergence.name, "peek")
        self.assertIn("1 'trap' event(s) in the whole transcript", twice.detail)

    def test_a_recorded_trap_that_never_comes_is_a_divergence(self):
        path = self.record("trap.jsonl", lambda w: (w.poke(0x1000, b"a"), w.poll_events()),
                           FakeRig(emit={"poke": [TRAP]}))
        result = replay(path, FakeRig(), event_timeout=0.1)
        self.assertFalse(result.ok)
        self.assertEqual((result.divergence.dir, result.divergence.name), ("evt", "trap"))
        self.assertIn("did not produce the 'trap' event", result.detail)

    def test_loose_replay_does_not_forgive_an_unrecorded_event(self):
        """strict=False is about observation results. A trap is not one."""
        result = replay(self.one_poke(), FakeRig(emit={"poke": [TRAP]}), strict=False)
        self.assertFalse(result.ok)
        self.assertIn("does not record", result.detail)

    def test_a_torn_final_record_is_named_as_a_suspect(self):
        """The recorded machine may have trapped: the record that says so is torn."""
        path = self.path("torn-trap.jsonl")
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 0x1000, "data": b"a"})
            t.event("trap", TRAP.fields)
        with open(path, "rb") as f:
            raw = f.read()
        with open(path, "wb") as f:
            f.write(raw[:-20])
        self.assertTrue(scan(path).truncated)
        result = replay(path, FakeRig(emit={"poke": [TRAP]}))
        self.assertFalse(result.ok, "an event with no intact record is not a match")
        self.assertIn("final record is torn; it may have been this event", result.detail)

    def test_a_rig_that_dies_while_watched_is_a_divergence_not_a_crash(self):
        from harness.verbs.api import RigClosed

        class Dying(FakeRig):
            def poll_events(self, timeout: float = 0.0) -> list[Event]:
                raise RigClosed("no watchdog tick for 3.0s")

        result = replay(self.one_poke(), Dying())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "poke")
        self.assertIn("failed while replay was watching", result.detail)
        self.assertIn("RigClosed: no watchdog tick", result.detail)

    def test_the_drains_cost_one_zero_timeout_poll_per_command(self):
        path, _, _ = self.record_session()
        commands = len([r for r in read_transcript(path) if r.dir == "cmd"])

        rig = FakeRig()
        self.assertTrue(replay(path, rig, observe_window=0.0).ok)
        self.assertEqual(rig.polls, [0.0] * (commands + 1))

        rig = FakeRig()
        started = time.monotonic()
        self.assertTrue(replay(path, rig).ok)
        elapsed = time.monotonic() - started
        self.assertEqual(rig.polls[:commands], [0.0] * commands)
        self.assertTrue(all(0.0 <= t <= OBSERVE_WINDOW_S for t in rig.polls[commands:]))
        self.assertGreaterEqual(elapsed, OBSERVE_WINDOW_S)
        self.assertLess(elapsed, OBSERVE_WINDOW_S + 2.0, "the final wait is paid once")


class TestRebootIsHistory(TranscriptCase):
    """A `hello` nobody asked for is the machine rebooting, and it is recorded."""

    def session(self, name: str, reboot: bool) -> str:
        rig = SinkRig()

        def steps(w):
            w.hello()
            w.poke(0x1000, b"a")
            if reboot:
                rig.reboot()
            w.peek(0x1000, 1)

        return self.record(name, steps, rig)

    def events(self, path: str) -> list[str]:
        return [r.name for r in read_transcript(path) if r.dir == "evt"]

    def test_the_opening_hello_is_a_result_and_a_reboot_is_an_event(self):
        self.assertEqual(self.events(self.session("plain.jsonl", False)), [])
        path = self.session("reboot.jsonl", True)
        self.assertEqual(self.events(path), ["hello"])
        records = read_transcript(path)
        self.assertEqual([r.name for r in records if r.dir == "cmd"], ["hello", "poke", "peek"])
        evt = next(r for r in records if r.dir == "evt")
        self.assertEqual(evt.args, HELLO.fields)

    def test_a_reset_consumes_its_own_hello_too(self):
        class Rebooting(SinkRig):
            def reset(self) -> Hello:
                self.booted = False
                return super().reset()

        path = self.record("reset.jsonl", lambda w: (w.hello(), w.reset()), Rebooting())
        self.assertEqual(self.events(path), [])

    def test_replay_matches_a_reboot_that_happens_again(self):
        path = self.session("reboot.jsonl", True)
        result = replay(path, SinkRig(emit={"peek": [HELLO]}))
        self.assertTrue(result.ok, result.detail)

    def test_a_recorded_reboot_that_does_not_happen_is_a_divergence(self):
        path = self.session("reboot.jsonl", True)
        result = replay(path, SinkRig(), event_timeout=0.1)
        self.assertFalse(result.ok)
        self.assertEqual((result.divergence.dir, result.divergence.name), ("evt", "hello"))
        self.assertIn("did not produce the 'hello' event", result.detail)

    def test_an_unrecorded_reboot_is_a_divergence(self):
        path = self.session("plain.jsonl", False)
        result = replay(path, SinkRig(emit={"peek": [HELLO]}))
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "peek")
        self.assertIn("does not record", result.detail)
        self.assertIn("hello {", result.detail)

    def test_loose_replay_matches_the_reboot_but_not_what_the_machine_says(self):
        path = self.session("reboot.jsonl", True)
        other = Event("hello", dict(HELLO.fields, gate_ver=9))
        strict = replay(path, SinkRig(emit={"peek": [other]}))
        self.assertFalse(strict.ok)
        self.assertIn("hello fields differ", strict.detail)
        loose = replay(path, SinkRig(emit={"peek": [other]}), strict=False)
        self.assertTrue(loose.ok, loose.detail)
        self.assertFalse(replay(path, SinkRig(), strict=False, event_timeout=0.1).ok,
                         "the reboot itself is never optional")


class TestBackendEvents(TranscriptCase):
    """Events that only the puppet produces must be able to match themselves."""

    class Stopping(FakeRig):
        skew = 0

        def park(self, hart: int) -> Snapshot:
            snap = super().park(hart)
            self._queue(Event("stop", {"hart": hart, "signal": 5, "pc": snap.pc + self.skew,
                                       "reason": "swbreak", "snapshot": snap}))
            self._queue(Event("host-watchdog", {"harts": [hart], "after_s": 2.0,
                                                "note": "host-side comeback",
                                                "pcs": {hart: snap.pc}}))
            return snap

    def recorded(self) -> str:
        return self.record("stop.jsonl", lambda w: (w.park(1), w.poll_events()),
                           self.Stopping())

    def test_a_stop_and_a_host_watchdog_replay(self):
        path = self.recorded()
        self.assertEqual([r.name for r in read_transcript(path) if r.dir == "evt"],
                         ["stop", "host-watchdog"])
        result = replay(path, self.Stopping(), event_timeout=0.1)
        self.assertTrue(result.ok, result.detail)

    def test_a_stop_somewhere_else_is_a_divergence(self):
        class Elsewhere(self.Stopping):
            skew = 4

        result = replay(self.recorded(), Elsewhere(), event_timeout=0.1)
        self.assertFalse(result.ok)
        self.assertIn("stop fields differ", result.detail)
        self.assertIn("'pc': 4", result.detail)
        self.assertIn("'pc': 8", result.detail)

    def test_a_stop_that_does_not_happen_is_a_divergence(self):
        result = replay(self.recorded(), FakeRig(), event_timeout=0.1)
        self.assertFalse(result.ok)
        self.assertIn("did not produce the 'stop' event", result.detail)

    def test_bytes_and_snapshots_compare_by_value(self):
        """A live `bytes` field and its recorded payload are the same thing."""
        big = Event("blob", {"data": BIG, "small": b"ab", "snapshot": FakeHart(0).snapshot()})
        path = self.record("blob.jsonl", lambda w: (w.poke(0x1000, b"a"), w.poll_events()),
                           FakeRig(emit={"poke": [big]}))
        self.assertTrue(replay(path, FakeRig(emit={"poke": [big]})).ok)
        other = Event("blob", dict(big.fields, data=BIG[::-1]))
        self.assertFalse(replay(path, FakeRig(emit={"poke": [other]})).ok)


class TestRigSpec(unittest.TestCase):
    """`--rig` takes factory.py's spec syntax, colon and all."""

    def test_a_backend_with_options_goes_to_the_factory(self):
        for spec in ("gate:kernel=build/gate/gate.elf", "gate:kernel=build/gate/gate.elf,harts=4",
                     "serial:path=/dev/ttyUSB0,baud=115200", "m1:harts=2", "gate", "puppet"):
            with mock.patch("harness.rig.factory.open_rig", return_value="a rig") as opened:
                self.assertEqual(load_rig(spec), "a rig", spec)
            opened.assert_called_once_with(spec)

    def test_none_opens_nothing(self):
        with mock.patch("harness.rig.factory.open_rig") as opened:
            self.assertIsNone(load_rig("none"))
        opened.assert_not_called()

    def test_a_module_factory_is_still_importable(self):
        with mock.patch("harness.rig.factory.open_rig") as opened:
            self.assertIsInstance(load_rig(f"{__name__}:FakeRig"), FakeRig)
        opened.assert_not_called()

    def test_a_spec_that_is_neither_says_what_was_expected(self):
        for spec in ("no_such_module_anywhere:Thing", f"{__name__}:NoSuchFactory"):
            with self.assertRaises(SystemExit) as ctx:
                load_rig(spec)
            self.assertIn("expected a backend", str(ctx.exception))

    def test_an_unknown_backend_with_options_is_refused_by_the_factory(self):
        with self.assertRaises(SystemExit) as ctx:
            load_rig("warpdrive:kernel=x")
        self.assertIn("unknown backend", str(ctx.exception))


# --------------------------------------------------------------------------
# One writer, and what it does with a file a dead writer left behind
# --------------------------------------------------------------------------


class TestOneWriter(TranscriptCase):
    def test_a_second_writer_is_refused(self):
        path = self.path("locked.jsonl")
        first = Transcript(path)
        self.addCleanup(first.close)
        self.assertTrue(first.locked)
        with open(path, "rb") as f:
            before = f.read()
        with self.assertRaises(TranscriptLocked) as ctx:
            Transcript(path)
        self.assertIsInstance(ctx.exception, TranscriptError)
        self.assertIn(path, str(ctx.exception))
        self.assertIn("already open for writing", str(ctx.exception))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before, "the refused opener wrote nothing")
        first.note("still mine")
        first.close()
        self.assertEqual([r.seq for r in read_transcript(path)], [0, 1])

    def test_the_lock_ends_with_the_writer(self):
        path = self.path("handover.jsonl")
        with Transcript(path) as t:
            t.note("first")
        with Transcript(path) as t:
            self.assertTrue(t.locked)
            t.note("second")
        self.assertEqual([r.seq for r in read_transcript(path)], [0, 1, 2, 3])
        self.assertEqual(validate(path), [])

    def test_a_writer_in_another_process_is_refused(self):
        path = self.path("other-process.jsonl")
        probe = ("import sys\n"
                 "from harness.transcript.writer import Transcript, TranscriptLocked\n"
                 "try:\n"
                 "    Transcript(sys.argv[1]).close()\n"
                 "except TranscriptLocked:\n"
                 "    sys.exit(7)\n")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with Transcript(path) as t:
            held = subprocess.run([sys.executable, "-c", probe, path], cwd=root,
                                  capture_output=True, timeout=60)
            t.note("undisturbed")
        self.assertEqual(held.returncode, 7, held.stderr.decode())
        free = subprocess.run([sys.executable, "-c", probe, path], cwd=root,
                              capture_output=True, timeout=60)
        self.assertEqual(free.returncode, 0, free.stderr.decode())
        self.assertEqual([r.seq for r in read_transcript(path)], [0, 1, 2])

    def test_readers_are_not_locked_out(self):
        path = self.path("read.jsonl")
        with Transcript(path) as t:
            t.note("visible while open")
            self.assertEqual(len(read_transcript(path)), 2)
            self.assertEqual(scan(path).seal_state, "open")
            self.assertEqual(validate(path), ["missing transcript seal, ending unverified"])
        self.assertEqual(validate(path), [])


class TestRecordChain(TranscriptCase):
    def test_links_span_sessions_and_end_outside_the_log(self):
        path = self.path()
        with Transcript(path) as t:
            t.note("one")
        with Transcript(path) as t:
            t.note("two")
        with open(path, "rb") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 4)
        head = sha256(b"")
        for line in lines:
            self.assertEqual(json.loads(line)["prev_sha256"], head)
            head = sha256(line[:-1])
        seal = integrity.seal_path(path)
        self.assertEqual(integrity.read_seal(seal), (4, head))
        self.assertEqual(integrity.verify_lines(lines, seal), [])
        self.assertEqual(scan(path).seal_state, "sealed")

    def test_line_boundary_cut_cannot_be_hidden_by_reopening(self):
        path = self.path()
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 7, "data": b"removed"})
        with open(path, "rb") as f:
            first = f.readline()
        with open(path, "wb") as f:
            f.write(first)
        self.assertEqual(scan(path).seal_state, "short")
        self.assertTrue(scan(path).truncated)
        self.assertTrue(any("seal names 2 records" in p for p in validate(path)))
        self.assertEqual(differ.compare(path, path).status, 2)
        with self.assertRaisesRegex(TranscriptError, "missing records"):
            Transcript(path)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), first)
        self.assertTrue(integrity.verify_lines([first], integrity.seal_path(path)))

    def test_edited_middle_and_last_lines_stop_before_a_replay(self):
        path = self.path()
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 1, "data": b"value"})
            t.note("ending")
        with open(path, "rb") as f:
            original = f.read()
        for old, new in ((b'"addr":1', b'"addr":2'), (b"ending", b"edited")):
            with self.subTest(old=old):
                with open(path, "wb") as f:
                    f.write(original.replace(old, new))
                self.assertEqual(scan(path).seal_state, "broken")
                rig = FakeRig()
                self.assertFalse(replay(path, rig, observe_window=0).ok)
                self.assertFalse(rig.calls)

    def test_an_unsealed_prefix_can_be_continued(self):
        path = self.path()
        with Transcript(path) as t:
            t.note("one")
        os.unlink(integrity.seal_path(path))
        self.assertEqual(differ.compare(path, path).status, 2)
        with Transcript(path) as t:
            t.note("continued")
        self.assertEqual(validate(path), [])
        self.assertEqual(scan(path).seal_state, "sealed")

    def test_failed_publication_does_not_lose_previous_checkpoint_or_lock(self):
        path = self.path()
        with Transcript(path):
            pass
        seal = integrity.seal_path(path)
        before = integrity.read_seal(seal)
        with mock.patch.object(integrity.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                with Transcript(path) as t:
                    t.note("unsynced end")
        self.assertEqual(integrity.read_seal(seal), before)
        self.assertFalse(any(name.startswith(".seal-") for name in os.listdir(self.dir)))
        self.assertEqual(scan(path).seal_state, "open")
        with Transcript(path):
            pass
        self.assertEqual(validate(path), [])

    def test_pre_chain_histories_are_explicitly_legacy(self):
        path = self.path()
        line = b'{"seq":0,"dir":"note","name":"session","args":{}}\n'
        with open(path, "wb") as f:
            f.write(line)
        self.assertEqual(scan(path).seal_state, "legacy")
        self.assertEqual(validate(path), [])
        self.assertEqual(integrity.verify_lines([line], integrity.seal_path(path)), [])
        with Transcript(path) as t:
            t.note("continued")
        self.assertEqual(scan(path).records[1].prev_sha256, sha256(line[:-1]))
        self.assertEqual(validate(path), [])


class TestTornReopen(TranscriptCase):
    """A transcript resumed after a torn final line: prefix, explicit gap, suffix.

    REVIEW.md §2: the writer used to newline-terminate the torn line and carry
    on, which left an unparseable interior line that validation and replay
    rejected for ever after.
    """

    TORN = b'{"args":{"addr":4096,"da'

    def torn_then_resumed(self, lost: bytes | None = None) -> tuple[str, bytes]:
        """Record a poke, die mid-record, reopen on the same machine, peek.

        With `lost`, the record that was torn described a real second poke: the
        machine has it, the transcript does not.  Returns (path, the bytes the
        dead writer left).
        """
        from harness.verbs.transcribe import TranscribingRig

        path = self.path("torn.jsonl")
        machine = FakeRig()
        t = Transcript(path)
        TranscribingRig(machine, t).poke(0x1000, b"ab")
        t.close()
        if lost is not None:
            machine.poke(0x1000, lost)
        with open(path, "ab") as f:
            f.write(self.TORN)
        with open(path, "rb") as f:
            left = f.read()
        t = Transcript(path)
        TranscribingRig(machine, t).peek(0x1000, 2)
        t.close()
        return path, left

    def test_the_damaged_bytes_are_preserved_and_marked(self):
        path, left = self.torn_then_resumed()
        with open(path, "rb") as f:
            now = f.read()
        self.assertTrue(now.startswith(left + b"\n"), "nothing before the tear was rewritten")

        sc = scan(path)
        self.assertEqual((sc.corrupt, sc.truncated, len(sc.gaps)), (0, False, 1))
        gap = sc.gaps[0]
        self.assertEqual(gap.data, self.TORN + b"\n")
        self.assertEqual(gap.offset, len(left) - len(self.TORN))
        self.assertEqual(now[gap.offset:gap.offset + len(gap.data)], gap.data)
        self.assertEqual(gap.sha256, sha256(gap.data))
        self.assertEqual(gap.after_seq, 1)

        names = [(r.seq, r.dir, r.name) for r in sc.records]
        self.assertEqual(names, [(0, "note", SESSION_RECORD), (1, "cmd", "poke"),
                                 (2, "note", GAP_RECORD), (3, "note", SESSION_RECORD),
                                 (4, "cmd", "peek")])
        marker = sc.records[2]
        self.assertEqual(marker.args["after_seq"], 1)
        self.assertEqual(marker.args["damaged_len"], len(gap.data))
        self.assertEqual(marker.args["damaged_sha256"], gap.sha256)
        self.assertEqual(marker.args["cause"], "torn final line")
        self.assertTrue(sc.records[3].args["resumed"])

    def test_validate_names_the_gap_and_nothing_else(self):
        path, _ = self.torn_then_resumed()
        problems = validate(path)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("explicit gap after seq 1", problems[0])
        self.assertIn("at least one record is lost", problems[0])
        self.assertNotIn("unparseable", problems[0])
        self.assertEqual(validate(path, allow_gaps=True), [])

    def test_replay_crosses_the_gap_and_says_so(self):
        """The rule: nothing is replayed for the gap, and it forgives nothing."""
        path, _ = self.torn_then_resumed()
        rig = FakeRig()
        result = replay(path, rig)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.gaps, 1)
        self.assertEqual(result.compared, 2)
        self.assertEqual([call[0] for call in rig.calls], ["poke", "peek"])
        self.assertIn("1 explicit gap(s) in the history, after seq 1", result.detail)
        self.assertIn("final machine state is not established", result.detail)

    def test_a_suffix_that_depended_on_the_lost_record_diverges(self):
        path, _ = self.torn_then_resumed(lost=b"zz")
        result = replay(path, FakeRig())
        self.assertFalse(result.ok, "a lost mutation must not replay as a match")
        self.assertEqual(result.divergence.name, "peek")
        self.assertEqual(result.gaps, 1)
        self.assertIn("result digest mismatch", result.detail)
        self.assertIn("this follows the explicit gap after seq 1", result.detail)

    def test_an_event_lost_in_the_gap_is_not_forgiven_but_the_gap_is_named(self):
        """The torn record was a trap. Replay sees the trap and has no record of it."""
        path = self.path("lost-event.jsonl")
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 0x1000, "data": b"ab"})
        with open(path, "ab") as f:
            f.write(b'{"args":{"cause":2,"epc":4096,"ha')
        with Transcript(path) as t:
            t.cmd("peek", {"addr": 0x1000, "length": 2}, result=b"ab")
        self.assertEqual(validate(path, allow_gaps=True), [])
        result = replay(path, FakeRig(emit={"poke": [TRAP]}))
        self.assertFalse(result.ok, "the gap does not license an unrecorded event")
        self.assertIn("does not record", result.detail)
        self.assertIn("explicit gap after seq 1; the record lost there may have been "
                      "this event", result.detail)
        self.assertTrue(replay(path, FakeRig()).ok, "control: without the trap it matches")

    def test_a_divergence_before_the_gap_does_not_blame_it(self):
        path, _ = self.torn_then_resumed()

        class Refusing(FakeRig):
            def poke(self, addr: int, data: bytes) -> None:
                raise VerbError(Nak.BAD_ARGS, "no")

        result = replay(path, Refusing())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "poke")
        self.assertNotIn("explicit gap", result.detail)

    def test_a_marker_must_match_the_bytes_above_it(self):
        path, left = self.torn_then_resumed()
        with open(path, "rb") as f:
            whole = f.read()
        at = len(left) - len(self.TORN)

        edited = self.path("edited.jsonl")
        with open(edited, "wb") as f:
            f.write(whole[:at] + b"X" + whole[at + 1:])
        removed = self.path("removed.jsonl")
        with open(removed, "wb") as f:
            f.write(whole[:at] + whole[at + len(self.TORN) + 1:])

        for damaged in (edited, removed):
            sc = scan(damaged)
            self.assertEqual(sc.gaps, [], damaged)
            self.assertGreaterEqual(sc.corrupt, 1, damaged)
            self.assertTrue(any("gap marker at seq 2" in p for p in sc.problems), sc.problems)
            self.assertTrue(validate(damaged, allow_gaps=True), "allowing gaps allows gaps only")
            rig = FakeRig()
            result = replay(damaged, rig)
            self.assertFalse(result.ok)
            self.assertIn("Invalid history", result.detail)
            self.assertEqual(rig.calls, [], "refused before the first side effect")

    def test_an_unmarked_damaged_line_is_still_corruption(self):
        path, _, _ = self.record_session()
        with open(path, "rb") as f:
            lines = f.read().splitlines(keepends=True)
        with open(path, "wb") as f:
            f.write(b"".join(lines[:3]) + b"{\n" + b"".join(lines[3:]))
        sc = scan(path)
        self.assertEqual((sc.corrupt, sc.gaps), (1, []))
        self.assertFalse(replay(path, FakeRig()).ok)

    def test_a_clean_reopen_appends_a_header_and_nothing_else(self):
        path = self.path("clean.jsonl")
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 0x1000, "data": b"ab"})
        with open(path, "rb") as f:
            before = f.read()
        with Transcript(path) as t:
            t.note("second session")
        with open(path, "rb") as f:
            after = f.read()
        self.assertTrue(after.startswith(before))
        added = [json.loads(line) for line in after[len(before):].splitlines()]
        self.assertEqual([(o["seq"], o["dir"], o["name"]) for o in added],
                         [(2, "note", SESSION_RECORD), (3, "note", "note")])
        self.assertTrue(added[0]["args"]["resumed"])
        sc = scan(path)
        self.assertEqual((sc.corrupt, sc.truncated, sc.gaps, sc.problems), (0, False, [], []))
        self.assertEqual(validate(path), [])
        result = replay(path, FakeRig())
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.gaps, 0)
        self.assertNotIn("gap", result.detail)

    def test_a_record_missing_only_its_newline_is_kept(self):
        path = self.path("no-newline.jsonl")
        with Transcript(path) as t:
            t.note("whole")
        with open(path, "rb") as f:
            raw = f.read()
        with open(path, "wb") as f:
            f.write(raw[:-1])
        with Transcript(path) as t:
            t.note("next")
        sc = scan(path)
        self.assertEqual((sc.corrupt, sc.truncated, sc.gaps), (0, False, []))
        self.assertEqual([r.seq for r in sc.records], [0, 1, 2, 3])
        self.assertEqual(sc.records[1].args["text"], "whole")
        self.assertEqual(validate(path), [])

    def test_a_gap_is_marked_once(self):
        path, _ = self.torn_then_resumed()
        with Transcript(path) as t:
            t.note("third session")
        sc = scan(path)
        self.assertEqual(len(sc.gaps), 1)
        self.assertEqual([r.name for r in sc.records].count(GAP_RECORD), 1)
        self.assertEqual([r.seq for r in sc.records], list(range(len(sc.records))))
        self.assertEqual(validate(path, allow_gaps=True), [])

    def test_a_crash_while_marking_is_picked_up_by_the_next_reopen(self):
        """Terminated but unmarked: the state between the newline and the marker."""
        path = self.path("half-marked.jsonl")
        with Transcript(path) as t:
            t.note("before")
        with open(path, "ab") as f:
            f.write(self.TORN + b"\n")
        self.assertEqual(scan(path).corrupt, 1)
        with Transcript(path) as t:
            t.note("after")
        sc = scan(path)
        self.assertEqual((sc.corrupt, len(sc.gaps)), (0, 1))
        self.assertEqual(sc.gaps[0].data, self.TORN + b"\n")
        self.assertEqual(sc.records[2].args["cause"], "unparseable final lines")
        self.assertEqual(validate(path, allow_gaps=True), [])

    def test_a_torn_header_leaves_a_gap_before_the_header(self):
        path = self.path("torn-header.jsonl")
        with open(path, "wb") as f:
            f.write(b'{"args":{"backend":"fa')
        with Transcript(path) as t:
            t.cmd("poke", {"addr": 0x1000, "data": b"ab"})
        sc = scan(path)
        self.assertEqual([(r.seq, r.name) for r in sc.records],
                         [(0, GAP_RECORD), (1, SESSION_RECORD), (2, "poke")])
        self.assertEqual(sc.gaps[0].after_seq, -1)
        self.assertIn("before any record", validate(path)[0])
        self.assertEqual(validate(path, allow_gaps=True), [])
        self.assertTrue(replay(path, FakeRig()).ok)

    def test_the_tail_scan_crosses_block_boundaries(self):
        """A long intact record resumes; a long damaged tail is one gap."""
        intact = self.path("long-intact.jsonl")
        with Transcript(intact) as t:
            t.note("x" * 200_000)
        with Transcript(intact) as t:
            self.assertEqual(t.seq, 3)
        self.assertEqual(validate(intact), [])

        damaged = self.path("long-damaged.jsonl")
        with Transcript(damaged) as t:
            t.note("before")
        with open(damaged, "ab") as f:
            f.write(b'{"args":{"text":"' + b"y" * 200_000)
        with Transcript(damaged) as t:
            self.assertEqual(t.seq, 4)
        sc = scan(damaged)
        self.assertEqual((sc.corrupt, len(sc.gaps)), (0, 1))
        self.assertEqual(len(sc.gaps[0].data), 200_000 + 17 + 1)

    def test_the_cli_counts_a_gap_unless_told_it_is_acceptable(self):
        from harness.cli import main

        path, _ = self.torn_then_resumed()
        with quiet() as out:
            self.assertEqual(replay_mod.main([path, "--rig", "none"]), 2)
        self.assertIn("1 problems (1 explicit gap(s))", out.getvalue())
        with quiet() as out:
            self.assertEqual(replay_mod.main([path, "--rig", "none", "--allow-gaps"]), 0)
        self.assertIn("0 problems (1 explicit gap(s))", out.getvalue())
        spec = f"{__name__}:FakeRig"
        with quiet() as out:
            self.assertEqual(replay_mod.main([path, "--rig", spec, "--window", "0"]), 2)
        self.assertIn("1 explicit gap(s) in the history", out.getvalue())
        with quiet():
            self.assertEqual(
                replay_mod.main([path, "--rig", spec, "--window", "0", "--allow-gaps"]), 0)
        with quiet(), mock.patch("harness.rig.factory.open_rig", side_effect=lambda *a, **kw: FakeRig()):
            self.assertEqual(main(["replay", path, "--window", "0"]), 2)
            self.assertEqual(main(["replay", path, "--window", "0", "--allow-gaps"]), 0)

    def test_the_differ_reports_a_gap(self):
        path, _ = self.torn_then_resumed()
        result = differ.compare(path, path)
        self.assertFalse(result.different)
        self.assertEqual(len(result.unestablished), 2, "one gap on each side")
        self.assertEqual(result.status, 2)
        self.assertTrue(any("explicit gap" in line for line in result.lines))


# --------------------------------------------------------------------------
# Structural validation
# --------------------------------------------------------------------------


class TestValidate(TranscriptCase):
    def test_clean_transcript_has_no_problems(self):
        path, _, _ = self.record_session()
        self.assertEqual(validate(path), [])

    def test_missing_blob_is_caught(self):
        path, _, _ = self.record_session()
        store = BlobStore(blob_root(path))
        os.remove(store.path(digest(BIG)))
        problems = validate(path)
        self.assertTrue(any("blob is missing" in p for p in problems), problems)

    def test_edited_blob_is_caught(self):
        path, _, _ = self.record_session()
        store = BlobStore(blob_root(path))
        with open(store.path(digest(BIG)), "wb") as f:
            f.write(b"\x00" * 200)
        self.assertTrue(any("hashes to" in p for p in validate(path)))

    def test_doctored_digest_is_caught(self):
        path, _, _ = self.record_session()
        lines = self.lines(path)
        for obj in lines:
            if obj["name"] == "peek" and obj.get("result", {}).get("len") == 19:
                obj["result_digest"] = "sha256:" + "00" * 32
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for obj in lines:
                f.write(json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n")
        self.assertTrue(any("does not match payload hash" in p for p in validate(path)))

    def test_cli_rig_none(self):
        path, _, _ = self.record_session()
        with quiet() as out:
            self.assertEqual(replay_mod.main([path, "--rig", "none"]), 0)
        self.assertIn("16 records, 12 commands, 0 problems", out.getvalue())

    def test_cli_reports_problems(self):
        path, _, _ = self.record_session()
        os.remove(BlobStore(blob_root(path)).path(digest(BIG)))
        with quiet():
            self.assertEqual(replay_mod.main([path, "--rig", "none"]), 2)

    def test_cli_replays_against_a_named_rig(self):
        path, _, _ = self.record_session()
        with quiet() as out:
            self.assertEqual(replay_mod.main([path, "--rig", f"{__name__}:FakeRig"]), 0)
        self.assertIn("all results matched", out.getvalue())

    def test_cli_reports_divergence(self):
        path, _, _ = self.record_session()
        spec = f"{__name__}:_perturbed_rig"
        with quiet() as out:
            self.assertEqual(replay_mod.main([path, "--rig", spec]), 1)
        self.assertIn("result digest mismatch", out.getvalue())


# --------------------------------------------------------------------------
# Differ
# --------------------------------------------------------------------------


class TestDiffer(TranscriptCase):
    def test_identical_sessions_do_not_diff(self):
        a, _, _ = self.record_session(self.path("a.jsonl"))
        b, _, _ = self.record_session(self.path("b.jsonl"))
        lines = differ.diff(a, b)
        self.assertTrue(any(line.startswith("no semantic divergence") for line in lines),
                        "\n".join(lines))

    def test_one_changed_command(self):
        from harness.verbs.transcribe import TranscribingRig

        def session(path: str, addr: int) -> str:
            t = Transcript(path)
            w = TranscribingRig(FakeRig(), t)
            w.poke(addr, b"abc")
            w.peek(0x9000_0000, 3)  # untouched region: same result either way
            w.park(0)
            t.close()
            return path

        a = session(self.path("a.jsonl"), 0x8000_0000)
        b = session(self.path("b.jsonl"), 0x8000_0004)
        lines = differ.diff(a, b)
        text = "\n".join(lines)
        self.assertIn("first divergence: a[0] vs b[0]", text)
        self.assertIn("args.addr: 2147483648 -> 2147483652", text)
        self.assertIn("- #1 cmd poke", text)
        self.assertIn("+ #1 cmd poke", text)
        self.assertIn("= 2 identical operation(s)", text)  # peek and park

    def test_extra_command_shifts_rather_than_misaligns(self):
        from harness.verbs.transcribe import TranscribingRig

        def session(path: str, extra: bool) -> str:
            t = Transcript(path)
            w = TranscribingRig(FakeRig(), t)
            w.poke(0x8000_0000, b"abc")
            if extra:
                w.poke(0x8000_0100, b"xyz")
            w.peek(0x8000_0000, 3)
            w.park(0)
            t.close()
            return path

        a = session(self.path("a.jsonl"), False)
        b = session(self.path("b.jsonl"), True)
        text = "\n".join(differ.diff(a, b))
        self.assertIn("b has 1 extra operation(s) not in a", text)
        self.assertIn("= 2 identical operation(s)", text)

    def test_wall_clock_and_numbering_are_ignored(self):
        """Two transcripts differing only in t_wall, seq base and meta match."""
        a, _, _ = self.record_session(self.path("a.jsonl"))
        b = self.path("b.jsonl")
        objs = self.lines(a)
        with open(b, "w", encoding="utf-8", newline="\n") as f:
            for i, obj in enumerate(objs):
                obj["t_wall"] = 1.0 + i
                obj["seq"] = obj["seq"] + 1000
                obj.setdefault("meta", {})["noise"] = i
                f.write(json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n")
        shutil.copytree(blob_root(a), blob_root(b))
        lines = differ.diff(a, b)
        self.assertTrue(any(line.startswith("no semantic divergence") for line in lines),
                        "\n".join(lines))

    def test_refusal_difference_is_semantic(self):
        from harness.verbs.transcribe import TranscribingRig

        a = self.path("a.jsonl")
        t = Transcript(a)
        w = TranscribingRig(FakeRig(), t)
        self.assertRaises(VerbUnsupported, w.tick, 1000)
        t.close()

        class TickingRig(FakeRig):
            capabilities = FakeRig.capabilities | {"tick"}

            def tick(self, period_us: int) -> int:
                return period_us

        b = self.path("b.jsonl")
        t = Transcript(b)
        w = TranscribingRig(TickingRig(), t)
        w.tick(1000)
        t.close()

        text = "\n".join(differ.diff(a, b))
        self.assertIn("outcome  : refused(unsupported) -> ok", text)

    def ticking(self, name: str, ticks: int, extra=()) -> str:
        rig = FakeRig()

        def steps(w):
            w.poke(0x1000, b"ab")
            for i in range(ticks):
                rig._queue(Event("tick", {"count": i, "running_mask": 0}))
            for event in extra:
                rig._queue(event)
            w.poll_events()
            w.peek(0x1000, 2)

        return self.record(name, steps, rig)

    def test_stream_cardinality_is_not_behaviour(self):
        """Two identical gate sessions never polled the same number of ticks."""
        a, b = self.ticking("a.jsonl", 1), self.ticking("b.jsonl", 3)
        result = differ.compare(a, b)
        self.assertFalse(result.different, "\n".join(result.lines))
        self.assertEqual(result.unestablished, [])
        self.assertEqual(result.status, 0)
        text = "\n".join(result.lines)
        self.assertIn("no semantic divergence (2 operations compared)", text)
        self.assertIn("tick 1 in a, 3 in b", text)

    def test_a_stream_on_one_side_only_is_not_established_as_the_same(self):
        """Silence, or a session that stopped watching: a diff cannot tell."""
        a = self.ticking("a.jsonl", 2, [Event("uart", {"text": "panic"})])
        b = self.ticking("b.jsonl", 2)
        result = differ.compare(a, b)
        self.assertFalse(result.different)
        self.assertEqual(result.status, 2, "missing evidence is not sameness")
        self.assertEqual(len(result.unestablished), 1)
        text = "\n".join(result.lines)
        self.assertIn("!!! stream 'uart': 1 event(s) in a, 0 in b", text)
        self.assertIn("does not establish", text)
        with quiet():
            self.assertEqual(differ.main([a, b]), 2)

    def test_a_discrete_event_is_still_aligned_one_for_one(self):
        a = self.ticking("a.jsonl", 2, [Event("trap", {"hart": 1, "cause": 2})])
        b = self.ticking("b.jsonl", 2)
        result = differ.compare(a, b)
        self.assertTrue(result.different)
        self.assertIn("b is missing 1 operation(s) present in a", "\n".join(result.lines))

    def test_positron_diff_exit_status(self):
        from harness.cli import main as positron

        a, b = self.ticking("a.jsonl", 1), self.ticking("b.jsonl", 3)
        c = self.record("c.jsonl", lambda w: w.poke(0x2000, b"zz"))
        with quiet() as out:
            self.assertEqual(positron(["diff", a, b]), 0)
        self.assertIn("no semantic divergence", out.getvalue())
        with quiet() as out:
            self.assertEqual(positron(["diff", a, c]), 1)
        self.assertIn("first divergence", out.getvalue())

        # Damage is not sameness: the readable records agree, the status is 2.
        # Here the torn record was a note, so no operation differs.
        noted = self.record("noted.jsonl", lambda w: (w.poke(0x1000, b"ab"),
                                                      w.transcript.note("done")))
        torn = self.path("torn.jsonl")
        with open(noted, "rb") as src, open(torn, "wb") as dst:
            dst.write(src.read()[:-10])
        with quiet() as out:
            self.assertEqual(positron(["diff", noted, torn]), 2)
        self.assertIn("does not establish", out.getvalue())
        # And when the torn record was an operation, that is a difference.
        with open(a, "rb") as src, open(torn, "wb") as dst:
            dst.write(src.read()[:-10])
        with quiet():
            self.assertEqual(positron(["diff", a, torn]), 1)
        with quiet():
            self.assertEqual(positron(["diff", a, self.path("missing.jsonl")]), 2)

    def test_differ_cli(self):
        a, _, _ = self.record_session(self.path("a.jsonl"))
        b, _, _ = self.record_session(self.path("b.jsonl"))
        with quiet() as out:
            self.assertEqual(differ.main([a, b]), 0)
        self.assertIn("no semantic divergence", out.getvalue())
        c = self.path("c.jsonl")
        with Transcript(c) as t:
            t.cmd("peek", {"addr": 0, "length": 1}, result=b"\x00")
        with quiet():
            self.assertEqual(differ.main([a, c]), 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
