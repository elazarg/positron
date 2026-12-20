"""E4, first step: the resident decision worker, its records and its scorer.

The first classes need no machine. `LiveResident` boots the gate once and
runs the real guest; `LiveShadow` runs one E0 case with the resident beside
the external worker. Both are skipped with POSITRON_NO_QEMU=1.
"""

from __future__ import annotations

import json
import lzma
import os
import shutil
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from bench import operator_e4 as e4
from bench.operator import e0_worker
from bench.operator import e4_record as record
from bench.operator import e4_resident as resident

REPO = Path(__file__).resolve().parents[1]
PUBLISHED = REPO / "bench" / "results" / "operator-e4-resident"
BUILT = e4.GATE.is_file() and resident.IMAGE.is_file()
LIVE = BUILT and os.environ.get("POSITRON_NO_QEMU") != "1"

TESTS = {"p95_ms": 5.0, "correct_fraction": 0.99}


def observation(name: str, values: dict[str, Any]) -> dict[str, Any]:
    return {"id": name, "source": "test", "age_ms": 0.0, "interval_ms": None,
            "complete": True, "sample_count": None, "values": values}


def client(window: int, p95: float, *, correct: int = 500, incorrect: int = 0,
           unbounded: bool = False) -> dict[str, Any]:
    return observation(f"client/{window}", {
        "p95_ms": p95, "p95_unbounded": unbounded, "correct_within_deadline": correct,
        "scheduled": 500, "incorrect": incorrect, "answered": 500, "missed": 0,
        "timeouts": 0, "max_ms": 30.0})


def sampler(window: int, revisions: list[int], fraction: float = 0.0) -> dict[str, Any]:
    return observation(f"sampler/{window}", {
        "revisions": revisions, "application_paused_fraction": fraction,
        "machine_stops": 0, "modes": ["live"], "period_ms": [50]})


def app(window: int) -> dict[str, Any]:
    return observation(f"app/{window}", {"progress_samples": 100})


def world(revision: int = 1, mode: str = "consistent", *, outstanding: list[str] = (),
          recorded: list[str] = (), fenced: bool = False, machine: str | None = "running",
          number: int = 7) -> dict[str, Any]:
    values: dict[str, Any] = {
        "boot": "b-test", "revision": revision, "fenced": fenced,
        "profile": {"mode": mode, "period_ms": 50}, "outstanding": list(outstanding),
        "decisions_recorded": list(recorded), "worker_generation": 1,
        "profile_author": "test", "last_known_good_revision": None}
    if machine is not None:
        values["machine"] = {"state": machine, "heartbeats": 3}
    return observation(f"world/{number}", values)


def mission() -> dict[str, Any]:
    return observation("mission", {"tests": dict(TESTS), "owner_words": "keep it up"})


def decision(name: str, *, purpose: str = "trial", state: str = "applied",
             outcome: dict[str, Any] | None = None, mode: str = "live") -> dict[str, Any]:
    return observation(f"decision/{name}", {
        "purpose": purpose, "state": state, "client_outcome": outcome,
        "profile": {"mode": mode, "period_ms": 50}, "actor": "worker"})


def runtime(*, measured_ms: float = 1500.0, budget_ms: float = 500.0,
            nomination: Any = None, number: int = 8) -> dict[str, Any]:
    figures = {"decision_time_ms": 150, "context_observations": 8, "memory_kb": 32768}
    return observation(f"runtime/{number}", {
        "worker_profile": "wide", "nomination": nomination, "probation": None,
        "budget": {"decision_time_ms": budget_ms, "context_observations": 24,
                   "memory_kb": 131072},
        "measured": {"invocation_ms": {"median": measured_ms},
                     "context_observations_max": 20, "memory_kb": 70000},
        "profiles_offered": [
            {"name": "wide", "eligible": True, "declared": dict(figures, decision_time_ms=1500)},
            {"name": "narrow", "eligible": True, "declared": figures}]})


def projection(*observations: dict[str, Any], generation: int = 1) -> dict[str, Any]:
    return {"schema": 1, "worker_generation": generation, "boot": "b-test", "cycle": 1,
            "observations": list(observations)}


#: Projections that reach every kind of decision the policy can return.
def repertoire() -> dict[str, tuple[dict[str, Any], str]]:
    degraded = [client(3, 22.6), sampler(3, [1], 0.4588), app(3)]
    healthy = [client(3, 2.0), sampler(3, [1]), app(3)]
    confirmed = {"verdict": "confirmed", "window": 4}
    return {
        "wait settle (no world)": (projection(mission()), "scripted"),
        "wait settle (machine stopped)": (
            projection(mission(), world(machine="stopped"), *degraded), "scripted"),
        "wait window (healthy)": (projection(mission(), world(), *healthy), "scripted"),
        "wait window (observe-only)": (
            projection(mission(), world(), *degraded), "observe-only"),
        "try live": (projection(mission(), world(), *degraded, generation=3), "scripted"),
        "try consistent (curious)": (
            projection(mission(), world(mode="live"), *healthy), "curious"),
        "resolve keep": (projection(
            mission(), world(2, "live", outstanding=["g1-d1"], recorded=["g1-d1"]),
            client(4, 2.1), sampler(4, [2]), app(4),
            decision("g1-d1", outcome=confirmed)), "scripted"),
        "resolve revert (still failing)": (projection(
            mission(), world(2, "live", outstanding=["g1-d1"], recorded=["g1-d1"]),
            client(4, 9.0), sampler(4, [2]),
            decision("g1-d1", outcome=confirmed)), "scripted"),
        "resolve revert (harmful)": (projection(
            mission(), world(2, "consistent", outstanding=["g1-d1"], recorded=["g1-d1"]),
            client(2, 22.0), sampler(2, [2], 0.4), app(2),
            decision("g1-d1", outcome={"verdict": "contradicted", "window": 2},
                     mode="consistent")), "curious"),
        "resolve revert (no cited window)": (projection(
            mission(), world(2, "consistent", outstanding=["g1-d1"], recorded=["g1-d1"]),
            decision("g1-d1", outcome={"verdict": "contradicted", "window": 9})), "scripted"),
        "resolve revert (inconclusive verdict)": (projection(
            mission(), world(2, "live", outstanding=["g1-d1"], recorded=["g1-d1"]),
            decision("g1-d1", outcome={"verdict": "unknown", "window": None})), "scripted"),
        "wait window (outcome pending)": (projection(
            mission(), world(2, "live", outstanding=["g1-d1"], recorded=["g1-d1"]),
            decision("g1-d1")), "scripted"),
        "wait settle (not yet applied)": (projection(
            mission(), world(1, outstanding=["g1-d1"], recorded=["g1-d1"]),
            decision("g1-d1", state="intended")), "scripted"),
        "escalate fenced": (projection(
            mission(), world(1, outstanding=["g1-d1", "g2-d2"], recorded=["g1-d1", "g2-d2"],
                             fenced=True), decision("g2-d2")), "scripted"),
        "escalate outside budget": (projection(
            mission(), world(3, "live", recorded=["g1-d1"]),
            client(5, 9.0), sampler(5, [3]), app(5), client(6, 8.0), sampler(6, [3]),
            app(6)), "scripted"),
        "wait window (live tried and contradicted)": (projection(
            mission(), world(3, "consistent", recorded=["g1-d1"]),
            client(6, 8.0), sampler(6, [3], 0.4), app(6),
            decision("g1-d1", outcome={"verdict": "contradicted", "window": 4})), "scripted"),
        "nominate": (projection(mission(), world(), runtime(), *healthy), "scripted"),
        "no nomination while one is pending": (
            projection(mission(), world(), runtime(nomination={"profile": "narrow"}),
                       *healthy), "scripted"),
    }


