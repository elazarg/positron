"""Replay — re-run a transcript against a fresh machine and prove it agrees.

The exit criterion for M0 (PLAN.md §2) is that a recorded session "replays to
identical UART output".  Replay is therefore not a debugging convenience; it is
the experiment that decides whether DESIGN.md §2 claim 4 holds at all.

How it works: take the `cmd` records in order, re-issue each verb against a
*fresh* rig, and compare `digest(result)` — the digest of what the live machine
just returned — against the `result_digest` the transcript recorded.  `t_wall`
is ignored by construction (PLAN.md §0: "replayer ignores t_wall"), `note`
records are skipped (prose is not an operation), and `evt` records are not
re-injected: events are things the machine did, not things the mind asked for.

Two failure modes are kept apart on purpose:

* **Divergence** — the machine behaved differently.  Reported at the *first*
  record where it happened, with the arguments, both digests, and a
  byte-offset or register-name level diff where the values can be recovered.
  Everything after a divergence is meaningless, so replay stops there.
* **Refusal mismatch** — the transcript recorded a mechanical refusal and the rig
  succeeded, or vice versa.  This is a divergence too: a backend that can do
  more than the recorded one is not replaying that history, it is writing a
  new one.

A missing reply is an unknown outcome. Preflight reports that uncertainty
before issuing commands. Repeating an interruption would prove nothing about
whether the original operation took effect.

`strict=False` exists for the case where a transcript is replayed against a
*different* backend (the M0 puppet's transcript against the M1 gate, say).
Then observation results may legitimately differ — a peek of a UART status
register, a hart's cycle counter — and only mutations must agree.  It never
tolerates a mutation mismatch, because that is the whole claim.

Events
------

Events are not re-injected, but they are compared, and in both directions.

* A recorded discrete event (`trap`, `irq`, `hello`, anything a backend
  invents) must occur in replay, in order within its kind.  Replay waits up to
  `event_timeout` for it.
* A discrete event the recording does *not* have is a divergence that names
  the event.  Looking for one needs an **observation window**, because "the
  machine did nothing else" is only ever true of the time somebody watched:
  replay drains the rig with a zero timeout after every command, and then
  keeps watching for `observe_window` seconds after the last record.  The
  drains cost one non-blocking poll per command; the final wait is paid once.
  An event is called unrecorded as soon as more of its kind have been seen
  than the transcript still has left to claim, so the report lands on the
  command that provoked it and not at the end.
* The window bounds the claim.  An event that arrives later than the window is
  not seen, and a recording that stopped watching before its own machine
  trapped will fail strict replay against a machine that behaves identically.
  The result text states the window so neither reading is hidden.
* Stream events (`tick`, `uart`, ...) stay exempt: how many arrive is a
  property of when the harness looked.  See `STREAM_EVENTS`.
* `strict=False` changes none of this.  It forgives observation *results*; an
  event is something the machine did.  The one field-level concession is that
  a `hello` event is matched by occurrence only, as the `hello` command is: a
  different machine may introduce itself differently, but it must still reboot
  where the recording did.

Gaps
----

A transcript reopened after a torn final line carries the damaged bytes and a
`gap` marker (see `writer.py`).  Replay accepts that shape under one rule:

    The marker is not an operation and nothing is re-issued for what was lost.
    The records on both sides are replayed in order on the same rig and every
    one is compared as usual.  The gap forgives nothing.

So a suffix that depended on the lost record diverges, and the report says that
it follows a gap, because the lost record is then the first suspect.  A suffix
that still matches is reported as matched, with the gap named and with the
statement that the final machine state is not established: a lost `poke` that
nothing later read back cannot be seen from here.
"""

from __future__ import annotations

import argparse
import importlib
import math
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from ..become import WorldDescriptor
from ..protocol import schema
from ..protocol.codec import Snapshot
from ..protocol.schema import Priv
from ..verbs.api import Event, Rig, RouteTarget, VerbError
from .record import (
    DIR_CMD,
    DIR_EVT,
    DIR_NOTE,
    BlobStore,
    Record,
    canonical,
    decode_bytes,
    digest,
    sha256,
)
from .writer import (
    SESSION_RECORD,
    Scan,
    blob_root,
    is_gap,
    is_payload,
    scan,
    strip_representation,
    wire_json,
)

#: Verbs whose *result* may legitimately differ between two runs, or between two
#: backends.  Taken from `schema.RESULT_IS_OBSERVATION` so the two tables cannot
#: drift apart; `hello` is added because it describes the machine, and a
#: different machine is allowed to introduce itself differently.
#:
#: Note this is deliberately *not* the complement of `schema.MUTATING`: `park`
#: appears in both.  Parking a hart mutates the machine and must be re-executed,
#: but the register file it returns is wherever that hart happened to be when the
#: interrupt landed — see the comment on `RESULT_IS_OBSERVATION`.
_OBSERVED_RESULT = frozenset(
    v.name.lower() for v in schema.RESULT_IS_OBSERVATION
) | {"hello"}


