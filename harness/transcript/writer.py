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
  would turn one lost record into two.  The damaged bytes stay where they are
  and a `gap` record is written straight after them, naming their length and
  hash: see "Gaps" below.
* **One writer per file.**  The writer holds an exclusive advisory lock on the
  transcript for its lifetime, so a second opener fails with
  `TranscriptLocked` instead of interleaving sequence numbers.
* **Each new record names its predecessor.** On close a sibling seal records
  the count and digest of the last record. A line-boundary cut of a closed
  file is detectable, even if all the surviving links are valid.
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

Gaps
----

A writer that dies inside `write` leaves a line that does not parse.  The
record it was writing described something that had already happened (records
are written after the verb returns), so the machine's history has a hole at
exactly that point, and nothing later can fill it.  Reopening such a file:

1. leaves the damaged bytes in place, adding only the missing newline;
2. writes a `note`/`gap` record immediately after them, in the sequence slot
   the lost record would have had, carrying the damaged region's offset,
   length and sha256 and the seq of the last intact record;
3. then writes the usual resumed session header and carries on.

`scan` reports such a region in `Scan.gaps` rather than `Scan.corrupt`, but
only while the bytes above the marker still hash to what the marker says.  An
unparseable line with no marker, a marker whose bytes were edited, and a
marker whose bytes were removed are all still corruption.  A reopen of a file
that ends cleanly writes no marker and is unchanged.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping

from ..protocol import schema
from . import integrity
from .record import (
    DIR_CMD,
    DIR_EVT,
    DIR_NOTE,
    INLINE_MAX,
    BlobStore,
    Record,
    _default,
    digest,
    encode_bytes,
    sha256,
)

try:  # POSIX only; the lock is skipped where it does not exist
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

#: Version of the *transcript* format (not the port protocol).  Bump when the
#: meaning of an existing field changes; adding fields does not require it.
SCHEMA_VERSION = 1

#: Name of the header record every session opens with.
SESSION_RECORD = "session"


#: Name of the `note` record that marks a place where history is uncertain.
GAP_RECORD = "gap"


class TranscriptError(Exception):
    """A transcript file could not be read as one."""


class TranscriptLocked(TranscriptError):
    """Another writer already holds this transcript open."""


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