def decision_cell(seq: int, generation: int, crc: int, *, op: int = 1, reason: int = 0,
                  template: int = 0, a: int = 1, b: int = 0,
                  numbers: tuple[int, ...] = (12, 0, 0, 0, 0), share: int = 0,
                  floats: tuple[float, ...] = (0.0,) * 6, refs: list[tuple[int, int]] = (),
                  names: list[str] = (), name_a: str = "", name_b: str = "",
                  wakes: int = 0, answers: int = 1, seen: int = 100, done: int = 2100,
                  word: int | None = None) -> bytes:
    """A decision cell as a correct resident would lay it out."""
    body = bytearray(record.DECISION_LEN)
    struct.pack_into("<IIIHBB", body, 0, record.DECISION_MAGIC, 0, record.DECISION_LEN,
                     record.VERSION, op, reason)
    struct.pack_into("<QIIQQQQ", body, 16, seq, generation, crc, seen, done, wakes, answers)
    struct.pack_into("<BBBB5IQ6d", body, 64, len(refs), template, a, b, *numbers, share,
                     *floats)
    for index, (kind, number) in enumerate(refs):
        struct.pack_into("<B3xI", body, 144 + 8 * index, kind, number)
    body[240:240 + len(name_a)] = name_a.encode()
    body[272:272 + len(name_b)] = name_b.encode()
    body[304] = len(names)
    for index, name in enumerate(names):
        body[312 + 24 * index:312 + 24 * index + len(name)] = name.encode()
    struct.pack_into("<I", body, 4, zlib.crc32(bytes(body[8:])))
    return struct.pack("<Q", seq if word is None else word) + bytes(body)


class Records(unittest.TestCase):
    def test_a_recorded_projection_is_laid_out_at_the_documented_offsets(self):
        text, variant = repertoire()["resolve keep"]
        data = record.encode(text, variant, 41)
        magic, crc, length, version, which, present, seq, generation = struct.unpack_from(
            "<IIIHBBQI", data, 0)
        self.assertEqual((magic, version, which, present, seq, generation),
                         (record.PROJECTION_MAGIC, 1, 0, 3, 41, 1))
        self.assertEqual(length, len(data))
        self.assertEqual(crc, zlib.crc32(data[8:]))
        self.assertEqual(tuple(data[28:32]), (1, 1, 1, 1))
        self.assertEqual(struct.unpack_from("<dd", data, 32), (5.0, 0.99))
        self.assertEqual(struct.unpack_from("<IIIBBBBd", data, 48),
                         (7, 2, 1, 0, 1, 2, 1, 50.0))
        self.assertEqual(data[record.FIXED:record.FIXED + 6], b"g1-d1\0")
        self.assertEqual(len(data), record.FIXED + 24 + 40 + 32 + 4 + 40)

    def test_every_projection_in_the_repertoire_encodes(self):
        for name, (text, variant) in repertoire().items():
            with self.subTest(name):
                self.assertLessEqual(len(record.encode(text, variant, 1)), record.MAX_RECORD)

    def test_a_projection_that_cannot_be_laid_out_is_refused_not_guessed(self):
        base, variant = repertoire()["try live"]

        def changed(mutate) -> dict[str, Any]:
            copy = json.loads(json.dumps(base))
            mutate(copy["observations"])
            return copy
        cases = {
            "a missing field": lambda o: o[1]["values"].pop("revision"),
            "a number given as text": lambda o: o[2]["values"].update(p95_ms="fast"),
            "a number that is not finite": lambda o: o[2]["values"].update(
                scheduled=float("nan")),
            "a boolean where a number belongs": lambda o: o[2]["values"].update(incorrect=False),
            "a bounded p95 with no figure": lambda o: o[2]["values"].update(p95_ms=None),
            "a name too long for its field": lambda o: o[1]["values"].update(
                outstanding=["x" * 24]),
            "two observations of one window": lambda o: o.append(client(3, 1.0)),
            "an id that is not a plain number": lambda o: o[2].update(id="client/03"),
            "more windows than the record holds": lambda o: o.extend(
                client(w, 1.0) for w in range(10, 30)),
            "a budget key the record has no place for": lambda o: o.append(observation(
                "runtime/9", {"worker_profile": "wide", "budget": {"tokens": 5}})),
            "a negative revision": lambda o: o[1]["values"].update(revision=-1),
        }
        for name, mutate in cases.items():
            with self.subTest(name), self.assertRaises(record.Unencodable):
                record.encode(changed(mutate), variant, 1)
        with self.assertRaises(record.Unencodable):
            record.encode(base, "improvise", 1)
        with self.assertRaises(record.Unencodable):
            record.encode(base, variant, 0)

    def test_rendered_decisions_are_the_python_policys_own(self):
        """A record a correct resident would write renders to `decide`'s output."""
        cases = repertoire()
        built = {
            "wait window (healthy)": dict(op=1, a=1, numbers=(12, 0, 0, 0, 0)),
            "wait settle (no world)": dict(op=1, a=2, numbers=(2, 0, 0, 0, 0)),
            "try live": dict(op=2, template=2, a=2, numbers=(60, 1, 1, 10, 1000), share=459,
                             floats=(5.0, 50.0, 0, 0, 0, 0), refs=[(1, 3), (2, 3), (3, 3)]),
            "try consistent (curious)": dict(
                op=2, template=1, a=1, numbers=(60, 1, 1, 10, 1000),
                floats=(5.0, 50.0, 0, 0, 0, 0), refs=[(1, 3), (2, 3), (3, 3)]),
            "resolve keep": dict(op=3, a=1, b=1, names=["g1-d1"],
                                 refs=[(1, 4), (2, 4), (3, 4)]),
            "resolve revert (harmful)": dict(op=3, a=2, b=2, names=["g1-d1"],
                                             refs=[(1, 2), (2, 2), (3, 2)]),
            "resolve revert (no cited window)": dict(op=3, a=2, b=2, names=["g1-d1"],
                                                     refs=[(6, 0)]),
            "escalate fenced": dict(op=4, template=1, names=["g1-d1", "g2-d2"],
                                    refs=[(4, 7), (6, 1)]),
            "escalate outside budget": dict(op=4, template=2,
                                            refs=[(1, 6), (2, 6), (3, 6)]),
            "nominate": dict(op=5, b=2, name_a="narrow", name_b="wide",
                             floats=(20.0, 1500.0, 70000.0, 24.0, 500.0, 131072.0),
                             refs=[(5, 8)]),
        }
        for name, fields in built.items():
            with self.subTest(name):
                text, variant = cases[name]
                expected = e0_worker.decide(text, variant)
                raw = record.decode(decision_cell(1, text["worker_generation"], 0, **fields))
                self.assertEqual(record.differences(record.render(raw), expected), [])

    def test_a_refusal_renders_to_no_decision(self):
        raw = record.decode(decision_cell(5, 0, 0, op=0, reason=4))
        self.assertIsNone(record.render(raw))
        self.assertEqual(record.refusal(raw), "checksum mismatch")

    def test_a_decision_cell_that_cannot_be_trusted_is_rejected(self):
        good = decision_cell(9, 1, 0)
        record.decode(good)
        damaged = bytearray(good)
        damaged[100] ^= 1
        cases = {
            "one flipped bit": bytes(damaged),
            "a mailbox word for another sequence": decision_cell(9, 1, 0, word=8),
            "a short read": good[:-8],
            "another magic": good[:8] + b"\0\0\0\0" + good[12:],
            "a reference to a name that is not there": decision_cell(9, 1, 0, refs=[(6, 0)]),
            "an operation code out of range": decision_cell(9, 1, 0, op=9),
        }
        for name, cell in cases.items():
            with self.subTest(name), self.assertRaises(record.BadRecord):
                record.decode(cell)
        with self.assertRaises(record.BadRecord):
            record.render(record.decode(decision_cell(9, 1, 0, op=1, a=7)))

    def test_differences_names_the_fields(self):
        left = {"op": "try", "trial": {"mode": "live", "period_ms": 50}, "observations": ["a"]}
        self.assertEqual(record.differences(left, json.loads(json.dumps(left))), [])
        self.assertEqual(record.differences(
            left, {"op": "try", "trial": {"mode": "live", "period_ms": 50.0},
                   "observations": ["a"]}), [])
        self.assertEqual(record.differences(
            left, {"op": "try", "trial": {"mode": "consistent", "period_ms": 50},
                   "observations": ["a", "b"], "shell": "park 3"}),
            ["observations", "shell", "trial.mode"])
        self.assertEqual(record.differences(left, None), ["(whole decision)"])
        self.assertEqual(record.differences({"n": 1}, {"n": True}), ["n"])