@dataclass
class ReplayResult:
    ok: bool
    compared: int
    divergence: Record | None
    detail: str
    #: Mismatches forgiven because `strict=False` and the verb only observed.
    tolerated: int = 0
    #: `note`/`evt` records, which are never replayed.
    skipped: int = 0
    #: Mismatches inside a region the caller *named* as nondeterministic.
    #: Counted separately from `tolerated` because "this differs and we said why"
    #: is a different claim from "this differs and we allowed it".
    volatile: int = 0
    volatile_why: list[str] = field(default_factory=list)
    #: Explicit gaps in the history.  Nothing was replayed for what they lost,
    #: so `ok` with `gaps` says "every surviving record matched", not "the
    #: machines are in the same state".
    gaps: int = 0
    #: Seconds replay kept watching for discrete events after the last record.
    window: float = 0.0
    #: A partial prefix can match even when the session's end is missing.
    incomplete: bool = False

    def exit_status(self, *, allow_gaps: bool = False) -> int:
        if self.incomplete:
            return 2
        if not self.ok:
            return 1
        return 2 if self.gaps and not allow_gaps else 0

    def __bool__(self) -> bool:
        return self.ok


# --------------------------------------------------------------------------
# Re-issuing a recorded verb
# --------------------------------------------------------------------------


class TranscriptIncomplete(Exception):
    """The transcript cannot supply this call: a lost blob, a malformed record.

    Kept distinct from every rig failure.  "your log is missing a payload" and
    "your machine behaved differently" are different bugs with different fixes,
    and conflating them would send the reader hunting in the wrong place.
    """


def _payload(value: Any, store: BlobStore | None) -> bytes:
    if not is_payload(value):
        raise TranscriptIncomplete(f"not a byte payload: {value!r}")
    try:
        data = decode_bytes(dict(value), store)
        if sha256(data) != value["sha256"] or len(data) != value["len"]:
            raise TranscriptIncomplete("payload changed during preflight")
        return data
    except (KeyError, OSError, ValueError) as exc:
        raise TranscriptIncomplete(
            f"payload {value.get('sha256')} ({value.get('len')} bytes) is "
            f"unavailable: {exc}") from exc


#: Every command name `bind` knows how to re-issue.  `hello` and `reset` are
#: not verbs but are recorded and replayed: they are how a session starts.
VERBS = frozenset({"hello", "reset", "peek", "poke", "regs", "run", "park",
                   "route", "tick", "sysreg", "prepare", "activate", "ack",
                   "finalize"})


def bind(name: str, args: dict, store: BlobStore | None) -> Callable[[Rig], Any]:
    """Turn a recorded command into a callable, extracting its arguments *now*.

    Arguments are decoded before the rig is touched so that a defective record
    is reported as a defective transcript rather than as a misbehaving machine:
    a `KeyError` for a missing field and a `KeyError` raised inside a backend
    are indistinguishable once they are on the same stack.
    """
    try:
        if name == "hello":
            return lambda rig: rig.hello()
        if name == "reset":
            return lambda rig: rig.reset()
        if name == "peek":
            addr, length = args["addr"], args["length"]
            return lambda rig: rig.peek(addr, length)
        if name == "poke":
            addr, data = args["addr"], _payload(args["data"], store)
            return lambda rig: rig.poke(addr, data)
        if name == "regs":
            hart = args["hart"]
            return lambda rig: rig.regs(hart)
        if name == "run":
            hart, pc = args["hart"], args["pc"]
            regs = dict(args.get("regs") or {}) or None
            priv = Priv(args.get("priv", int(Priv.M)))
            return lambda rig: rig.run(hart, pc, regs, priv)
        if name == "park":
            hart = args["hart"]
            return lambda rig: rig.park(hart)
        if name == "route":
            vec, target = args["vec"], RouteTarget.from_json(args["target"])
            return lambda rig: rig.route(vec, target)
        if name == "tick":
            period = args["period_us"]
            return lambda rig: rig.tick(period)
        if name == "sysreg":
            csr, rw = args["csr"], args.get("rw", "r")
            value, hart = args.get("value"), args.get("hart", 0)
            return lambda rig: rig.sysreg(csr, rw, value, hart)
        if name == "prepare":
            if args.get("constructor") is None:
                return lambda rig: rig.prepare()
            constructor, lifetime_us = args["constructor"], args["lifetime_us"]
            return lambda rig: rig.prepare(constructor, lifetime_us)
        if name == "activate":
            capability = args["capability"]
            descriptor = WorldDescriptor.from_json(args["descriptor"])
            return lambda rig: rig.activate(capability, descriptor)
        if name == "ack":
            generation = args["generation"]
            return lambda rig: rig.ack(generation)
        if name == "finalize":
            generation = args["generation"]
            return lambda rig: rig.finalize(generation)
    except TranscriptIncomplete:
        raise
    except (KeyError, ValueError, TypeError) as exc:
        raise TranscriptIncomplete(f"{name}: malformed arguments: {exc!r}") from exc
    raise KeyError(name)


