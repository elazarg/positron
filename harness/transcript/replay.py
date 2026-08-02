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
* **Refusal mismatch** — the transcript recorded `ok=false` and the rig
  succeeded, or vice versa.  This is a divergence too: a backend that can do
  more than the recorded one is not replaying that history, it is writing a
  new one.

`strict=False` exists for the case where a transcript is replayed against a
*different* backend (the M0 puppet's transcript against the M1 gate, say).
Then observation results may legitimately differ — a peek of a UART status
register, a hart's cycle counter — and only mutations must agree.  It never
tolerates a mutation mismatch, because that is the whole claim.
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Callable

from ..become import WorldDescriptor
from ..protocol import schema
from ..protocol.codec import Snapshot
from ..protocol.schema import Priv
from ..verbs.api import Rig, RouteTarget, VerbError, VerbUnsupported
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
    is_payload,
    iter_records,
    scan,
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
        return decode_bytes(dict(value), store)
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
            return lambda rig: rig.prepare()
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


def _await_event(rig: Rig, name: str, timeout: float,
                 pending: list[str]) -> bool:
    """Wait for the machine to do the thing the transcript says it did next.

    Events are *not* required in order — console output and watchdog ticks are
    not ordered against each other in any way the mind controls — but they must
    not be **lost**, and an earlier version of this function lost them. It
    returned on the first match and discarded the rest of the batch, and since the
    gate ticks every 100 ms by design, a wait for a `tick` reliably swallowed any
    `trap` that arrived beside it. The M1 demo therefore reported both of its
    traps — the entire heal-loop demonstration — as never having happened, and
    called the replay green.

    So everything drained goes into `pending`, and a later record can be satisfied
    from there. `pending` is the queue of things the machine really did that the
    transcript has not yet accounted for.
    """
    import time as _time

    stream = name in STREAM_EVENTS
    if name in pending:
        if not stream:
            pending.remove(name)
        return True
    deadline = _time.monotonic() + timeout
    while _time.monotonic() < deadline:
        for ev in rig.poll_events(0.2):
            pending.append(ev.name)
        if name in pending:
            if not stream:
                pending.remove(name)
            return True
    return False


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


def replay(path: str, rig: Rig, *, strict: bool = True,
           blobs: str | None = None, event_timeout: float = 10.0,
           volatile: list[tuple[int, int, str]] | None = None) -> ReplayResult:
    """Re-execute `path`'s commands against `rig` and compare every result.

    `volatile` names byte ranges that a second run may legitimately differ in —
    QEMU regenerates `/chosen/rng-seed` on every boot, so a `peek` of the device
    tree can never match. Without it, strict replay is impossible on any transcript
    that read the DTB, and both milestone demos fell back to `strict=False`, which
    tolerates *every* observation rather than one named one.

    A named region is a much weaker concession than a mode: it says which bytes,
    and why, and the result reports both.
    """
    root = blobs if blobs is not None else blob_root(path)
    # Never create the store here: opening a transcript must not write to disk.
    store = BlobStore(root) if os.path.isdir(root) else None
    compared = 0
    tolerated = 0
    skipped = 0
    volatile_n = 0
    volatile_why: list[str] = []
    #: Events the machine produced that no record has claimed yet.
    pending: list[str] = []

    # Streamed, and tolerant of a torn last line: a session that crashed still
    # replays up to its final complete record, which is exactly the point.
    for rec in iter_records(path):
        if rec.dir == DIR_EVT:
            # Events are not re-injected — they are *waited for*.  A session's
            # commands are interleaved with the machine doing things, and the
            # order matters causally: the operator peeked the faulting
            # instruction *because* a trap had already frozen the hart.  Replay
            # that skips the wait arrives at the next command with the machine
            # still running and fails for a reason that has nothing to do with
            # whether the history is reproducible.
            if not _await_event(rig, rec.name, event_timeout, pending):
                # A missing event is a divergence in **both** modes, and
                # deliberately not forgivable under `strict=False`.
                #
                # `strict=False` exists to tolerate results that legitimately
                # differ between two runs — a hart's pc when it was interrupted, a
                # live cycle counter. "The machine did not fault this time" is not
                # that: it is the machine behaving differently, and filing it as an
                # observation mismatch is how a replay comes to report success
                # while the demonstration it was proving did not happen.
                return ReplayResult(
                    False, compared, rec,
                    f"seq {rec.seq}: the machine did not produce the {rec.name!r} event "
                    f"the transcript recorded (waited {event_timeout}s). Events seen "
                    f"and unclaimed: {sorted(set(pending)) or 'none'}\n"
                    f"  fields   : {_fmt_args(rec)}",
                    tolerated, skipped, volatile_n, volatile_why)
            skipped += 1
            continue
        if rec.dir != DIR_CMD:
            skipped += 1
            continue
        if rec.name not in VERBS:
            return ReplayResult(
                False, compared, rec,
                f"seq {rec.seq}: transcript contains unknown verb {rec.name!r}",
                tolerated, skipped, volatile_n, volatile_why)

        observation = _is_observation(rec)
        try:
            actual = bind(rec.name, rec.args, store)(rig)
        except TranscriptIncomplete as exc:
            return ReplayResult(
                False, compared, rec,
                f"seq {rec.seq} {rec.name}: cannot be re-issued, the transcript is "
                f"incomplete\n  args     : {_fmt_args(rec)}\n  {exc}",
                tolerated, skipped, volatile_n, volatile_why)
        except VerbUnsupported as exc:
            if rec.ok:
                return ReplayResult(
                    False, compared, rec,
                    f"seq {rec.seq} {rec.name}: rig refused (unsupported) a verb the "
                    f"transcript performed\n  args     : {_fmt_args(rec)}\n  {exc}",
                    tolerated, skipped, volatile_n, volatile_why)
            compared += 1
            continue
        except VerbError as exc:
            reason = exc.reason.name.lower()
            if rec.ok or (rec.error not in (None, reason)):
                return ReplayResult(
                    False, compared, rec,
                    f"seq {rec.seq} {rec.name}: rig refused ({reason}) but the transcript "
                    f"recorded {'success' if rec.ok else rec.error!r}"
                    f"\n  args     : {_fmt_args(rec)}\n  {exc}",
                    tolerated, skipped, volatile_n, volatile_why)
            compared += 1
            continue
        except Exception as exc:  # a broken backend, not a refusal
            if (not rec.ok and rec.error == "exception"
                    and rec.meta.get("type") == type(exc).__name__):
                compared += 1  # it broke the same way twice: same history
                continue
            return ReplayResult(
                False, compared, rec,
                f"seq {rec.seq} {rec.name}: rig raised {type(exc).__name__}: {exc}"
                f"\n  args     : {_fmt_args(rec)}",
                tolerated, skipped, volatile_n, volatile_why)

        if not rec.ok:
            if observation and not strict:
                tolerated += 1
                continue
            return ReplayResult(
                False, compared, rec,
                f"seq {rec.seq} {rec.name}: rig succeeded where the transcript recorded "
                f"a refusal ({rec.error!r})\n  args     : {_fmt_args(rec)}",
                tolerated, skipped, volatile_n, volatile_why)

        if rec.result_digest is None:
            if actual is None:
                compared += 1
                continue
            mismatch = "the transcript recorded no result but the rig returned one"
        elif digest(actual) == rec.result_digest:
            compared += 1
            continue
        else:
            mismatch = "result digest mismatch"

        why = _volatile_hit(rec, volatile)
        if why is not None:
            volatile_n += 1
            if why not in volatile_why:
                volatile_why.append(why)
            compared += 1
            continue
        if observation and not strict:
            tolerated += 1
            continue
        return ReplayResult(
            False, compared, rec,
            _divergence_text(rec, mismatch, _recover(rec, store), actual, store),
            tolerated, skipped, volatile_n, volatile_why)

    detail = f"replayed {compared} commands against {rig.name}; all results matched"
    if volatile_n:
        # Reported by name, not as a count. "Two differed" and "two differed
        # because they read a seed the firmware regenerates every boot" are
        # different claims, and only the second one is evidence.
        detail += (f" ({volatile_n} in named nondeterministic regions: "
                   + "; ".join(volatile_why) + ")")
    if tolerated:
        detail += f" ({tolerated} observation mismatches tolerated: strict=False)"
    return ReplayResult(True, compared, None, detail, tolerated, skipped,
                        volatile_n, volatile_why)


# --------------------------------------------------------------------------
# Structural validation — what `--rig none` can still check
# --------------------------------------------------------------------------


def validate(path: str, blobs: str | None = None) -> list[str]:
    """Check a transcript without a machine: shape, ordering, digest chain.

    Every byte payload carries its own sha256, and a `peek` result carries both
    that hash and the record's `result_digest`; they must be the same string.
    This is what makes a transcript self-checking: an edited blob, a lost blob
    or a doctored digest shows up here without booting anything.
    """
    problems: list[str] = []
    sc: Scan = scan(path)
    problems.extend(sc.problems)
    root = blobs if blobs is not None else blob_root(path)
    store = BlobStore(root) if os.path.isdir(root) else None

    if not sc.records:
        problems.append("transcript is empty")
        return problems
    head = sc.records[0]
    if head.dir != DIR_NOTE or head.name != SESSION_RECORD:
        problems.append(f"seq {head.seq}: first record is {head.dir}/{head.name}, "
                        f"expected the {DIR_NOTE}/{SESSION_RECORD} header")

    prev = None
    for rec in sc.records:
        if prev is not None and rec.seq <= prev:
            problems.append(f"seq {rec.seq}: not increasing (previous was {prev})")
        prev = rec.seq
        if rec.dir == DIR_CMD and rec.name not in VERBS:
            problems.append(f"seq {rec.seq}: unknown verb {rec.name!r}")
        if not rec.ok and not rec.error:
            problems.append(f"seq {rec.seq}: ok=false with no error string")
        for where, value in (("args", rec.args), ("result", rec.result)):
            problems.extend(f"seq {rec.seq}: {where}: {p}"
                            for p in _check_payloads(value, store))
        if rec.ok and rec.result_digest and is_payload(rec.result):
            if rec.result["sha256"] != rec.result_digest:
                problems.append(
                    f"seq {rec.seq}: result_digest {rec.result_digest} does not match "
                    f"payload hash {rec.result['sha256']}")
    return problems


def _check_payloads(value: Any, store: BlobStore | None) -> list[str]:
    out: list[str] = []
    if is_payload(value):
        if "hex" in value:
            try:
                data = bytes.fromhex(value["hex"])
            except ValueError:
                return [f"payload {value['sha256']}: hex is not decodable"]
            if len(data) != value["len"]:
                out.append(f"payload {value['sha256']}: len says {value['len']}, "
                           f"hex holds {len(data)}")
            if sha256(data) != value["sha256"]:
                out.append(f"payload {value['sha256']}: inline bytes hash to {sha256(data)}")
        elif "blob" in value:
            if store is None or not store.has(value["blob"]):
                out.append(f"payload {value['sha256']}: blob is missing from the store")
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

#: Where a puppet rig might live once A2/A6's siblings land.  Tried in order.
def load_rig(spec: str) -> Rig | None:
    """Resolve `--rig`: "none", a backend name, or "package.module:Factory".

    Backend names go through `harness.rig.factory`, which is the one place that
    knows which machines exist. This used to guess from a hardcoded list of three
    candidate module paths, two of which never existed — and it knew nothing about
    the gate at all, so `--rig gate` could not replay a gate transcript, which is
    the transcript most worth replaying.
    """
    if spec in ("none", "", None):
        return None
    if ":" not in spec:
        from ..rig.factory import BACKENDS, open_rig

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
    mod_name, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit(f"--rig {spec!r}: expected module:Factory")
    factory = getattr(importlib.import_module(mod_name), attr)
    return factory()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m harness.transcript.replay",
        description="Re-execute a POSITRON transcript and compare every result.")
    ap.add_argument("transcript")
    ap.add_argument("--rig", default="none",
                    help='"none" (validate structure only), "puppet", or module:Factory')
    ap.add_argument("--blobs", default=None, help="blob store (default <transcript>.blobs)")
    ap.add_argument("--no-strict", action="store_true",
                    help="tolerate observation-only mismatches (never mutations)")
    args = ap.parse_args(argv)

    problems = validate(args.transcript, args.blobs)
    for p in problems:
        print(f"transcript: {p}", file=sys.stderr)

    rig = load_rig(args.rig)
    if rig is None:
        sc = scan(args.transcript)
        cmds = sum(1 for r in sc.records if r.dir == DIR_CMD)
        print(f"{args.transcript}: {len(sc.records)} records, {cmds} commands, "
              f"{len(problems)} problems"
              + (" (file is truncated: the session crashed)" if sc.truncated else ""))
        return 2 if problems else 0

    try:
        result = replay(args.transcript, rig, strict=not args.no_strict, blobs=args.blobs)
    finally:
        rig.close()
    print(result.detail)
    if not result.ok:
        return 1
    return 2 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