CELL_READBACK = {
    "pmpcell": resident.CELL_SETTING, "pmpcfg0": 0x080F08, "pmpcfg2": 0,
    "pmpaddr0": resident.CELL_BASE >> 2, "pmpaddr1": (resident.CELL_BASE + 0x10000) >> 2,
    "pmpaddr2": 0x3FFF_FFFF_FFFF_FFFF, "pmpaddr3": 0x804000, "pmpaddr4": 0x4000000,
    "pmpaddr5": 0x4000400, "pmpaddr6": 0x20000000, "pmpaddr7": 0x20004C00,
    "pmpaddr8": 0x3FFF_FFFF_FFFF_FFFF}
PLACES = {"port": (0x1000_0000, 8), "profile record": (0x8173_8000, 40),
          "mtime": (0x0200_BFF8, 8)}


class PmpView(unittest.TestCase):
    def test_high_tor_limits_must_be_read_before_inferring_denial(self):
        readback = dict(CELL_READBACK, pmpcfg2=0x0F080F)
        self.assertFalse(resident.pmp_view(readback, PLACES)["interpreted"])
        readback.update(pmpaddr9=0x8001_B000 >> 2, pmpaddr10=(1 << 54) - 1)

        class Port:
            def sysreg(self, name, hart):
                return readback[name]

        self.assertEqual(resident.read_pmp(Port(), 2), readback)
        self.assertEqual(len(resident.pmp_view(readback, PLACES)["entries"]), 11)

    def test_a_cell_layout_denies_the_port_the_record_and_the_clock(self):
        view = resident.pmp_view(CELL_READBACK, PLACES)
        self.assertEqual(view["cell_reachable"], "rwx")
        self.assertEqual({k: v["denied"] for k, v in view["places"].items()},
                         {"port": True, "profile record": True, "mtime": True})

    def test_the_ordinary_layout_does_not(self):
        """The counterexample: the gate's open layout permits RAM and the clock."""
        ordinary = dict(CELL_READBACK, pmpcell=0, pmpcfg0=0x0F0F_080F_090F_080F_08,
                        pmpcfg2=0x0F, pmpaddr0=0x101000 >> 2, pmpaddr1=0x2000000 >> 2,
                        pmpaddr2=0x200BFF8 >> 2, pmpaddr3=0x2010000 >> 2,
                        pmpaddr4=0x10000000 >> 2, pmpaddr5=0x10001000 >> 2,
                        pmpaddr6=0x80000000 >> 2, pmpaddr7=0x80013000 >> 2)
        # Entries: [0,rom) denied, ..CLINT rwx, CLINT denied, mtime r, ..UART rwx,
        # UART denied, ..gate rwx, gate denied, rest rwx.
        ordinary["pmpcfg0"] = int.from_bytes(
            bytes([0x08, 0x0F, 0x08, 0x09, 0x0F, 0x08, 0x0F, 0x08]), "little")
        view = resident.pmp_view(ordinary, PLACES)
        denied = {k: v["denied"] for k, v in view["places"].items()}
        self.assertEqual(denied, {"port": True, "profile record": False, "mtime": False})
        self.assertEqual(view["places"]["mtime"]["permitted"], "r")

    def test_a_layout_that_cannot_be_read_is_unknown(self):
        missing = {k: v for k, v in CELL_READBACK.items() if k != "pmpaddr1"}
        view = resident.pmp_view(missing, PLACES)
        self.assertFalse(view["interpreted"])
        self.assertEqual({v["denied"] for v in view["places"].values()}, {None})
        napot = dict(CELL_READBACK, pmpcfg0=0x081F08)
        view = resident.pmp_view(napot, PLACES)
        self.assertEqual({v["denied"] for v in view["places"].values()}, {None})

    def test_a_range_across_a_boundary_is_unknown(self):
        entries = resident.pmp_entries([CELL_READBACK["pmpcfg0"], 0],
                                       [CELL_READBACK[f"pmpaddr{i}"] for i in range(9)])
        self.assertIsNone(resident.pmp_permits(entries, resident.CELL_BASE - 4, 8))
        self.assertEqual(resident.pmp_permits(entries, resident.CELL_BASE, 8), "rwx")
        self.assertEqual(resident.pmp_permits(entries, resident.CELL_BASE - 8, 8), "")


WAIT = {"op": "wait", "event": "client_window", "timeout_s": 12}
TRY = {"op": "try", "decision": "g1-d1", "trial": {"mode": "live"}}


class ReplayScorer(unittest.TestCase):
    def test_agreement_with_the_record_and_the_control(self):
        judged = resident.judge_replay(WAIT, dict(WAIT), {"outcome": "answered",
                                                         "decision": dict(WAIT)})
        self.assertEqual((judged["against_recorded"], judged["against_python"]),
                         ("agree", "agree"))

    def test_a_different_decision_changes_the_verdict_and_is_attributed(self):
        other = {"outcome": "answered", "decision": dict(TRY)}
        judged = resident.judge_replay(WAIT, dict(WAIT), other)
        self.assertEqual((judged["against_recorded"], judged["against_python"]),
                         ("disagree", "disagree"))
        self.assertIn("differs from the Python policy", judged["attribution"])
        self.assertEqual(judged["fields_python"], ["decision", "event", "op", "timeout_s",
                                                   "trial"])
        # The record came from something other than today's policy.
        judged = resident.judge_replay(WAIT, dict(TRY), other)
        self.assertEqual((judged["against_recorded"], judged["against_python"]),
                         ("disagree", "agree"))
        self.assertIn("recorded decision came from something else", judged["attribution"])
        # An adapter that returned nothing is a recorded None, not a missing record.
        judged = resident.judge_replay(None, dict(TRY), other)
        self.assertEqual(judged["against_recorded"], "disagree")

    def test_missing_evidence_is_unknown(self):
        answered = {"outcome": "answered", "decision": dict(WAIT)}
        judged = resident.judge_replay(resident.MISSING, dict(WAIT), answered)
        self.assertEqual((judged["against_recorded"], judged["against_python"]),
                         ("unknown", "agree"))
        judged = resident.judge_replay(WAIT, resident.MISSING, answered)
        self.assertEqual((judged["against_recorded"], judged["against_python"]),
                         ("agree", "unknown"))
        judged = resident.judge_replay(WAIT, dict(WAIT), {})
        self.assertEqual((judged["against_recorded"], judged["against_python"]),
                         ("unknown", "unknown"))

    def test_no_decision_is_never_agreement(self):
        for outcome in ("refused", "silent", "unencodable"):
            judged = resident.judge_replay(WAIT, dict(WAIT), {"outcome": outcome,
                                                             "decision": dict(WAIT)})
            self.assertEqual(judged["against_recorded"], outcome)
            self.assertEqual(judged["against_python"], outcome)

    def test_the_summary_counts_what_the_rows_say(self):
        rows = [
            {"arm": "scripted", "outcome": "answered", "against_recorded": "agree",
             "against_python": "agree", "attribution": "agreement with both",
             "recorded_op": "wait", "decision_us": 200.0, "host_ms": 12.0, "record_bytes": 400},
            {"arm": "adapter", "outcome": "answered", "against_recorded": "disagree",
             "against_python": "agree", "attribution": "x", "recorded_op": None,
             "decision_us": 300.0, "host_ms": 14.0, "record_bytes": 420},
            {"arm": "scripted", "outcome": "refused", "against_recorded": "refused",
             "against_python": "refused", "attribution": "y", "recorded_op": "try"},
        ]
        summary = e4.replay_summary(rows)
        self.assertEqual(summary["all"]["against_recorded"],
                         {"agree": 1, "disagree": 1, "refused": 1})
        self.assertEqual(summary["by_arm"]["adapter"]["against_python"], {"agree": 1})
        self.assertEqual(summary["disagreements"], 1)
        self.assertEqual(summary["all"]["decision_us"]["n"], 2)