def _is_observation(rec: Record) -> bool:
    if rec.name == "sysreg":
        return rec.args.get("rw", "r") != "w"
    return rec.name in _OBSERVED_RESULT


# --------------------------------------------------------------------------
# Explaining a divergence
# --------------------------------------------------------------------------


def _fmt_args(rec: Record) -> str:
    text = canonical(rec.args).decode()
    return text if len(text) <= 300 else text[:300] + "..."


class _Unknown:
    """The transcript did not keep enough of the result to show it."""

    def __repr__(self) -> str:
        return "<not recorded>"


UNKNOWN = _Unknown()


def _recover(rec: Record, store: BlobStore | None) -> Any:
    """The recorded result as a Python value, if the record kept enough of it."""
    if rec.result is None:
        return None
    if is_payload(rec.result):
        try:
            return _payload(rec.result, store)
        except TranscriptIncomplete:
            return UNKNOWN
    if isinstance(rec.result, dict) and {"x", "pc", "priv"} <= set(rec.result):
        try:
            return Snapshot.from_json(rec.result)
        except Exception:
            return UNKNOWN
    return rec.result


def _as_mapping(value: Any) -> dict | None:
    """A JSON view of a structured result (`Hello`, a dict), else None."""
    if isinstance(value, dict):
        return value
    to_json = getattr(value, "to_json", None)
    if callable(to_json):
        out = to_json()
        if isinstance(out, dict):
            return out
    return None


def _value_diff(expected: Any, actual: Any) -> list[str]:
    """A field-level or byte-level account of how two results differ."""
    out: list[str] = []
    if expected is UNKNOWN:
        return ["  the recorded result is not recoverable (payload not inlined and "
                "its blob is missing)"]
    if isinstance(expected, (bytes, bytearray)) and isinstance(actual, (bytes, bytearray)):
        if len(expected) != len(actual):
            out.append(f"  length   : {len(expected)} recorded, {len(actual)} observed")
        for i in range(min(len(expected), len(actual))):
            if expected[i] != actual[i]:
                lo = max(0, i - 8)
                out.append(f"  first differing byte at offset {i}: "
                           f"0x{expected[i]:02x} recorded, 0x{actual[i]:02x} observed")
                out.append(f"  recorded[{lo}:{i + 8}] = {expected[lo:i + 8].hex()}")
                out.append(f"  observed[{lo}:{i + 8}] = {actual[lo:i + 8].hex()}")
                break
        return out
    if isinstance(expected, Snapshot) and isinstance(actual, Snapshot):
        names = list(schema.XREGS) + ["pc", "priv"] + list(schema.SNAPSHOT_CSRS)
        for name in names:
            try:
                e, a = expected.named(name), actual.named(name)
            except KeyError:
                continue
            if e != a:
                out.append(f"  {name:<8}: 0x{e:016x} recorded, 0x{a:016x} observed")
        return out[:12]
    me, ma = _as_mapping(expected), _as_mapping(actual)
    if me is not None and ma is not None:
        for key in sorted(set(me) | set(ma)):
            if me.get(key) != ma.get(key):
                out.append(f"  {key:<10}: {me.get(key)!r} recorded, {ma.get(key)!r} observed")
        return out[:12]
    if expected is not None or actual is not None:
        out.append(f"  recorded : {expected!r}")
        out.append(f"  observed : {actual!r}")
    return out


def _divergence_text(rec: Record, headline: str, expected: Any, actual: Any,
                     store: BlobStore | None) -> str:
    lines = [f"seq {rec.seq} {rec.name}: {headline}",
             f"  args     : {_fmt_args(rec)}"]
    if rec.result_digest is not None:
        lines.append(f"  digest   : {rec.result_digest} recorded")
    if actual is not None or rec.result_digest is None:
        lines.append(f"             {digest(actual)} observed")
    lines += _value_diff(expected, actual)
    return "\n".join(lines)


# --------------------------------------------------------------------------
# The replayer
# --------------------------------------------------------------------------


