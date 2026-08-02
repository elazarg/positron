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
import tempfile
import threading
import unittest
from typing import Mapping

from harness.protocol.codec import Snapshot
from harness.protocol.schema import Nak, Priv, SNAPSHOT_CSRS, TICK_DEFAULT_US, XREGS
from harness.transcript import differ, replay as replay_mod
from harness.transcript.record import BlobStore, digest
from harness.transcript.replay import replay, validate
from harness.transcript.writer import (
    SESSION_RECORD,
    Transcript,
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
    """

    name = "fake"
    capabilities = frozenset({CAP_PEEK, CAP_POKE, CAP_REGS, CAP_RUN, CAP_PARK,
                              CAP_SYSREG, CAP_RESET})

    def __init__(self, harts: int = 4, perturb_poke: int | None = None):
        self.nharts = harts
        self.perturb_poke = perturb_poke
        self.closed = False
        self.calls: list[tuple] = []
        self._reset_state()

    def _reset_state(self) -> None:
        self.mem: dict[int, int] = {}
        self.harts = [FakeHart(i) for i in range(self.nharts)]
        self.pokes = 0
        self.events: list[Event] = []

    # -- lifecycle ---------------------------------------------------------

    def hello(self) -> Hello:
        self.calls.append(("hello",))
        return Hello(proto_ver=1, gate_ver=0, nharts=self.nharts, boot_hart=0,
                     gate_start=0x8000_0000, gate_len=0x1000,
                     dtb_addr=0x1000, dtb_len=64, tick_us=TICK_DEFAULT_US,
                     backend=self.name)

    def reset(self) -> Hello:
        self.calls.append(("reset",))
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
        self.calls.append(("peek", addr, length))
        return bytes(self.mem.get(addr + i, 0) for i in range(length))

    def poke(self, addr: int, data: bytes) -> None:
        self.calls.append(("poke", addr, bytes(data)))
        self.pokes += 1
        payload = bytearray(data)
        if self.perturb_poke == self.pokes and payload:
            payload[0] ^= 0x01
        for i, b in enumerate(payload):
            self.mem[addr + i] = b

    def regs(self, hart: int) -> Snapshot:
        self.calls.append(("regs", hart))
        h = self._hart(hart)
        if h.running:
            raise VerbError(Nak.HART_RUNNING, f"hart {hart} is running")
        return h.snapshot()

    def run(self, hart: int, pc: int, regs: Mapping[str, int] | None = None,
            priv: Priv = Priv.M) -> None:
        self.calls.append(("run", hart, pc, dict(regs or {}), int(priv)))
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
        self.calls.append(("park", hart))
        h = self._hart(hart)
        h.running = False
        h.pc += 4  # it "executed" one instruction: parking is a mutation
        return h.snapshot()

    def sysreg(self, csr: int | str, rw: str = "r", value: int | None = None,
               hart: int = 0) -> int:
        self.calls.append(("sysreg", csr, rw, value, hart))
        h = self._hart(hart)
        key = str(csr)
        if rw == "w":
            h.csrs[key] = int(value or 0)
        return h.csrs.get(key, 0)

    def poll_events(self, timeout: float = 0.0) -> list[Event]:
        out, self.events = self.events, []
        return out

    def _mask(self) -> int:
        return sum(1 << h.id for h in self.harts if h.running)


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
        """A divergence we cannot illustrate must say so, not print None."""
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

        result = replay(path, DriftingPeek())
        self.assertFalse(result.ok)
        self.assertEqual(result.divergence.name, "peek")
        self.assertIn("result digest mismatch", result.detail)
        self.assertIn("not recoverable", result.detail)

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
    def truncate_mid_line(self, path: str) -> int:
        """Chop the file inside its last line, as a killed process would."""
        with open(path, "rb") as f:
            raw = f.read()
        body, last = raw.rsplit(b"\n", 2)[:-1][0], raw.rsplit(b"\n", 2)[-2]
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
        # and the new session's records parse.
        self.assertEqual(sc.corrupt, 1)
        self.assertEqual([r.seq for r in sc.records][:len(torn.records)],
                         [r.seq for r in torn.records])
        self.assertEqual(sc.records[-1].args["text"], "picking up the pieces")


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