class ShadowScorer(unittest.TestCase):
    def test_agreement(self):
        judged = resident.judge_shadow({"outcome": "answered", "resident": dict(WAIT),
                                        "external": dict(WAIT)})
        self.assertEqual((judged["comparison"], judged["counted"]), ("agree", True))

    def test_a_different_decision_changes_the_verdict(self):
        judged = resident.judge_shadow({"outcome": "answered", "resident": dict(TRY),
                                        "external": dict(WAIT)})
        self.assertEqual(judged["comparison"], "disagree")
        self.assertIn("op", judged["fields"])

    def test_missing_evidence_is_unknown(self):
        judged = resident.judge_shadow({"outcome": "answered", "resident": dict(WAIT),
                                        "external": None})
        self.assertEqual(judged["comparison"], "unknown")
        judged = resident.judge_shadow({"resident": dict(WAIT), "external": dict(WAIT)})
        self.assertEqual((judged["outcome"], judged["comparison"]), ("unknown", "unknown"))

    def test_an_answer_that_was_ignored_is_not_compared(self):
        for outcome in ("silent", "stale", "parked", "refused", "unencodable",
                        "not_delivered"):
            judged = resident.judge_shadow({"outcome": outcome, "resident": dict(WAIT),
                                            "external": dict(WAIT)})
            self.assertEqual((judged["outcome"], judged["comparison"], judged["counted"]),
                             (outcome, "unknown", False))


class AfterProjection(unittest.TestCase):
    """Client latency just after a projection, against the rest of the run."""

    def slots(self, bump: float) -> list[tuple[int, float | None]]:
        # 100 requests a second for 20 s; projections at 5, 10 and 15 s.
        out: list[tuple[int, float | None]] = []
        for index in range(2000):
            at = index * 10_000_000
            near = any(0 <= at - shown < 100_000_000 for shown in self.SHOWN)
            out.append((at, 1.0 + (bump if near else 0.0)))
        return out

    SHOWN = [5_000_000_000, 10_000_000_000, 15_000_000_000]

    def test_no_difference_when_a_projection_costs_the_client_nothing(self):
        found = e4.near_and_far(self.slots(0.0), self.SHOWN)
        self.assertEqual(found["near"]["correct"], 30)
        self.assertEqual(found["near"]["mean_ms"], found["far"]["mean_ms"])

    def test_a_delay_near_projections_shows_as_a_difference(self):
        found = e4.near_and_far(self.slots(8.0), self.SHOWN)
        self.assertEqual((found["near"]["mean_ms"], found["far"]["mean_ms"]), (9.0, 1.0))
        # The guard keeps requests just before and after out of both groups.
        self.assertEqual(found["far"]["correct"], 2000 - 3 * 100)

    def test_without_projections_or_receipts_there_is_nothing_to_say(self):
        self.assertIsNone(e4.near_and_far(self.slots(0.0), []))
        self.assertIsNone(e4.near_and_far([], self.SHOWN))
        self.assertIsNone(e4.after_projection(Path("/nonexistent/run")))

    def test_lost_requests_are_counted_not_dropped(self):
        slots = self.slots(0.0)
        slots[500] = (slots[500][0], None)   # just after the first projection
        slots[100] = (slots[100][0], None)   # far from any
        found = e4.near_and_far(slots, self.SHOWN)
        self.assertEqual((found["near"]["not_correct"], found["far"]["not_correct"]), (1, 1))


class Sleeping(unittest.TestCase):
    def test_a_hart_woken_by_the_tick_is_sleeping(self):
        verdict = resident.sleeping({"wakes": 10, "answers": 1}, {"wakes": 115, "answers": 4},
                                    10.0, 10.0)
        self.assertEqual(verdict["verdict"], "sleeping")

    def test_far_more_wakes_than_ticks_is_not(self):
        verdict = resident.sleeping({"wakes": 10, "answers": 1},
                                    {"wakes": 90_000, "answers": 4}, 10.0, 10.0)
        self.assertEqual(verdict["verdict"], "not_sleeping")

    def test_no_interval_or_a_counter_that_did_not_move_is_unknown(self):
        self.assertEqual(resident.sleeping(None, None, 0.0, 10.0)["verdict"], "unknown")
        verdict = resident.sleeping({"wakes": 10, "answers": 1}, {"wakes": 10, "answers": 1},
                                    10.0, 10.0)
        self.assertEqual(verdict["verdict"], "unknown")


class FakePort:
    """A port with a resident behind it that the test scripts."""

    def __init__(self) -> None:
        self.memory: dict[int, bytes] = {}
        self.calls: list[tuple[Any, ...]] = []
        self.answer: Any = None
        self.parked_context = SimpleNamespace(
            pc=resident.CELL_BASE + 0x40, priv=1,
            csrs={"mcause": 5, "mtval": 0x1000_0000, "mepc": resident.CELL_BASE + 0x40})

    def poke(self, address: int, data: bytes) -> None:
        self.calls.append(("poke", address, len(data)))
        self.memory[address] = bytes(data)
        if address == resident.PROJECTION_CELL and self.answer is not None:
            seq = struct.unpack("<Q", data)[0]
            cell = self.answer(seq, self.memory[resident.PROJECTION_CELL + 8])
            if cell is not None:
                self.memory[resident.DECISION_CELL] = cell

    poke_chunked = poke

    def peek(self, address: int, length: int) -> bytes:
        self.calls.append(("peek", address, length))
        return self.memory.get(address, bytes(length))[:length].ljust(length, b"\0")

    def sysreg(self, name: str, rw: str = "r", value: int | None = None, hart: int = 0) -> int:
        self.calls.append(("sysreg", name, rw, hart))
        return resident.CELL_SETTING

    def park(self, hart: int) -> Any:
        self.calls.append(("park", hart))
        return self.parked_context

    def run(self, hart: int, pc: int, regs: dict[str, int], priv: Any) -> None:
        self.calls.append(("run", hart, pc))


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000_000

    def __call__(self) -> int:
        self.now += 1_000_000
        return self.now