#: Events that are a *stream* rather than a discrete occurrence.
#:
#: How many `uart` events a run produces is a property of when the harness looked,
#: not of what the machine did: the same bytes arrive as one event or five
#: depending on poll timing. Same for `tick` — a heartbeat is not something the
#: mind caused. Requiring these 1:1 asserts nothing and fails honest replays.
#:
#: What *is* checked for them: the console bytes are compared in full by the demo
#: (`bench/demo_m0.py::_console_matches`), and the heartbeat's absence is caught by
#: `GatePortRig._check_liveness`. So the information is not lost, it is checked
#: where it means something.
#:
#: Everything else — `trap`, `irq`, anything a backend invents — is discrete and
#: matched one for one. Those are the events that carry a demonstration.
STREAM_EVENTS = frozenset({"uart", "console", "serial", "tick"})


#: Seconds to keep watching for discrete events after the last record.
#:
#: Long enough for a trap raised by the final `run` to cross an emulated or a
#: 115200-baud serial port on a busy host; short enough to be paid once per
#: replay without anybody choosing a smaller number to avoid it.
OBSERVE_WINDOW_S = 0.5

#: The fields that identify a discrete event whose body also carries values
#: that depend on when the machine was looked at.  A trap's register file may
#: include clocks, a puppet `stop` carries a whole snapshot, and the host
#: watchdog reports wherever each hart happened to be spinning.  The
#: architectural occurrence is compared; the rest is an observation.
_IDENTITY_FIELDS = {
    "trap": ("hart", "cause", "epc", "tval"),
    "stop": ("hart", "signal", "pc", "reason"),
    "host-watchdog": ("harts", "after_s"),
}


def _identity(name: str, fields: dict, strict: bool = True) -> dict:
    """What must agree between a recorded event and a live one.

    Both sides must already be in recorded form: see `_recorded_form`.
    """
    if name in STREAM_EVENTS:
        return {}
    if name == "hello" and not strict:
        # As for the `hello` command: under strict=False a machine may describe
        # itself differently. That it announced itself again is still compared.
        return {}
    keys = _IDENTITY_FIELDS.get(name)
    if keys is None:
        return fields
    return {k: fields[k] for k in keys if k in fields}


def _recorded_form(fields: Any) -> Any:
    """Live event fields as the transcript would hold them.

    A recorded event has been through JSON: a `Snapshot` is a dict, bytes are a
    hashed payload, integer keys are strings. Comparing that with the live
    object compares two representations, and they never agree.
    """
    return strip_representation(wire_json(fields))


def _fmt_event(event: Event, strict: bool = True) -> str:
    shown = _identity(event.name, _recorded_form(event.fields), strict)
    text = canonical(shown).decode()
    return f"{event.name} {text if len(text) <= 300 else text[:300] + '...'}"


class _WatchFailed(Exception):
    """The rig raised while being polled: a machine that went away, not an event."""


class _Watch:
    """The events the replayed machine has produced and no record has claimed."""

    def __init__(self, rig: Rig, records: list[Record], strict: bool) -> None:
        self.rig = rig
        self.strict = strict
        self.pending: list[Event] = []
        #: Recorded discrete events not yet matched, by kind.
        self.unclaimed = Counter(r.name for r in records
                                 if r.dir == DIR_EVT and r.name not in STREAM_EVENTS)
        self.recorded = Counter(self.unclaimed)

    def poll(self, timeout: float) -> Event | None:
        """Drain the rig once. Returns an event no remaining record can claim."""
        try:
            events = self.rig.poll_events(timeout)
        except Exception as exc:  # e.g. the gate's heartbeat went quiet
            raise _WatchFailed(f"{type(exc).__name__}: {exc}") from exc
        for event in events:
            if event.name in STREAM_EVENTS and any(e.name == event.name for e in self.pending):
                continue
            self.pending.append(event)
        return self.surplus()

    def surplus(self) -> Event | None:
        seen: Counter = Counter()
        for event in self.pending:
            if event.name in STREAM_EVENTS:
                continue
            seen[event.name] += 1
            if seen[event.name] > self.unclaimed[event.name]:
                return event
        return None

    def claim(self, rec: Record, timeout: float) -> str | None:
        """Match discrete occurrences in order within each event kind."""
        expected = _identity(rec.name, strip_representation(rec.args), self.strict)
        deadline = time.monotonic() + timeout
        while True:
            for i, event in enumerate(self.pending):
                if event.name != rec.name:
                    continue
                if rec.name not in STREAM_EVENTS:
                    self.pending.pop(i)
                    self.unclaimed[rec.name] -= 1
                actual = _identity(event.name, _recorded_form(event.fields), self.strict)
                if actual != expected:
                    return f"{rec.name} fields differ, expected {expected!r}, observed {actual!r}"
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                seen = sorted({event.name for event in self.pending})
                return (f"the machine did not produce the {rec.name!r} event "
                        f"the transcript recorded (waited {timeout}s). Events seen "
                        f"and unclaimed: {seen or 'none'}")
            extra = self.poll(min(.2, remaining))
            if extra is not None:
                return (f"while waiting for the recorded {rec.name!r} event the machine "
                        f"produced a discrete event the transcript does not record: "
                        f"{_fmt_event(extra, self.strict)}")

    def watch(self, window: float) -> Event | None:
        """Keep polling for `window` seconds. Always polls at least once."""
        deadline = time.monotonic() + window
        while True:
            remaining = deadline - time.monotonic()
            extra = self.poll(max(0.0, remaining))
            if extra is not None or remaining <= 0:
                return extra
            # A rig that answers at once must not turn the wait into a spin.
            time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))


