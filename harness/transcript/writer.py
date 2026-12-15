"""Transcript writer — the append-only history the whole project rests on.

DESIGN.md §2 claim 4 promises bounded auditability: every *completed* operator
verb is a replayable, diffable record. A host killed after the machine changes
but before the wrapper appends its result can leave one uncertain in-flight
tail; `verbs/transcribe.py` names that bound rather than pretending a
post-response log is write-ahead. Within that honest boundary this file is
written defensively:

* **Append-only, line-buffered, LF.**  A session that dies mid-verb must still
  leave every completed record on disk.  Text mode with ``newline="\\n"`` keeps
  the file byte-identical on a Windows dev host (PLAN.md §0 warns about CRLF).
* **A partial trailing line is terminated on reopen**, never appended to.  A
  crashed writer leaves half a line; concatenating the next session onto it
  would turn one lost record into two.
* **Byte payloads are content-addressed out of the log** via `record.BlobStore`,
  so a 4 MiB `poke` costs one hash in the JSONL and the file stays readable.
* **The digest is taken of the value the rig actually returned**, before any
  encoding for storage.  The replayer digests the live rig's return value the
  same way, so the comparison is between two machines, not two serialisers.

Sequence numbers are dense and monotone within a file: the session header is
seq 0, so `Transcript.seq` is both "the seq the next record will get" and "the
number of records written so far".  Reopening an existing transcript continues
after the highest seq already present, because a resumed session is still the
same history.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping

from ..protocol import schema
from .record import (
    DIR_CMD,
    DIR_EVT,
    DIR_NOTE,
    INLINE_MAX,
    BlobStore,
    Record,
    digest,
    encode_bytes,
)

#: Version of the *transcript* format (not the port protocol).  Bump when the
#: meaning of an existing field changes; adding fields does not require it.
SCHEMA_VERSION = 1

#: Name of the header record every session opens with.
SESSION_RECORD = "session"


class TranscriptError(Exception):
    """A transcript file could not be read as one."""


# --------------------------------------------------------------------------
# Payload encoding
# --------------------------------------------------------------------------


def blob_root(path: str) -> str:
    """Default blob directory for a transcript: a sibling `<name>.blobs/`.

    Deriving it from the transcript path (rather than storing it inside the
    file) means a transcript plus its blobs can be moved or copied as one unit
    and still resolve.
    """
    return path + ".blobs"


def _encode_payload(value: Any, store: "_LazyBlobs") -> Any:
    """Render a verb argument or result as plain JSON, offloading byte blobs.

    `encode_bytes` only consults the store above `INLINE_MAX`, so the store is
    asked for only then: a session that never pokes anything large never
    creates an empty `blobs/` directory.
    """
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        return encode_bytes(data, store.get() if len(data) > INLINE_MAX else None)
    if isinstance(value, Mapping):
        return {str(k): _encode_payload(v, store) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode_payload(v, store) for v in value]
    if isinstance(value, (str, int, float)) or value is None:
        return value
    to_json = getattr(value, "to_json", None)
    if callable(to_json):
        return _encode_payload(to_json(), store)
    return value  # json.dumps' `default` hook gets the last word (and may raise)


def is_payload(d: Any) -> bool:
    """True if `d` is a byte payload written by `encode_bytes`."""
    return (
        isinstance(d, Mapping)
        and "sha256" in d
        and "len" in d
        and set(d) <= {"len", "sha256", "hex", "blob"}
    )


class _LazyBlobs:
    """A `BlobStore` that is not created until something actually needs it."""

    def __init__(self, root: str):
        self.root = root
        self._store: BlobStore | None = None

    def get(self) -> BlobStore:
        if self._store is None:
            self._store = BlobStore(self.root)
        return self._store

    def peek(self) -> BlobStore | None:
        """The store if it already exists on disk; never creates it."""
        if self._store is None and os.path.isdir(self.root):
            self._store = BlobStore(self.root)
        return self._store


# --------------------------------------------------------------------------
# Reading back what we wrote
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Scan:
    """The result of reading a transcript that may have died mid-write."""

    records: list[Record]
    #: The file ended with an unterminated line — a session that crashed.
    truncated: bool = False
    #: Complete lines that did not parse.  Real corruption, not a crash.
    corrupt: int = 0
    #: Human-readable notes about everything the scan had to forgive.
    problems: list[str] = field(default_factory=list)


def iter_records(path: str, *, tolerant: bool = True) -> Iterator[Record]:
    """Stream records, forgiving the partial last line of a crashed session.

    `record.read_jsonl` is the strict reader; this is the one the tools use,
    because a transcript's value is greatest exactly when the session that
    wrote it died.
    """
    with open(path, "rb") as f:
        for lineno, line in enumerate(f, 1):
            complete = line.endswith(b"\n")
            text = line.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
                rec = Record.from_json(obj)
            except (ValueError, KeyError, TypeError) as exc:
                if not complete:
                    if tolerant:
                        return  # torn tail: everything before it is still true
                    raise TranscriptError(f"{path}:{lineno}: truncated final line") from exc
                if tolerant:
                    continue
                raise TranscriptError(f"{path}:{lineno}: unparseable record") from exc
            yield rec


def scan(path: str) -> Scan:
    """Read a whole transcript, reporting what was wrong with it."""
    records: list[Record] = []
    problems: list[str] = []
    truncated = False
    corrupt = 0
    with open(path, "rb") as f:
        for lineno, line in enumerate(f, 1):
            complete = line.endswith(b"\n")
            text = line.strip()
            if not text:
                continue
            try:
                records.append(Record.from_json(json.loads(text)))
            except (ValueError, KeyError, TypeError) as exc:
                if not complete:
                    truncated = True
                    problems.append(
                        f"line {lineno}: truncated final line ({len(line)} bytes): {exc}"
                    )
                    break
                corrupt += 1
                problems.append(f"line {lineno}: unparseable record: {exc}")
    return Scan(records, truncated, corrupt, problems)


def read_transcript(path: str, *, tolerant: bool = True) -> list[Record]:
    """All records in `path`; see `iter_records` for the tolerance rule."""
    return list(iter_records(path, tolerant=tolerant))


def _last_seq(path: str) -> int:
    """Walk backwards to the last complete record, even across a long torn tail."""
    try:
        source = open(path, "rb")
    except FileNotFoundError:
        return -1
    with source:
        pos = source.seek(0, os.SEEK_END)
        pieces = []
        while pos:
            length = min(pos, 65536)
            pos -= length
            source.seek(pos)
            parts = source.read(length).split(b"\n")
            for i in reversed(range(len(parts))):
                pieces.append(parts[i])
                if i == 0 and pos:
                    break
                line = b"".join(reversed(pieces)).strip()
                pieces.clear()
                if not line:
                    continue
                try:
                    rec = Record.from_json(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    continue
                return rec.seq
    return -1


def _ends_with_newline(path: str) -> bool:
    size = os.path.getsize(path)
    if not size:
        return True
    with open(path, "rb") as f:
        f.seek(size - 1)
        return f.read(1) == b"\n"


def git_rev(start: str | None = None) -> str | None:
    """The repo revision, if this tree is a git checkout with a commit.

    Recorded in the header so a transcript can be tied to the harness that
    produced it — an unreproducible measurement is not a measurement.
    """
    root = start or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root, capture_output=True, timeout=5, check=False, text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    rev = out.stdout.strip()
    return rev if out.returncode == 0 and rev else None


# --------------------------------------------------------------------------
# The writer
# --------------------------------------------------------------------------


class Transcript:
    """An open, append-only transcript file.

    Thread-safe: the rig may poll events from one thread while the mind issues
    verbs from another, and two half-written lines would destroy the file's one
    invariant (one record per line).
    """

    def __init__(self, path: str, blobs: str | None = None,
                 meta: dict | None = None) -> None:
        self.path = os.path.abspath(path)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.blobs = _LazyBlobs(blobs if blobs is not None else blob_root(self.path))
        self._lock = threading.RLock()
        self._seq = _last_seq(self.path) + 1
        resumed = self._seq > 0
        # Never append onto a torn line: that would lose the next record too.
        needs_nl = os.path.exists(self.path) and not _ends_with_newline(self.path)
        self._f = open(self.path, "a", buffering=1, encoding="utf-8", newline="\n")
        if needs_nl:
            self._f.write("\n")
        self._closed = False
        self._header(meta or {}, resumed)

    # -- records -----------------------------------------------------------

    def _header(self, meta: dict, resumed: bool) -> Record:
        args: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "proto_ver": schema.PROTO_VERSION,
            "backend": meta.get("backend", "unknown"),
            "capabilities": sorted(meta.get("capabilities", ())),
            "t_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
            "git": git_rev(),
            "python": sys.version.split()[0],
        }
        if resumed:
            args["resumed"] = True
        for k, v in meta.items():
            if k not in ("backend", "capabilities"):
                args[k] = v
        return self._write(Record(seq=0, dir=DIR_NOTE, name=SESSION_RECORD, args=args))

    def cmd(self, name: str, args: dict, result: Any = None, ok: bool = True,
            error: str | None = None, meta: dict | None = None) -> Record:
        """Record one verb call — including one that was refused.

        A refusal is history: PLAN.md M0 item 4 requires the verbs a backend
        cannot do be "recorded as such", so a `VerbUnsupported` produces a
        record with ok=False, never a missing record.
        """
        rec = Record(
            seq=0, dir=DIR_CMD, name=name,
            args=_encode_payload(args, self.blobs),
            result_digest=digest(result) if (ok and result is not None) else None,
            result=_encode_payload(result, self.blobs) if ok else None,
            ok=ok, error=error, meta=dict(meta or {}),
        )
        return self._write(rec)

    def event(self, name: str, fields: dict) -> Record:
        """Record a gate -> mind event.  Never replayed; always compared."""
        return self._write(Record(seq=0, dir=DIR_EVT, name=name,
                                  args=_encode_payload(fields, self.blobs)))

    def note(self, text: str, **fields: Any) -> Record:
        """Operator prose: why, not what.  The replayer skips these entirely."""
        args = _encode_payload(dict(fields), self.blobs)
        args["text"] = text
        return self._write(Record(seq=0, dir=DIR_NOTE, name="note", args=args))

    def _write(self, rec: Record) -> Record:
        with self._lock:
            if self._closed:
                raise TranscriptError(f"transcript {self.path} is closed")
            rec.seq = self._seq
            # Serialise before committing the sequence number: a record that
            # cannot be encoded must not silently eat a seq and leave a hole
            # that looks like a lost record.
            line = rec.line() + "\n"
            self._f.write(line)
            self._seq += 1
        return rec

    # -- lifecycle ---------------------------------------------------------

    @property
    def seq(self) -> int:
        """The seq the next record will receive (== records written so far)."""
        return self._seq

    def close(self) -> None:
        """Flush and fsync.  Idempotent."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._f.flush()
                os.fsync(self._f.fileno())
            finally:
                self._f.close()

    def __enter__(self) -> "Transcript":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None and not self._closed:
            # The reason a session ended is part of the session.
            try:
                self.note("session aborted", exception=f"{exc_type.__name__}: {exc}")
            except Exception:  # pragma: no cover - never mask the real error
                pass
        self.close()