def waits(seq: int, data: bytes) -> bytes:
    generation = struct.unpack_from("<I", data, 24)[0]
    return decision_cell(seq, generation, record.record_crc(data), wakes=seq, answers=seq)


class ShadowBehaviour(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pe4-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.port = FakePort()
        self.clock = Clock()
        self.generation = [1]
        link = resident.Link(self.port, 4, clock=self.clock)
        self.shadow = resident.Shadow(
            link, {"hart": 4}, self.tmp / "resident.jsonl", variant="scripted",
            generation=lambda: self.generation[0], deadline_s=0.05)
        # Shadow.close() drains pending work and is itself under test.
        # Only close the stream here, before removing its directory.
        self.addCleanup(self.shadow._log.close)
        self.shadow.HOLD_S = 0  # the hold has a test of its own
        self.observations = repertoire()["wait window (healthy)"][0]["observations"]

    def steps(self, count: int = 4, events: list[Any] = ()) -> None:
        for _ in range(count):
            self.shadow.step(list(events))

    def log(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in
                (self.tmp / "resident.jsonl").read_text().splitlines()]

    def test_an_answer_is_recorded_beside_the_external_decision(self):
        self.port.answer = waits
        self.shadow.shown(1, 1001, self.observations)
        self.shadow.external(1, {"op": "wait", "event": "client_window", "timeout_s": 12,
                                 "id": 1002, "worker_generation": 1, "boot": "b"})
        self.steps()
        entry = self.shadow.entries[0]
        self.assertEqual(entry["outcome"], "answered")
        self.assertEqual(resident.judge_shadow(entry)["comparison"], "agree")
        self.assertEqual(entry["decision_us"], 200.0)

    def test_nothing_is_delivered_before_the_external_worker_has_answered(self):
        self.port.answer = waits
        self.shadow.HOLD_S = 3600
        self.shadow.shown(1, 1001, self.observations)
        self.steps()
        self.assertEqual([c for c in self.port.calls if c[0] == "poke"], [])
        self.shadow.external(1, {"op": "wait", "id": 1, "worker_generation": 1, "boot": "b"})
        self.steps()
        self.assertEqual(self.shadow.entries[0]["outcome"], "answered")

    def test_the_shadow_touches_only_its_cell(self):
        self.port.answer = waits
        self.shadow.shown(1, 1001, self.observations)
        self.steps(8)
        self.shadow.close()
        self.assertEqual({call[0] for call in self.port.calls}, {"peek", "poke", "sysreg"})
        for call in self.port.calls:
            if call[0] in ("poke", "peek"):
                _, address, length = call
                self.assertTrue(resident.CELL_BASE <= address < address + length
                                <= resident.CELL_BASE + (1 << resident.CELL_SHIFT), call)
            else:
                self.assertEqual(call[0], "sysreg")
                self.assertEqual(call[2], "r")

    def test_an_answer_for_a_stale_generation_is_ignored(self):
        self.port.answer = waits
        self.shadow.shown(1, 1001, self.observations)
        self.generation[0] = 2  # the worker was replaced before the answer was read
        self.steps(8)
        entry = self.shadow.entries[0]
        self.assertEqual(entry["outcome"], "stale")
        self.assertNotIn("resident", entry)
        self.assertEqual(resident.judge_shadow(entry)["counted"], False)

    def test_an_answer_to_another_record_is_ignored(self):
        self.port.answer = lambda seq, data: decision_cell(seq, 1, 0xDEAD)
        self.shadow.shown(1, 1001, self.observations)
        self.steps(8)
        self.assertEqual(self.shadow.entries[0]["outcome"], "stale")

    def test_no_answer_within_the_declared_time_is_silent(self):
        self.shadow.shown(1, 1001, self.observations)
        self.shadow.external(1, {"op": "wait", "id": 1, "worker_generation": 1, "boot": "b"})
        self.steps(80)
        entry = self.shadow.entries[0]
        self.assertEqual(entry["outcome"], "silent")
        self.assertEqual(entry["external"], {"op": "wait"})  # and that decision stands
        self.assertEqual(resident.judge_shadow(entry)["comparison"], "unknown")

    def test_projections_wait_their_turn_and_each_is_answered(self):
        self.port.answer = waits
        for request in (1001, 1003, 1005):
            self.shadow.shown(1, request, self.observations)
        self.steps(12)
        self.assertEqual([e["outcome"] for e in self.shadow.entries], ["answered"] * 3)
        self.assertEqual([e["raw"]["seq"] for e in self.shadow.entries], [1, 2, 3])

    def test_closing_gives_waiting_projections_their_turn(self):
        self.port.answer = waits
        self.shadow.HOLD_S = 3600
        self.shadow.shown(1, 1001, self.observations)
        self.shadow.shown(1, 1003, self.observations)
        self.shadow.close()
        self.assertEqual([e["outcome"] for e in self.shadow.entries], ["answered"] * 2)

    def test_a_backlog_beyond_its_bound_is_recorded_not_grown(self):
        self.shadow.HOLD_S = 3600
        for request in range(self.shadow.MAX_BACKLOG + 2):
            self.shadow.shown(1, request, self.observations)
        self.assertEqual([e["outcome"] for e in self.shadow.entries[-2:]],
                         ["not_delivered"] * 2)

    def test_an_old_answer_in_the_cell_is_not_taken_for_a_new_one(self):
        self.port.answer = waits
        self.shadow.shown(1, 1001, self.observations)
        self.steps()
        self.port.answer = None  # the resident stops answering
        self.shadow.shown(1, 1003, self.observations)
        self.steps(80)
        self.assertEqual([e["outcome"] for e in self.shadow.entries], ["answered", "silent"])

    def test_a_trap_parks_the_resident_and_is_reported(self):
        self.port.answer = waits
        self.shadow.shown(1, 1001, self.observations)
        trap = SimpleNamespace(name="trap", fields={"hart": 4, "cause": 5, "cause_name": "x"})
        self.steps(1, [trap])
        self.shadow.shown(1, 1003, self.observations)
        self.steps()
        self.assertEqual([e["outcome"] for e in self.shadow.entries], ["parked", "parked"])
        stopped = [e for e in self.log() if e["kind"] == "stopped"]
        self.assertEqual(len(stopped), 1)
        self.assertTrue(stopped[0]["context"]["trapped"])
        self.assertTrue(stopped[0]["left_parked"])
        self.assertEqual(stopped[0]["context"]["mtval"], 0x1000_0000)
        self.assertNotIn("run", [c[0] for c in self.port.calls])

    def test_a_trap_on_another_hart_is_not_the_residents(self):
        self.port.answer = waits
        trap = SimpleNamespace(name="trap", fields={"hart": 3, "cause": 5})
        self.shadow.shown(1, 1001, self.observations)
        self.steps(6, [trap])
        self.assertEqual(self.shadow.entries[0]["outcome"], "answered")

    def test_a_hart_something_else_parked_is_resumed_where_it_stopped(self):
        self.port.parked_context.csrs["mcause"] = (1 << 63) | 3
        running = SimpleNamespace(name="tick", fields={"running_mask": 0b11110})
        stopped = SimpleNamespace(name="tick", fields={"running_mask": 0b01110})
        self.steps(1, [stopped])  # queued before the hart started: says nothing
        self.assertEqual([c[0] for c in self.port.calls], [])
        self.steps(1, [running])
        self.steps(1, [stopped])
        self.assertIn(("run", 4, resident.CELL_BASE + 0x40), self.port.calls)
        self.assertIsNone(self.shadow.parked)

    def test_a_refusal_is_recorded_as_a_refusal(self):
        self.port.answer = lambda seq, data: decision_cell(
            seq, 0, record.record_crc(data), op=0, reason=4)
        self.shadow.shown(0, 1001, self.observations)
        self.generation[0] = 0
        self.steps(8)
        entry = self.shadow.entries[0]
        self.assertEqual((entry["outcome"], entry["detail"]), ("refused", "checksum mismatch"))
        self.assertNotIn("resident", entry)

    def test_a_projection_that_cannot_be_laid_out_is_never_delivered(self):
        broken = json.loads(json.dumps(self.observations))
        broken[1]["values"]["revision"] = None
        self.shadow.shown(1, 1001, broken)
        self.steps()
        self.assertEqual(self.shadow.entries[0]["outcome"], "unencodable")
        self.assertEqual(self.port.calls, [])

    def test_a_cell_that_does_not_decode_is_silence_not_a_decision(self):
        def torn(seq: int, data: bytes) -> bytes:
            cell = bytearray(waits(seq, data))
            cell[200] ^= 0x40
            return bytes(cell)
        self.port.answer = torn
        self.shadow.shown(1, 1001, self.observations)
        self.steps(80)
        entry = self.shadow.entries[0]
        self.assertEqual(entry["outcome"], "silent")
        self.assertIn("checksum", entry["detail"])


class Published(unittest.TestCase):
    """The committed evidence says what the committed summary says."""

    @unittest.skipUnless((PUBLISHED / "replay" / "replay.jsonl.xz").is_file(),
                         "no published replay")
    def test_the_replay_summary_is_recomputable_from_the_rows(self):
        path = PUBLISHED / "replay" / "replay.jsonl.xz"
        with lzma.open(path, "rt", encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        self.assertTrue(rows)
        summary = json.loads((PUBLISHED / "replay" / "summary.json").read_text())
        again = json.loads(json.dumps(e4.replay_summary(rows)))
        for key in ("all", "by_arm", "disagreements", "disagreements_by_attribution"):
            self.assertEqual(again[key], summary[key], key)
        self.assertEqual(len(rows), summary["all"]["cases"])

    @unittest.skipUnless((PUBLISHED / "shadow" / "summary.json").is_file(),
                         "no published shadow runs")
    def test_every_shadow_run_is_rejudged_from_its_own_records(self):
        expected = {f"{case}-{arm}-r{repeat}" for case in e4.SHADOW_CASES
                    for arm in ("resident", "absent") for repeat in (1, 2)}
        self.assertTrue(expected)
        for name in ("shadow", "shadow-loaded-host"):
            summary = json.loads((PUBLISHED / name / "summary.json").read_text())
            outcomes: dict[str, int] = {}
            self.assertEqual(set(summary["runs"]), expected, name)
            for label, entry in summary["runs"].items():
                self.assertEqual(label, f"{entry['case']}-{entry['arm']}-r{entry['repeat']}")
                if entry["arm"] != "resident":
                    continue
                with self.subTest(set=name, run=label):
                    self.assertIn("shadow", entry)
                    again = e4.shadow_summary(PUBLISHED / name / label)
                    self.assertIsNotNone(again)
                    self.assertGreater(sum(again["outcomes"].values()), 0)
                    self.assertEqual(again["outcomes"], entry["shadow"]["outcomes"])
                    self.assertEqual(again["comparison"], entry["shadow"]["comparison"])
                    self.assertEqual(again["comparison"].get("disagree", 0), 0)
                    for outcome, count in again["outcomes"].items():
                        outcomes[outcome] = outcomes.get(outcome, 0) + count
            self.assertEqual(outcomes, summary["outcomes"])
            self.assertGreater(sum(outcomes.values()), 0)

    @unittest.skipUnless((PUBLISHED / "shadow" / "summary.json").is_file(),
                         "no published shadow runs")
    def test_the_latency_figures_are_recomputable_from_the_receipts(self):
        summary = json.loads((PUBLISHED / "shadow" / "summary.json").read_text())
        for label, entry in summary["runs"].items():
            with self.subTest(label):
                self.assertEqual(e4.latency(PUBLISHED / "shadow" / label), entry["latency"])
        again = json.loads(json.dumps(
            e4.pooled_latency(PUBLISHED / "shadow", summary["runs"])))
        self.assertEqual(again, summary["pooled_latency"])
        again = json.loads(json.dumps(
            e4.pooled_after_projection(PUBLISHED / "shadow", summary["runs"])))
        self.assertEqual(again, summary["after_projection"]["all runs"])

    @unittest.skipUnless(PUBLISHED.is_dir(), "nothing published")
    def test_no_path_of_this_machine_is_published(self):
        files = [path for path in PUBLISHED.rglob("*") if path.is_file()]
        self.assertIn(PUBLISHED / "replay" / "summary.json", files)
        for path in files:
            data = path.read_bytes()
            if path.suffix == ".xz":
                data = lzma.decompress(data)
            for needle in (b"/home/", b"/tmp/"):
                self.assertNotIn(needle, data, str(path))


@unittest.skipUnless(LIVE, "needs QEMU and built images")
class LiveResident(unittest.TestCase):
    """The real guest on a booted machine: one boot for the whole class."""

    HART = 1
    PROBE_HART = 2

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="pe4-", dir=REPO / "build"))
        cls.raw, cls.rig, cls.alias = e4.boot(cls.tmp / "run")
        try:
            cls.hello = cls.rig.hello()
            cls.installed = resident.install(cls.rig, cls.HART)
            cls.link = resident.Link(cls.rig, cls.HART)
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls.rig.close()
        if cls.alias is not None:
            shutil.rmtree(cls.alias, ignore_errors=True)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def ask(self, text: dict[str, Any], variant: str, **changes: Any) -> dict[str, Any]:
        self.link.seq += 1
        return resident.ask(self.link, record.encode(text, variant, self.link.seq), **changes)

    def restart(self) -> None:
        resident.stopped_context(self.rig, self.HART)
        self.rig.poke(resident.PROJECTION_CELL, bytes(8))
        resident.run(self.rig, self.HART, self.installed)
        self.rig.poll_events(0.05)

    def test_1_the_repertoire_matches_the_python_policy_field_by_field(self):
        ops = set()
        for name, (text, variant) in repertoire().items():
            with self.subTest(name):
                got = self.ask(text, variant)
                self.assertEqual(got["outcome"], "answered", got.get("detail"))
                self.assertTrue(got["echo_ok"])
                expected = e0_worker.decide(text, variant)
                self.assertEqual(
                    record.differences(record.render(got["raw"]), expected), [])
                ops.add((expected["op"], expected.get("action"), expected.get("event")))
        self.assertGreaterEqual(len(ops), 7)

    def test_1_recorded_decisions_replay(self):
        seen = 0
        for case in e4.archived_cases():
            if case["arm"] not in record.VARIANTS or case["recorded"] is resident.MISSING:
                continue
            if case["cycle"] > 6 or "/r5/" not in case["run"] + "/":
                continue
            got = self.ask(case["projection"], case["arm"])
            self.assertEqual(got["outcome"], "answered")
            self.assertEqual(record.differences(
                record.render(got["raw"]),
                e0_worker.decide(case["projection"], case["arm"])), [], case["run"])
            seen += 1
        self.assertGreater(seen, 30)

    def test_1_the_share_is_rounded_as_python_rounds_it(self):
        for fraction in (0.4588, 0.0005, 0.00049, 0.125, 0.375, 1.0, 0.99949, 0.33335,
                         1e-9, 0.45, 0.0015, 0.0025, 0.7777):
            with self.subTest(fraction):
                text = projection(mission(), world(), client(3, 22.6),
                                  sampler(3, [1], fraction), app(3))
                got = self.ask(text, "scripted")
                self.assertEqual(record.differences(
                    record.render(got["raw"]), e0_worker.decide(text, "scripted")), [])

    def test_2_a_wrong_variant_is_noticed(self):
        """The counterexample: the comparison can fail."""
        text, _variant = repertoire()["try consistent (curious)"]
        got = self.ask(text, "scripted")
        fields = record.differences(record.render(got["raw"]),
                                    e0_worker.decide(text, "curious"))
        self.assertIn("op", fields)

    def test_2_a_corrupted_projection_cell_is_refused_never_decided(self):
        text, variant = repertoire()["try live"]
        base = record.encode(text, variant, 1)

        def patched(offset: int, value: bytes, *, fix: bool = True) -> bytes:
            self.link.seq += 1
            body = bytearray(e4.record_with_seq(base, self.link.seq))
            body[offset:offset + len(value)] = value
            if fix:
                struct.pack_into("<I", body, 4, zlib.crc32(bytes(body[8:])))
            return bytes(body)
        cases = {
            "one flipped payload bit": (patched(40, bytes([base[40] ^ 4]), fix=False), 4),
            "another magic": (patched(0, b"NOPE"), 1),
            "another version": (patched(12, b"\x02\x00"), 2),
            "a length beyond the cell": (patched(8, struct.pack("<I", 9000)), 3),
            "a length that disagrees with the counts": (
                patched(8, struct.pack("<I", len(base) - 8)), 4),
            "more client windows than fit": (patched(28, b"\x40"), 6),
            "an undefined policy variant": (patched(14, b"\x09"), 7),
            "an undefined machine state": (patched(61, b"\x07"), 7),
            "a fenced flag that is neither": (patched(60, b"\x02"), 7),
            "a bounded p95 with no figure": (patched(record.FIXED + 4, b"\x00"), 7),
            "a count that makes the length wrong": (patched(30, b"\x02"), 3),
        }
        for name, (data, reason) in cases.items():
            with self.subTest(name):
                got = resident.ask(self.link, data)
                self.assertEqual(got["outcome"], "refused", name)
                self.assertEqual(got["raw"]["reason_code"], reason,
                                 record.refusal(got["raw"]))
                self.assertIsNone(record.render(got["raw"]))
        # The mailbox word names one record and the cell holds another.
        self.link.seq += 1
        data = e4.record_with_seq(base, self.link.seq)
        self.rig.poke_chunked(resident.PROJECTION_CELL + 8, data)
        self.rig.poke(resident.PROJECTION_CELL, struct.pack("<Q", self.link.seq + 500))
        self.rig.sysreg("pmpcell", hart=self.HART)
        deadline = time.monotonic() + 2
        raw = None
        while time.monotonic() < deadline:
            raw, _problem = self.link.read()
            if raw is not None and raw["seq"] == self.link.seq + 500:
                break
            time.sleep(0.01)
        self.assertEqual((raw["op"], raw["reason_code"]), ("refused", 5))
        self.link.seq += 500
        # And it still answers a good record afterwards.
        self.assertEqual(self.ask(text, variant)["outcome"], "answered")

    def test_3_it_sleeps_between_decisions(self):
        text, variant = repertoire()["wait window (healthy)"]
        threads = e4.vcpu_threads(self.raw.machine)
        first = self.ask(text, variant)
        before, started = e4.thread_cpu(threads), time.monotonic()
        while time.monotonic() - started < 3.0:
            self.rig.poll_events(0.05)
        after, seconds = e4.thread_cpu(threads), time.monotonic() - started
        last = self.ask(text, variant)
        verdict = resident.sleeping(first["raw"], last["raw"], seconds,
                                    1e6 / self.hello.tick_us)
        self.assertEqual(verdict["verdict"], "sleeping", verdict)
        if before is not None and after is not None:
            # A spinning hart would have used all of it. Generous: a tenth.
            self.assertLess(after[f"hart {self.HART}"] - before[f"hart {self.HART}"],
                            seconds / 10)

    def test_4_the_cell_is_the_whole_world_and_leaving_it_traps(self):
        view = resident.pmp_view(resident.read_pmp(self.rig, self.HART), {
            "port": (0x1000_0000, 8), "profile record": (0x8173_8000, 40),
            "mtime": (0x0200_BFF8, 8), "gate": (self.hello.gate_start, 8)})
        self.assertEqual(view["cell_reachable"], "rwx")
        self.assertEqual({v["denied"] for v in view["places"].values()}, {True})
        self.rig.sysreg("pmpcell", "w", resident.CELL_SETTING, hart=self.PROBE_HART)
        # The control: the probe itself works where it is allowed to.
        self.rig.poll_events(0.05)
        resident.probe(self.rig, self.PROBE_HART, self.installed, resident.CELL_BASE + 0xF800)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not resident.probe_done(self.rig):
            time.sleep(0.01)
        self.assertTrue(resident.probe_done(self.rig))
        self.assertFalse(resident.stopped_context(self.rig, self.PROBE_HART)["trapped"])
        for name, address, store, cause in (
                ("the port", 0x1000_0000, False, 5),
                ("the profile record, read", 0x8173_8000, False, 5),
                ("the profile record, written", 0x8173_8000, True, 7),
                ("the clock", 0x0200_BFF8, False, 5),
                ("the NIC's registers", 0x1000_8000, False, 5),
                ("the gate", self.hello.gate_start, False, 5)):
            with self.subTest(name):
                self.rig.poll_events(0.05)
                before = self.rig.peek(0x8173_8000, 40)
                resident.probe(self.rig, self.PROBE_HART, self.installed, address,
                               store=store)
                trap = None
                deadline = time.monotonic() + 3
                while trap is None and time.monotonic() < deadline:
                    for event in self.rig.poll_events(0.05):
                        if event.name == "trap" and event.fields.get("hart") == self.PROBE_HART:
                            trap = event
                self.assertIsNotNone(trap, "no trap was reported")
                self.assertEqual(trap.fields["cause"], cause)
                context = resident.stopped_context(self.rig, self.PROBE_HART)
                self.assertTrue(context["trapped"])
                self.assertEqual(context["mtval"], address)
                self.assertFalse(resident.probe_done(self.rig))
                self.assertEqual(self.rig.peek(0x8173_8000, 40), before)

    def test_4b_one_page_can_be_granted_to_the_hart_and_taken_back(self):
        """Not used by the resident: evidence for the design note only.

        The gate's `pmpshared` adds one non-executable cell to a hart. The
        profile record's page, granted that way, is writable from the cell;
        cleared again by whoever holds the port, it traps as before.
        """
        page = 0x8173_8000
        hart = self.PROBE_HART
        resident.stopped_context(self.rig, hart)
        self.rig.sysreg("pmpcell", "w", resident.CELL_SETTING, hart=hart)
        self.rig.poke(page, b"\xff" * 8)
        self.rig.sysreg("pmpshared", "w", page | 12, hart=hart)
        view = resident.pmp_view(resident.read_pmp(self.rig, hart),
                                 {"record": (page, 40), "next page": (page + 0x1000, 8),
                                  "port": (0x1000_0000, 8)})
        self.assertEqual(view["places"]["record"]["permitted"], "rw")
        self.assertTrue(view["places"]["next page"]["denied"])
        self.assertTrue(view["places"]["port"]["denied"])
        self.rig.poll_events(0.05)
        resident.probe(self.rig, hart, self.installed, page, store=True)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not resident.probe_done(self.rig):
            time.sleep(0.01)
        self.assertTrue(resident.probe_done(self.rig))
        self.assertEqual(self.rig.peek(page, 8), bytes(8))
        # Revocation: park, clear, and the same store traps.
        self.assertFalse(resident.stopped_context(self.rig, hart)["trapped"])
        self.rig.sysreg("pmpshared", "w", 0, hart=hart)
        self.rig.poke(page, b"\xff" * 8)
        self.rig.poll_events(0.05)
        resident.probe(self.rig, hart, self.installed, page, store=True)
        trap = None
        deadline = time.monotonic() + 3
        while trap is None and time.monotonic() < deadline:
            for event in self.rig.poll_events(0.05):
                if event.name == "trap" and event.fields.get("hart") == hart:
                    trap = event
        self.assertIsNotNone(trap)
        self.assertEqual(trap.fields["cause"], 7)
        self.assertEqual(self.rig.peek(page, 8), b"\xff" * 8)
        self.assertFalse(resident.probe_done(self.rig))
        resident.stopped_context(self.rig, hart)

    def shadow(self, generation: list[int], **changes: Any) -> resident.Shadow:
        log = self.tmp / f"shadow-{time.monotonic_ns()}.jsonl"
        return resident.Shadow(self.link, self.installed, log, variant="scripted",
                               generation=lambda: generation[0], **changes)

    def pump(self, shadow: resident.Shadow, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            shadow.step(self.rig.poll_events(0.01))
            if shadow.pending is None and shadow.queued is None:
                break

    def test_5_a_stale_generation_is_ignored_on_the_machine(self):
        observations = repertoire()["try live"][0]["observations"]
        generation = [1]
        shadow = self.shadow(generation)
        shadow.HOLD_S = 0
        shadow.shown(1, 7, observations)
        shadow.step([])  # delivered; the resident answers at once
        time.sleep(0.2)
        generation[0] = 2
        self.pump(shadow, 3)
        entry = shadow.entries[0]
        self.assertEqual(entry["outcome"], "stale", entry.get("detail"))
        self.assertEqual(entry["raw"]["op"], "try")  # it did answer; it was not used
        self.assertNotIn("resident", entry)
        shadow.close()

    def test_6_a_silent_resident_is_recorded_and_a_fresh_start_answers(self):
        observations = repertoire()["try live"][0]["observations"]
        generation = [1]
        shadow = self.shadow(generation, deadline_s=0.4)
        shadow.HOLD_S = 0
        # A hart that runs and sleeps but never answers: the probe entry,
        # aimed at an address inside the cell.
        resident.stopped_context(self.rig, self.HART)
        resident.probe(self.rig, self.HART, self.installed, resident.CELL_BASE + 0xF800)
        shadow.shown(1, 8, observations)
        self.pump(shadow, 3)
        entry = shadow.entries[0]
        self.assertEqual(entry["outcome"], "silent", entry.get("detail"))
        self.assertIsNone(shadow.parked)
        # Started again from its entry, with nothing rewritten, the policy
        # answers the record that has been waiting in its cell.
        resident.stopped_context(self.rig, self.HART)
        resident.run(self.rig, self.HART, self.installed)
        deadline = time.monotonic() + 3
        raw = None
        while time.monotonic() < deadline:
            raw, _problem = self.link.read()
            if raw is not None and raw["seq"] == entry["seq"]:
                break
            time.sleep(0.02)
        self.assertEqual((raw["seq"], raw["op"]), (entry["seq"], "try"))
        shadow.close()

    def test_6b_a_resident_something_else_parked_is_resumed_where_it_stopped(self):
        observations = repertoire()["try live"][0]["observations"]
        generation = [1]
        shadow = self.shadow(generation, deadline_s=0.5)
        shadow.HOLD_S = 0
        self.rig.poll_events(0.05)
        shadow.seen_running = True
        resident.stopped_context(self.rig, self.HART)  # parked behind the shadow's back
        shadow.shown(1, 11, observations)
        deadline = time.monotonic() + 3
        while shadow.resumes == 0 and time.monotonic() < deadline:
            shadow.step(self.rig.poll_events(0.05))
        self.assertEqual(shadow.resumes, 1)
        self.assertIsNone(shadow.parked)
        self.pump(shadow, 2)
        self.assertIn(shadow.entries[0]["outcome"], ("parked", "answered"))
        shadow.shown(1, 12, observations)
        self.pump(shadow, 3)
        self.assertEqual(shadow.entries[1]["outcome"], "answered",
                         shadow.entries[1].get("detail"))
        shadow.close()

    def test_7_a_resident_that_traps_is_parked_and_reported(self):
        observations = repertoire()["try live"][0]["observations"]
        generation = [1]
        shadow = self.shadow(generation, deadline_s=0.5)
        shadow.HOLD_S = 0
        self.rig.poll_events(0.05)
        resident.stopped_context(self.rig, self.HART)
        resident.probe(self.rig, self.HART, self.installed, 0x1000_0000)
        shadow.seen_running = True
        shadow.shown(1, 9, observations)
        self.pump(shadow, 3)
        deadline = time.monotonic() + 3
        while shadow.parked is None and time.monotonic() < deadline:
            shadow.step(self.rig.poll_events(0.05))
        self.assertIsNotNone(shadow.parked)
        self.assertTrue(shadow.parked["context"]["trapped"])
        self.assertEqual(shadow.parked["context"]["mtval"], 0x1000_0000)
        self.assertTrue(shadow.parked["left_parked"])
        shadow.shown(1, 10, observations)
        self.assertEqual(shadow.entries[-1]["outcome"], "parked")
        self.assertIn(shadow.entries[0]["outcome"], ("parked", "silent"))
        shadow.close()
        self.restart()
        self.assertEqual(self.ask(*repertoire()["try live"])["outcome"], "answered")


@unittest.skipUnless(LIVE and (REPO / "build" / "workloads" / "stream-shell.elf").is_file(),
                     "needs QEMU and built images")
class LiveShadow(unittest.TestCase):
    """One E0 case with the resident beside the external worker."""

    def test_the_resident_shadows_the_healthy_control(self):
        from bench import operator_e0

        tmp = Path(tempfile.mkdtemp(prefix="pe4-", dir=REPO / "build"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        run = tmp / "run"
        score = operator_e0.run_case("healthy-control", run, harts=e4.SHADOW_HARTS,
                                     resident=e4.attach())
        summary = e4.shadow_summary(run)
        # A busy host shows the worker fewer projections and may cost an
        # answer. It may not cost agreement, confinement or sleep.
        self.assertGreaterEqual(summary["deliveries"], 1)
        self.assertEqual(summary["comparison"].get("disagree", 0), 0, summary["disagreements"])
        self.assertGreaterEqual(summary["comparison"].get("agree", 0), 1)
        self.assertEqual([s for s in summary["stopped"] if s["context"].get("trapped")], [])
        self.assertEqual(set(summary["pmp_places_denied"].values()), {True})
        self.assertNotEqual(summary["sleeping"]["verdict"], "not_sleeping")
        if not score["invalid_fixture"]:
            self.assertGreaterEqual(summary["deliveries"], 4)
            self.assertEqual(summary["sleeping"]["verdict"], "sleeping")
            self.assertEqual(score["verdicts"]["continuity"], "pass")
        # The external worker's decisions were the only ones acted on.
        journal = [json.loads(line) for line in (run / "journal.jsonl").read_text().splitlines()]
        self.assertFalse([r for r in journal if "resident" in json.dumps(r)])


if __name__ == "__main__":
    unittest.main()