def _volatile_hit(rec: Record, regions) -> str | None:
    """Does this record read a region the caller named as nondeterministic?"""
    if not regions or rec.name != "peek":
        return None
    addr = rec.args.get("addr")
    length = rec.args.get("length", 0)
    if not isinstance(addr, int):
        return None
    for lo, hi, why in regions:
        if addr < hi and addr + length > lo:
            return why
    return None


def _issue(rec: Record, call: Callable[[Rig], Any], rig: Rig, strict: bool,
           volatile, store: BlobStore | None) -> tuple[str, str | None]:
    """Re-issue one recorded command and judge what came back.

    Returns ("match" | "tolerated" | "volatile" | "diverged" | "unknown", text), where the
    text is the divergence report or the name of the volatile region.
    """
    observation = _is_observation(rec)
    try:
        actual = call(rig)
    except VerbError as exc:
        reason = exc.reason.name.lower()
        if rec.outcome != "refused" or rec.error != reason:
            return "diverged", (
                f"seq {rec.seq} {rec.name}: rig refused ({reason}) but the transcript "
                f"recorded {'success' if rec.ok else rec.error!r}"
                f"\n  args     : {_fmt_args(rec)}\n  {exc}")
        return "match", None
    except Exception as exc:  # a broken backend, not a refusal
        return "unknown", (
            f"seq {rec.seq} {rec.name}: rig raised {type(exc).__name__}: {exc} "
            "(unknown outcome)"
            f"\n  args     : {_fmt_args(rec)}")

    if not rec.ok:
        if observation and not strict:
            return "tolerated", None
        return "diverged", (
            f"seq {rec.seq} {rec.name}: rig succeeded where the transcript recorded "
            f"a refusal ({rec.error!r})\n  args     : {_fmt_args(rec)}")

    if rec.result_digest is None:
        if actual is None:
            return "match", None
        mismatch = "the transcript recorded no result but the rig returned one"
    elif digest(actual) == rec.result_digest:
        return "match", None
    else:
        mismatch = "result digest mismatch"

    why = _volatile_hit(rec, volatile)
    if why is not None:
        return "volatile", why
    if observation and not strict:
        return "tolerated", None
    return "diverged", _divergence_text(rec, mismatch, _recover(rec, store), actual, store)


