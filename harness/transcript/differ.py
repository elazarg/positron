"""Diff two transcripts — "replayable, *diffable*" (DESIGN.md §2 claim 4).

Replay answers "did this history reproduce?"  The differ answers the question
that follows a failed replay, and the question a mind asks about its own work:
"what did I do differently the second time?"

What is compared is the *semantic* stream: for each `cmd` and `evt` record, its
direction, name, arguments, result digest and refusal status.  What is ignored:

* `t_wall` — advisory by decree (PLAN.md §0); wall clock is not behaviour.
* `seq` — two sessions that did the same things in the same order match even
  if one of them wrote an extra note first, so the alignment is positional,
  not by sequence number, and record numbers appear only as labels.
* `meta` — annotation the harness added, not something the machine did.
* the *representation* of a byte payload — the same bytes inlined as hex in one
  transcript and offloaded to a blob in another are the same bytes, and both
  forms carry the hash that proves it.
* `note` records — operator prose is not a machine operation.  A count is
  reported at the end so a prose-only difference is still visible.
* how many *stream* events there are — `tick`, `uart` and the rest of
  `replay.STREAM_EVENTS`.  The same heartbeat or the same console bytes arrive
  as one event or five depending on when the harness polled, so two identical
  sessions never had the same count and every pair of gate transcripts
  "differed".  They are left out of the alignment, exactly as replay leaves
  them out of its one-for-one matching.  What replay does still require of a
  stream is that it exists at all.  Replay can wait for a heartbeat; a diff of
  two finished files cannot, so a kind of stream present in one transcript and
  absent from the other is reported as *not established*: either the machine
  was silent, or that session stopped watching sooner.  The counts are printed
  either way.

Alignment uses `difflib.SequenceMatcher` over per-record keys, so an inserted
or deleted command shifts the diff rather than misaligning everything after it.

Exit status of the CLI (`main`, and `positron diff`): 0 when no difference was
found and nothing stands in the way of saying so; 1 on a semantic difference; 2
when no difference was found but sameness is not established, because a
transcript is damaged (unparseable lines, a torn final line, an explicit gap)
or unreadable, or because a stream exists on one side only.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from .record import DIR_CMD, DIR_EVT, DIR_NOTE, Record, canonical
from .replay import STREAM_EVENTS
from .writer import is_payload, scan, strip_representation

#: Longest record rendering printed in a diff block before elision.
_WIDTH = 220


#: Strip representation-only differences from a record field.
_norm = strip_representation


def _key(rec: Record) -> str:
    """Everything about a record that counts as behaviour, as a hashable key."""
    return canonical([rec.dir, rec.name, _norm(rec.args), rec.result_digest,
                      rec.ok, rec.error, _norm(rec.result)]).decode()


def _render(rec: Record) -> str:
    body = canonical({"args": _norm(rec.args)}).decode()
    head = f"#{rec.seq} {rec.dir} {rec.name}"
    if not rec.ok:
        head += f" !{_outcome(rec)}"
    if rec.result_digest:
        head += f" -> {rec.result_digest[:19]}"
    line = f"{head} {body}"
    return line if len(line) <= _WIDTH else line[:_WIDTH] + "..."


def _explain(a: Record, b: Record) -> list[str]:
    """Field-level account of two records that were aligned but differ."""
    out: list[str] = []
    if a.dir != b.dir or a.name != b.name:
        out.append(f"  verb     : {a.dir}/{a.name} -> {b.dir}/{b.name}")
    ka, kb = _norm(a.args), _norm(b.args)
    if ka != kb:
        keys = sorted(set(ka) | set(kb)) if isinstance(ka, dict) and isinstance(kb, dict) else []
        for k in keys:
            va, vb = ka.get(k, "<absent>"), kb.get(k, "<absent>")
            if va != vb:
                out.append(f"  args.{k:<4}: {_short(va)} -> {_short(vb)}")
        if not keys:
            out.append(f"  args     : {_short(ka)} -> {_short(kb)}")
    if (a.ok, a.error) != (b.ok, b.error):
        out.append(f"  outcome  : {_outcome(a)} -> {_outcome(b)}")
    if a.result_digest != b.result_digest:
        out.append(f"  result   : {a.result_digest} -> {b.result_digest}")
        if isinstance(a.result, dict) and isinstance(b.result, dict):
            out.extend(_explain_result(a.result, b.result))
    return out


def _explain_result(a: dict, b: dict) -> list[str]:
    if is_payload(a) and is_payload(b):
        if a["len"] != b["len"]:
            return [f"    length : {a['len']} -> {b['len']}"]
        if "hex" in a and "hex" in b:
            da, db = bytes.fromhex(a["hex"]), bytes.fromhex(b["hex"])
            for i, (x, y) in enumerate(zip(da, db)):
                if x != y:
                    return [f"    first differing byte at offset {i}: "
                            f"0x{x:02x} -> 0x{y:02x}"]
        return []
    out = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            out.append(f"    {k}: {_short(a.get(k))} -> {_short(b.get(k))}")
    return out[:12]


def _short(v: Any) -> str:
    text = v if isinstance(v, str) else canonical(v).decode()
    return text if len(text) <= 80 else text[:80] + "..."


def _outcome(rec: Record) -> str:
    return "ok" if rec.ok else f"{rec.outcome}({rec.error})"


def _is_stream(rec: Record) -> bool:
    return rec.dir == DIR_EVT and rec.name in STREAM_EVENTS


def _semantic(records: Iterable[Record]) -> list[Record]:
    return [r for r in records if r.dir in (DIR_CMD, DIR_EVT) and not _is_stream(r)]


@dataclass(frozen=True)
class Comparison:
    """A diff and the two facts a caller needs without parsing its text."""

    lines: list[str]
    #: The transcripts record different behaviour.
    different: bool
    #: Why "no difference" would not mean "the same": damage, or a stream that
    #: only one side has.  Empty when nothing stands in the way.
    unestablished: list[str]

    @property
    def status(self) -> int:
        """The CLI exit status: 0 identical, 1 different, 2 not established."""
        return 1 if self.different else 2 if self.unestablished else 0


def compare(a_path: str, b_path: str) -> Comparison:
    """Diff two transcripts and say whether they differ."""
    sa, sb = scan(a_path), scan(b_path)
    ra, rb = _semantic(sa.records), _semantic(sb.records)
    ka, kb = [_key(r) for r in ra], [_key(r) for r in rb]

    out = [
        f"--- a {a_path} ({len(sa.records)} records, {len(ra)} operations)",
        f"+++ b {b_path} ({len(sb.records)} records, {len(rb)} operations)",
    ]
    doubts: list[str] = []
    for label, sc in (("a", sa), ("b", sb)):
        unknown = [r for r in sc.records if r.dir == DIR_CMD and r.outcome == "unknown"]
        if unknown:
            doubts.append(f"{label} has {len(unknown)} command(s) with unknown outcome, "
                          f"first at seq {unknown[0].seq}")
        if sc.seal_state in ("open", "short", "broken"):
            doubts.extend(f"{label} {problem}" for problem in sc.problems)
        else:
            if sc.truncated:
                doubts.append(f"{label} is truncated: that session crashed mid-record")
            if sc.corrupt:
                doubts.append(f"{label} has {sc.corrupt} unparseable records")
        for gap in sc.gaps:
            doubts.append(f"{label} has an explicit gap: {gap.describe()}")
    out.extend(f"!!! {doubt}" for doubt in doubts)

    ops = difflib.SequenceMatcher(a=ka, b=kb, autojunk=False).get_opcodes()
    changes = [op for op in ops if op[0] != "equal"]

    # Streams: which kinds exist is behaviour, how many events is poll timing.
    streams_a = Counter(r.name for r in sa.records if _is_stream(r))
    streams_b = Counter(r.name for r in sb.records if _is_stream(r))
    one_sided = sorted(k for k in set(streams_a) | set(streams_b)
                       if bool(streams_a[k]) != bool(streams_b[k]))

    if not changes:
        out.append(f"no semantic divergence ({len(ra)} operations compared)")
    else:
        tag, i1, i2, j1, j2 = changes[0]
        first = f"first divergence: a[{i1}] vs b[{j1}]"
        if tag == "replace" and i2 - i1 == 1 and j2 - j1 == 1:
            out.append(f"{first} ({ra[i1].name} vs {rb[j1].name})")
            out.extend(_explain(ra[i1], rb[j1]))
        elif tag == "delete":
            out.append(f"{first}: b is missing {i2 - i1} operation(s) present in a")
        elif tag == "insert":
            out.append(f"{first}: b has {j2 - j1} extra operation(s) not in a")
        else:
            out.append(f"{first}: {i2 - i1} operation(s) replaced by {j2 - j1}")
        out.append("")
        for tag, i1, i2, j1, j2 in ops:
            if tag == "equal":
                if i2 - i1:
                    out.append(f"  = {i2 - i1} identical operation(s)")
                continue
            out.append(f"@@ a[{i1}:{i2}] b[{j1}:{j2}] @@")
            out.extend(f"- {_render(r)}" for r in ra[i1:i2])
            out.extend(f"+ {_render(r)}" for r in rb[j1:j2])

    for kind in one_sided:
        doubt = (f"stream {kind!r}: {streams_a[kind]} event(s) in a, {streams_b[kind]} "
                 "in b, so it is present on one side only")
        doubts.append(doubt)
        out.append(f"!!! {doubt}")
    counted = sorted(k for k in set(streams_a) | set(streams_b) if k not in one_sided)
    if counted:
        out.append("(stream events not aligned: "
                   + ", ".join(f"{k} {streams_a[k]} in a, {streams_b[k]} in b" for k in counted)
                   + " — how many is poll timing, not behaviour)")
    na = [r for r in sa.records if r.dir == DIR_NOTE]
    nb = [r for r in sb.records if r.dir == DIR_NOTE]
    if [r.args.get("text") for r in na] != [r.args.get("text") for r in nb]:
        out.append(f"(notes differ: {len(na)} in a, {len(nb)} in b — prose, not behaviour)")
    if doubts and not changes:
        out.append("(this does not establish that the sessions were the same: see the "
                   "!!! lines above)")
    return Comparison(out, bool(changes), doubts)


def diff(a_path: str, b_path: str) -> list[str]:
    """Human-readable diff of two transcripts.  Empty semantic diff => "identical"."""
    return compare(a_path, b_path).lines


def run(a_path: str, b_path: str) -> int:
    """Print the diff and return the exit status described in the module docstring."""
    try:
        result = compare(a_path, b_path)
    except OSError as exc:
        print(f"cannot read a transcript: {exc}", file=sys.stderr)
        return 2
    print("\n".join(result.lines))
    return result.status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m harness.transcript.differ",
        description="Diff two POSITRON transcripts, ignoring wall clock and numbering.")
    ap.add_argument("a")
    ap.add_argument("b")
    args = ap.parse_args(argv)
    return run(args.a, args.b)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
