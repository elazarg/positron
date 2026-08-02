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

Alignment uses `difflib.SequenceMatcher` over per-record keys, so an inserted
or deleted command shifts the diff rather than misaligning everything after it.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from typing import Any, Iterable

from .record import DIR_CMD, DIR_EVT, DIR_NOTE, Record, canonical
from .writer import is_payload, scan

#: Longest record rendering printed in a diff block before elision.
_WIDTH = 220


def _norm(value: Any) -> Any:
    """Strip representation-only differences from a record field."""
    if is_payload(value):
        return {"len": value["len"], "sha256": value["sha256"]}
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    return value


def _key(rec: Record) -> str:
    """Everything about a record that counts as behaviour, as a hashable key."""
    return canonical([rec.dir, rec.name, _norm(rec.args), rec.result_digest,
                      rec.ok, rec.error, _norm(rec.result)]).decode()


def _render(rec: Record) -> str:
    body = canonical({"args": _norm(rec.args)}).decode()
    head = f"#{rec.seq} {rec.dir} {rec.name}"
    if not rec.ok:
        head += f" !{rec.error}"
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
    return "ok" if rec.ok else f"refused({rec.error})"


def _semantic(records: Iterable[Record]) -> list[Record]:
    return [r for r in records if r.dir in (DIR_CMD, DIR_EVT)]


def diff(a_path: str, b_path: str) -> list[str]:
    """Human-readable diff of two transcripts.  Empty semantic diff => "identical"."""
    sa, sb = scan(a_path), scan(b_path)
    ra, rb = _semantic(sa.records), _semantic(sb.records)
    ka, kb = [_key(r) for r in ra], [_key(r) for r in rb]

    out = [
        f"--- a {a_path} ({len(sa.records)} records, {len(ra)} operations)",
        f"+++ b {b_path} ({len(sb.records)} records, {len(rb)} operations)",
    ]
    for label, sc in (("a", sa), ("b", sb)):
        if sc.truncated:
            out.append(f"!!! {label} is truncated: that session crashed mid-record")
        if sc.corrupt:
            out.append(f"!!! {label} has {sc.corrupt} unparseable records")

    ops = difflib.SequenceMatcher(a=ka, b=kb, autojunk=False).get_opcodes()
    changes = [op for op in ops if op[0] != "equal"]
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

    na = [r for r in sa.records if r.dir == DIR_NOTE]
    nb = [r for r in sb.records if r.dir == DIR_NOTE]
    if [r.args.get("text") for r in na] != [r.args.get("text") for r in nb]:
        out.append(f"(notes differ: {len(na)} in a, {len(nb)} in b — prose, not behaviour)")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m harness.transcript.differ",
        description="Diff two POSITRON transcripts, ignoring wall clock and numbering.")
    ap.add_argument("a")
    ap.add_argument("b")
    args = ap.parse_args(argv)
    lines = diff(args.a, args.b)
    print("\n".join(lines))
    return 0 if any(line.startswith("no semantic divergence") for line in lines) else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