def replay(path: str, rig: Rig, *, strict: bool = True,
           blobs: str | None = None, event_timeout: float = 10.0,
           volatile: list[tuple[int, int, str]] | None = None,
           observe_window: float | None = None) -> ReplayResult:
    """Re-execute `path`'s commands against `rig` and compare every result.

    `volatile` names byte ranges that a second run may legitimately differ in —
    QEMU regenerates `/chosen/rng-seed` on every boot, so a `peek` of the device
    tree can never match. Without it, strict replay is impossible on any transcript
    that read the DTB, and both milestone demos fell back to `strict=False`, which
    tolerates *every* observation rather than one named one.

    A named region is a much weaker concession than a mode: it says which bytes,
    and why, and the result reports both.

    `observe_window` is how many seconds replay keeps watching for discrete
    events after the last record (default `OBSERVE_WINDOW_S`). Zero still drains
    once. The module docstring says what the window does and does not prove.
    """
    window = OBSERVE_WINDOW_S if observe_window is None else max(0.0, observe_window)
    root = blobs if blobs is not None else blob_root(path)
    # Never create the store here: opening a transcript must not write to disk.
    store = BlobStore(root) if os.path.isdir(root) else None
    compared = 0
    tolerated = 0
    skipped = 0
    volatile_n = 0
    volatile_why: list[str] = []

    # Preflight the same snapshot we will execute. A defect near the end
    # must never be discovered after replaying earlier side effects.
    history = scan(path)

    def result(ok: bool, rec: Record | None, detail: str, *,
               incomplete: bool = False) -> ReplayResult:
        return ReplayResult(ok, compared, rec, detail, tolerated, skipped,
                            volatile_n, volatile_why, len(history.gaps), window, incomplete)

    if history.corrupt or not history.records:
        return result(False, None, "Invalid history: " +
                      ("; ".join(history.problems) or "empty transcript"), incomplete=True)
    first = _first_real(history.records)
    calls = {}
    for i, rec in enumerate(history.records):
        problems = _problems(i, rec, store, first)
        if problems:
            return result(False, rec, f"seq {rec.seq}: the transcript is incomplete: "
                          + "; ".join(problems), incomplete=True)
        if rec.dir == DIR_CMD:
            if rec.outcome == "unknown":
                return result(False, rec, f"seq {rec.seq} {rec.name}: unknown outcome "
                              f"({rec.error!r}). No commands replayed.", incomplete=True)
            try:
                calls[i] = bind(rec.name, rec.args, store)
            except TranscriptIncomplete as exc:
                return result(False, rec,
                              f"seq {rec.seq}: the transcript is incomplete: {exc}", incomplete=True)

    watch = _Watch(rig, history.records, strict)
    #: Gaps already passed, so a later divergence can name its first suspect.
    crossed: list[int] = []
    last: Record | None = None

    def suspects() -> str:
        if not crossed:
            return ""
        return (f"\n  note     : this follows the explicit gap after seq {crossed[-1]}; "
                "the record lost there was not replayed and may explain it")

    def unrecorded(event: Event, when: str) -> ReplayResult:
        head = f"seq {last.seq} {last.name}: " if last is not None else ""
        kind = event.name
        text = (f"{head}the machine produced a discrete event the transcript does "
                f"not record\n  event    : {_fmt_event(event, strict)}"
                f"\n  observed : {when}"
                f"\n  recorded : {watch.recorded[kind]} {kind!r} event(s) in the whole "
                f"transcript, {watch.unclaimed[kind]} still unclaimed"
                "\n  note     : either the machine behaved differently, or the recording "
                "stopped watching before its own machine did this")
        if history.truncated:
            text += ("\n  note     : the transcript's final record is torn; it may have "
                     "been this event")
        for gap in history.gaps:
            if gap.after_seq not in crossed:
                # An event is recorded when it is polled, which can be later
                # than it happened. The record lost further on may be this one.
                text += (f"\n  note     : the history has an explicit gap after seq "
                         f"{gap.after_seq}; the record lost there may have been this event")
        return result(False, last, text + suspects())

    gap_after = {g.seq: g.after_seq for g in history.gaps}
    at: Record | None = None
    try:
        for i, rec in enumerate(history.records):
            at = rec
            if rec.dir == DIR_EVT:
                problem = watch.claim(rec, event_timeout)
                if problem:
                    return result(False, rec, f"seq {rec.seq}: {problem}" + suspects())
                skipped += 1
                continue
            if rec.dir != DIR_CMD:
                if is_gap(rec):
                    crossed.append(gap_after[rec.seq])
                skipped += 1
                continue
            verdict, text = _issue(rec, calls[i], rig, strict, volatile, store)
            if verdict in ("diverged", "unknown"):
                return result(False, rec, (text or "") + suspects(), incomplete=verdict == "unknown")
            if verdict == "tolerated":
                tolerated += 1
            else:
                compared += 1
                if verdict == "volatile":
                    volatile_n += 1
                    if text not in volatile_why:
                        volatile_why.append(text)
            last = rec
            # Zero timeout: this is a drain, not a wait. Whatever the command
            # provoked and the rig has already read is looked at now, so an
            # unrecorded trap is pinned to the command it followed.
            extra = watch.poll(0.0)
            if extra is not None:
                return unrecorded(extra, "in the drain straight after this command")

        at = last
        extra = watch.watch(window)
        if extra is not None:
            return unrecorded(extra, f"within {window:g}s after the last record")
    except _WatchFailed as exc:
        head = f"seq {at.seq} {at.name}: " if at is not None else ""
        return result(False, at, f"{head}the rig failed while replay was watching it "
                      f"for events\n  {exc}" + suspects(), incomplete=True)

    detail = (f"replayed {compared} commands against {rig.name}; all results matched; "
              "no unrecorded discrete event (drained after each command, then "
              f"watched {window:g}s after the last record)")
    if history.truncated:
        detail += " (complete prefix only, transcript truncated)"
    if history.seal_state == "open":
        detail += " (no current seal, ending unverified)"
    elif history.seal_state == "legacy":
        detail += " (legacy log, whole-line loss cannot be checked)"
    if history.gaps:
        where = ", ".join(f"after seq {g.after_seq}" for g in history.gaps)
        detail += (f" ({len(history.gaps)} explicit gap(s) in the history, {where}: "
                   "what was lost there was not replayed, so the records on both "
                   "sides match but the final machine state is not established)")
    if volatile_n:
        # Reported by name, not as a count. "Two differed" and "two differed
        # because they read a seed the firmware regenerates every boot" are
        # different claims, and only the second one is evidence.
        detail += (f" ({volatile_n} in named nondeterministic regions: "
                   + "; ".join(volatile_why) + ")")
    if tolerated:
        detail += f" ({tolerated} observation mismatches tolerated: strict=False)"
    return result(True, None, detail,
                  incomplete=history.truncated or history.seal_state == "open")