def strip_representation(value: Any) -> Any:
    """A recorded value with byte payloads reduced to what identifies them.

    The same bytes inlined as hex in one record and offloaded to a blob in
    another are the same bytes, and both forms carry the hash that proves it.
    """
    if is_payload(value):
        return {"len": value["len"], "sha256": value["sha256"]}
    if isinstance(value, dict):
        return {k: strip_representation(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [strip_representation(v) for v in value]
    return value


class _NoBlobs:
    """Stands in for the blob store when a value is encoded but not stored."""

    def get(self) -> None:
        return None


def wire_json(value: Any) -> Any:
    """`value` exactly as a record would hold it after a round trip through JSON.

    Nothing is written anywhere: a large byte payload keeps its length and hash
    and simply has no body.
    """
    return json.loads(json.dumps(_encode_payload(value, _NoBlobs()), sort_keys=True,
                                 default=_default))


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
class Gap:
    """A declared hole in a transcript: damaged bytes and the marker after them.

    The bytes are still in the file, directly above the marker, and still hash
    to `sha256`; that is what separates a gap from corruption.
    """

    #: Seq of the `gap` marker, which is the slot the first lost record had.
    seq: int
    #: Seq of the last intact record before the damage, or -1 if there is none.
    after_seq: int
    #: 1-based line number and file offset of the first damaged byte.
    line: int
    offset: int
    #: The damaged bytes exactly as preserved, including line terminators.
    data: bytes
    sha256: str

    def describe(self) -> str:
        where = f"after seq {self.after_seq}" if self.after_seq >= 0 else "before any record"
        return (f"line {self.line}: explicit gap {where}: {len(self.data)} damaged bytes "
                f"preserved at offset {self.offset} ({self.sha256}); at least one "
                "record is lost")


@dataclass(frozen=True)
class Scan:
    """The result of reading a transcript that may have died mid-write."""

    records: list[Record]
    #: The file ended with an unterminated line — a session that crashed.
    truncated: bool = False
    #: Complete lines that did not parse and that no `gap` record accounts for.
    #: Real corruption, not a crash.
    corrupt: int = 0
    #: Human-readable notes about the damage the scan had to forgive.  Declared
    #: gaps are not listed here: they are in `gaps`, each with `describe()`.
    problems: list[str] = field(default_factory=list)
    #: Damaged regions that a later writer found, preserved and marked.
    gaps: list[Gap] = field(default_factory=list)
    #: A legacy log has neither links nor a published end. An open or short
    #: log can have a perfectly useful prefix without a verified ending.
    seal_state: str = "legacy"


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


def is_gap(rec: Record) -> bool:
    """True for the marker a reopening writer leaves after damaged bytes."""
    return rec.dir == DIR_NOTE and rec.name == GAP_RECORD


def scan(path: str) -> Scan:
    """Read a whole transcript, reporting what was wrong with it.

    A run of unparseable lines is a *gap* when the record that follows it is a
    `gap` marker whose length and hash match those bytes, and corruption
    otherwise.  The marker is kept in `records`: it holds a sequence number.
    """
    records: list[Record] = []
    problems: list[str] = []
    gaps: list[Gap] = []
    chain = integrity.Chain()
    truncated = False
    corrupt = 0
    #: The open run of damaged lines: (lineno, error) each, and their raw bytes.
    run: list[tuple[int, str]] = []
    run_bytes = bytearray()
    run_offset = 0

    def unaccounted() -> None:
        nonlocal corrupt
        corrupt += len(run)
        problems.extend(f"line {n}: unparseable record: {why}" for n, why in run)
        run.clear()
        run_bytes.clear()

    offset = 0
    with open(path, "rb") as f:
        for lineno, line in enumerate(f, 1):
            start, offset = offset, offset + len(line)
            complete = line.endswith(b"\n")
            text = line.strip()
            if not text:
                if run:
                    run_bytes += line  # still inside the damaged region
                continue
            try:
                rec = Record.from_json(json.loads(text))
            except (ValueError, KeyError, TypeError) as exc:
                if not complete:
                    truncated = True
                    problems.append(
                        f"line {lineno}: truncated final line ({len(line)} bytes): {exc}"
                    )
                    break
                if not run:
                    run_offset = start
                run.append((lineno, str(exc)))
                run_bytes += line
                continue
            if is_gap(rec):
                data = bytes(run_bytes)
                if (run and rec.args.get("damaged_len") == len(data)
                        and rec.args.get("damaged_sha256") == sha256(data)):
                    after = records[-1].seq if records else -1
                    gaps.append(Gap(rec.seq, after, run[0][0], run_offset, data, sha256(data)))
                    run.clear()
                    run_bytes.clear()
                else:
                    # The marker promises bytes that are not there as described.
                    unaccounted()
                    corrupt += 1
                    problems.append(
                        f"line {lineno}: gap marker at seq {rec.seq} names "
                        f"{rec.args.get('damaged_len')} damaged bytes "
                        f"({rec.args.get('damaged_sha256')}) that are not the bytes above it")
            elif run:
                unaccounted()
            chain.observe(rec, line)
            records.append(rec)
    if run:
        unaccounted()
    state, issue = chain.check(integrity.seal_path(path))
    if issue:
        problems.append(issue)
    if state == "short":
        truncated = True
    if state == "broken":
        corrupt = max(corrupt, 1)
    return Scan(records, truncated, corrupt, problems, gaps, state)


def read_transcript(path: str, *, tolerant: bool = True) -> list[Record]:
    """All records in `path`; see `iter_records` for the tolerance rule."""
    return list(iter_records(path, tolerant=tolerant))


def _lines_reversed(source) -> Iterator[tuple[int, bytes]]:
    """Yield (offset, raw line) from the last line of a binary file to the first.

    Lines keep their terminator, so `offset + len(line)` is where the next one
    starts.  Reads backwards in blocks: reopening a long transcript must not
    cost a pass over all of it.
    """
    pos = source.seek(0, os.SEEK_END)
    head = b""  # file[pos : pos + len(head)]; its first line may start earlier
    while pos:
        step = min(pos, 65536)
        pos -= step
        source.seek(pos)
        head = source.read(step) + head
        cut = head.find(b"\n")
        if cut < 0:
            continue
        whole, head = head[cut + 1:], head[:cut + 1]
        lines = whole.split(b"\n")
        last = lines.pop()  # b"" unless the file ends without a newline
        offsets = []
        at = pos + cut + 1
        for line in lines:
            offsets.append((at, line + b"\n"))
            at += len(line) + 1
        if last:
            offsets.append((at, last))
        yield from reversed(offsets)
    if head:
        yield 0, head


def _tail(path: str) -> tuple[int, int, str]:
    """The last parseable record's seq, byte end and physical line digest.

    (-1, 0, ROOT) when the file is missing or holds no record at all. Everything
    from the returned offset to the end of the file is blank or damaged.
    """
    try:
        source = open(path, "rb")
    except FileNotFoundError:
        return -1, 0, integrity.ROOT
    with source:
        for offset, line in _lines_reversed(source):
            text = line.strip()
            if not text:
                continue
            try:
                rec = Record.from_json(json.loads(text))
            except (ValueError, KeyError, TypeError):
                continue
            return rec.seq, offset + len(line), sha256(line.removesuffix(b"\n"))
    return -1, 0, integrity.ROOT


def _last_seq(path: str) -> int:
    """Seq of the last complete record, even across a long torn tail."""
    return _tail(path)[0]


def _damaged_tail(path: str, start: int) -> tuple[int, bytes]:
    """The bytes after the last intact record, minus any leading blank lines.

    Returns (offset of the first damaged byte, the bytes).  Empty bytes mean the
    file ends cleanly, give or take a missing final newline.
    """
    with open(path, "rb") as f:
        f.seek(start)
        rest = f.read()
    while rest:
        line, nl, after = rest.partition(b"\n")
        if line.strip():
            break
        start += len(line) + len(nl)
        rest = after
    return start, rest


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
        self._closed = False
        #: Whether this writer holds the exclusive lock.  False only where the
        #: platform or the filesystem has no advisory locks to take.
        self.locked = False
        self._f = open(self.path, "a", buffering=1, encoding="utf-8", newline="\n")
        try:
            # Lock before reading the tail: two openers that both read "last seq
            # is 7" and both write seq 8 are the failure this exists to prevent.
            self._acquire()
            last, end, self._prev = _tail(self.path)
            self._seq = last + 1
            self._seal = integrity.seal_path(self.path)
            try:
                sealed = integrity.read_seal(self._seal)
            except (OSError, ValueError) as exc:
                raise TranscriptError(f"cannot read {self._seal}: {exc}") from exc
            if sealed is not None:
                count, head = sealed
                if count == self._seq and head != self._prev:
                    raise TranscriptError("the last record differs from the transcript seal")
                if count > self._seq and not _damaged_tail(self.path, end)[1]:
                    # A torn line will be marked explicitly below. There is
                    # no such evidence to retain for a whole missing record.
                    raise TranscriptError("missing records before the sealed end of the transcript")
            gap = self._recover_tail(last, end)
            self._header(meta or {}, resumed=last >= 0 or gap)
        except BaseException:
            self._f.close()
            raise

    def _acquire(self) -> None:
        if fcntl is None:  # pragma: no cover - Windows
            return
        try:
            fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise TranscriptLocked(
                    f"transcript {self.path} is already open for writing. Two "
                    "writers on one file would interleave sequence numbers; close "
                    "the other session or record to a different path") from exc
            return  # a filesystem without locks: carry on as before, unlocked
        self.locked = True

    def _recover_tail(self, last: int, end: int) -> bool:
        """Terminate and mark whatever a dead writer left after the last record.

        Returns True if a gap was declared.  A file that ends cleanly is not
        touched, and one that only lacks its final newline gets the newline.
        """
        start, damaged = _damaged_tail(self.path, end)
        if not damaged.strip():
            # Never append onto an unterminated line, even an intact one.
            if not _ends_with_newline(self.path):
                self._f.write("\n")
            return False
        torn = not damaged.endswith(b"\n")
        region = damaged + (b"\n" if torn else b"")
        where = f"after seq {last}" if last >= 0 else "before any record"
        marker = Record(seq=self._seq, dir=DIR_NOTE, name=GAP_RECORD, args={
            "text": (f"history is uncertain here: {len(region)} bytes {where} do not "
                     "parse as a record and are preserved above this marker. At "
                     "least one completed operation or event is lost, and the "
                     "machine may have changed in ways no record describes."),
            "cause": "torn final line" if torn else "unparseable final lines",
            "after_seq": last,
            "damaged_offset": start,
            "damaged_len": len(region),
            "damaged_sha256": sha256(region),
        })
        # One write, so the terminator and the marker reach the file together.
        # A crash between them would leave a complete damaged line with nothing
        # after it, which the next reopen treats the same way.
        self._write(marker, prefix="\n" if torn else "")
        return True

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

    def _write(self, rec: Record, *, prefix: str = "") -> Record:
        with self._lock:
            if self._closed:
                raise TranscriptError(f"transcript {self.path} is closed")
            rec.seq = self._seq
            rec.prev_sha256 = self._prev
            # Serialise before committing the sequence number: a record that
            # cannot be encoded must not silently eat a seq and leave a hole
            # that looks like a lost record.
            line = rec.line()
            link = sha256(line.encode("utf-8"))
            self._f.write(prefix + line + "\n")
            self._prev = link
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
                integrity.publish(self._seal, self._seq, self._prev)
            finally:
                if self.locked:
                    # Explicitly, not by closing: a forked child may still hold
                    # this descriptor, and the lock belongs to all its copies.
                    try:
                        fcntl.flock(self._f.fileno(), fcntl.LOCK_UN)
                    except OSError:  # pragma: no cover - closing releases it too
                        pass
                    self.locked = False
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