# --------------------------------------------------------------------------
# Structural validation — what `--rig none` can still check
# --------------------------------------------------------------------------


def validate(path: str, blobs: str | None = None, *,
             allow_gaps: bool = False) -> list[str]:
    """Check a transcript without a machine: shape, ordering, digest chain.

    Every byte payload carries its own sha256, and a `peek` result carries both
    that hash and the record's `result_digest`; they must be the same string.
    This is what makes a transcript self-checking: an edited blob, a lost blob
    or a doctored digest shows up here without booting anything.

    An explicit gap (`writer.Gap`) is well formed: the damaged bytes are where
    the marker says, the sequence is dense across it, and the records on both
    sides are checked as usual. It is still listed, as one "explicit gap" entry,
    because a history with a lost record is not a whole history and a caller
    that only asks "any problems?" must not be told there are none.
    `allow_gaps=True` is for the caller that has decided a declared gap is
    acceptable: it leaves those entries out and reports everything else.
    """
    return _validate_scan(scan(path), path, blobs, allow_gaps)


def _validate_scan(sc: Scan, path: str, blobs: str | None, allow_gaps: bool) -> list[str]:
    problems = list(sc.problems)
    if not allow_gaps:
        problems.extend(gap.describe() for gap in sc.gaps)
    root = blobs if blobs is not None else blob_root(path)
    store = BlobStore(root) if os.path.isdir(root) else None

    if not sc.records:
        problems.append("transcript is empty")
        return problems
    first = _first_real(sc.records)
    for i, rec in enumerate(sc.records):
        problems.extend(f"seq {rec.seq}: {p}" for p in _problems(i, rec, store, first))
    return problems


def _first_real(records: list[Record]) -> int:
    """Index of the first record that is not a gap marker.

    A writer that died inside its very first line leaves a gap before any
    header, so the header is the first record after it.
    """
    for i, rec in enumerate(records):
        if not is_gap(rec):
            return i
    return 0


def _problems(i: int, rec: Record, store: BlobStore | None, first: int = 0) -> list[str]:
    problems = []
    if i == first and (rec.dir != DIR_NOTE or rec.name != SESSION_RECORD):
        problems.append(f"expected the {DIR_NOTE}/{SESSION_RECORD} header")
    if rec.seq != i:
        problems.append(f"expected consecutive sequence {i}")
    if rec.dir == DIR_EVT and rec.name in ("trap", "irq"):
        fields = ("hart", "cause") if rec.name == "trap" else ("hart", "n")
        if any(type(rec.args.get(key)) is not int for key in fields):
            problems.append(f"incomplete {rec.name} identity")
    if rec.dir == DIR_CMD and rec.name not in VERBS:
        problems.append(f"unknown verb {rec.name!r}")
    if not rec.ok and not rec.error:
        problems.append("ok=false with no error string")
    for where, value in (("args", rec.args), ("result", rec.result)):
        problems.extend(f"{where}: {p}" for p in _check_payloads(value, store))
    if rec.ok and rec.result_digest and is_payload(rec.result):
        if rec.result["sha256"] != rec.result_digest:
            problems.append(f"result_digest {rec.result_digest} does not match "
                            f"payload hash {rec.result['sha256']}")
    return problems


def _check_payloads(value: Any, store: BlobStore | None) -> list[str]:
    out: list[str] = []
    if is_payload(value):
        if ("hex" in value and "blob" in value or type(value["len"]) is not int
                or not isinstance(value["sha256"], str)
                or not re.fullmatch("sha256:[0-9a-f]{64}", value["sha256"])):
            return ["malformed byte payload"]
        if "hex" in value:
            try:
                data = bytes.fromhex(value["hex"])
            except (TypeError, ValueError):
                return [f"payload {value['sha256']}: hex is not decodable"]
            if len(data) != value["len"]:
                out.append(f"payload {value['sha256']}: len says {value['len']}, "
                           f"hex holds {len(data)}")
            if sha256(data) != value["sha256"]:
                out.append(f"payload {value['sha256']}: inline bytes hash to {sha256(data)}")
        elif "blob" in value:
            if value["blob"] != value["sha256"]:
                return ["blob identifier does not match payload hash"]
            if store is None or not store.has(value["blob"]):
                out.append(f"payload {value['sha256']}: blob is missing from the store and is unavailable")
            else:
                data = store.get(value["blob"])
                if sha256(data) != value["blob"]:
                    out.append(f"payload {value['sha256']}: blob content hashes to "
                               f"{sha256(data)}")
                elif len(data) != value["len"]:
                    out.append(f"payload {value['sha256']}: len says {value['len']}, "
                               f"blob holds {len(data)}")
        else:
            out.append(f"payload {value['sha256']}: neither inline nor stored")
        return out
    if isinstance(value, dict):
        for v in value.values():
            out.extend(_check_payloads(v, store))
    elif isinstance(value, list):
        for v in value:
            out.extend(_check_payloads(v, store))
    return out


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def load_rig(spec: str) -> Rig | None:
    """Resolve `--rig`: "none", a backend spec, or "package.module:Factory".

    Backend specs go through `harness.rig.factory`, which is the one place that
    knows which machines exist. Guessing at candidate module paths here instead
    would leave `--rig gate` unable to replay a gate transcript, which is the
    transcript most worth replaying.

    A colon does not make a spec a module path: `gate:kernel=build/gate/gate.elf`
    is a backend with options (factory.py's own syntax). It is a module path
    only when the left side is not a backend and the right side is a bare
    attribute name.
    """
    if spec in ("none", "", None):
        return None
    from ..rig.factory import BACKENDS, open_rig

    name, _, rest = spec.partition(":")
    options = "=" in rest or "," in rest
    if not rest or options or name.strip() in BACKENDS:
        try:
            return open_rig(spec)
        except ValueError as exc:
            raise SystemExit(
                f"{exc}\n  known backends: {', '.join(sorted(BACKENDS))}\n"
                "  or use --rig none to validate structure only, "
                "or module:Factory for something else"
            ) from exc
        except Exception as exc:  # not built yet, or refused to start
            raise SystemExit(
                f"--rig {spec}: could not start that machine ({exc}).\n"
                "  use --rig none to validate structure and the digest chain only"
            ) from exc
    try:
        factory = getattr(importlib.import_module(name), rest)
    except (ImportError, AttributeError) as exc:
        raise SystemExit(
            f"--rig {spec!r}: expected a backend ({', '.join(sorted(BACKENDS))}, "
            f"optionally name:key=value,...) or module:Factory ({exc})") from exc
    return factory()


def run_cli(path: str, opener: Callable[[], Rig | None], *, strict: bool = True,
            blobs: str | None = None, window: float | None = None,
            allow_gaps: bool = False) -> int:
    """Shared status and reporting for both commands. Each owns its rig selector."""
    if window is not None and (not math.isfinite(window) or window < 0):
        print("--window needs a finite nonnegative number of seconds", file=sys.stderr)
        return 2
    rig = opener()
    try:
        if rig is None:
            sc = scan(path)
            problems = _validate_scan(sc, path, blobs, allow_gaps)
            for p in problems:
                print(f"transcript: {p}", file=sys.stderr)
            cmds = sum(1 for r in sc.records if r.dir == DIR_CMD)
            print(f"{path}: {len(sc.records)} records, {cmds} commands, "
                  f"{len(problems)} problems"
                  + (f" ({len(sc.gaps)} explicit gap(s))" if sc.gaps else "")
                  + (" (truncated)" if sc.truncated else "")
                  + f" (ending: {sc.seal_state})")
            return 2 if problems else 0
        result = replay(path, rig, strict=strict, blobs=blobs, observe_window=window)
    except OSError as exc:
        print(f"transcript: {exc}", file=sys.stderr)
        return 2
    finally:
        if rig is not None:
            rig.close()
    print(result.detail)
    status = result.exit_status(allow_gaps=allow_gaps)
    label = ("OK", "DIVERGED", "INCOMPLETE")[status]
    print(f"{label}: {result.compared} operations compared")
    return status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m harness.transcript.replay",
        description="Re-execute a POSITRON transcript and compare every result.")
    ap.add_argument("transcript")
    ap.add_argument("--rig", default="none",
                    help='"none" (validate structure only), a backend spec such as '
                         '"puppet" or "gate:kernel=...", or module:Factory')
    ap.add_argument("--blobs", default=None, help="blob store (default <transcript>.blobs)")
    ap.add_argument("--no-strict", action="store_true",
                    help="tolerate observation-only mismatches (never mutations, "
                         "never events)")
    ap.add_argument("--window", type=float, default=None, metavar="SECONDS",
                    help="how long to watch for unrecorded discrete events after the "
                         f"last record (default {OBSERVE_WINDOW_S})")
    ap.add_argument("--allow-gaps", action="store_true",
                    help="do not count an explicit gap as a problem with the transcript")
    args = ap.parse_args(argv)

    return run_cli(args.transcript, lambda: load_rig(args.rig), strict=not args.no_strict,
                   blobs=args.blobs, window=args.window, allow_gaps=args.allow_gaps)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
