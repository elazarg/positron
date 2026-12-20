"""Detect damaged record links and lost final records in local transcripts.

Each record carries the digest of the previous physical record. The terminal
digest must live outside the log so cutting the log at a record boundary
leaves evidence of the cut. Neither file authenticates its author.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass

from .record import Record, canonical, sha256

ROOT = sha256(b"")


def seal_path(path: str | os.PathLike[str]) -> str:
    return os.fspath(path) + ".seal"


def read_seal(path: str | os.PathLike[str]) -> tuple[int, str] | None:
    try:
        with open(path, "rb") as source:
            data = source.read(1024)
    except FileNotFoundError:
        return None
    if len(data) < 1024:
        seal = json.loads(data)
        if (isinstance(seal, dict) and type(seal.get("records")) is int
                and seal["records"] > 0 and isinstance(seal.get("last_sha256"), str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", seal["last_sha256"])):
            return seal["records"], seal["last_sha256"]
    raise ValueError("invalid transcript seal")


def publish(path: str, count: int, last: str) -> None:
    """Called with the transcript locked and its final record synced."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, temp = tempfile.mkstemp(prefix=".seal-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(canonical({"records": count, "last_sha256": last}) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
        if hasattr(os, "O_DIRECTORY"):
            directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


@dataclass
class Chain:
    count: int = 0
    last: str = ROOT
    linked: bool = False
    broken: str | None = None

    def observe(self, record: Record, line: bytes) -> None:
        if record.prev_sha256 is not None:
            self.linked = True
        if self.linked and record.prev_sha256 != self.last and self.broken is None:
            self.broken = f"record chain broken at seq {record.seq}"
        self.last = sha256(line.removesuffix(b"\n"))
        self.count += 1

    def check(self, path: str | os.PathLike[str]) -> tuple[str, str | None]:
        """Return a state and an optional diagnostic for a scanned prefix."""
        if self.broken:
            return "broken", self.broken
        try:
            seal = read_seal(path)
        except (OSError, ValueError) as exc:
            return "broken", f"unreadable transcript seal ({exc})"
        if seal is None:
            if self.linked:
                return "open", "missing transcript seal, ending unverified"
            return "legacy", None
        records, last = seal
        if records > self.count:
            return "short", f"truncated transcript, seal names {records} records, found {self.count}"
        if records < self.count:
            return "open", f"unsealed records after the last close at record {records}"
        if not self.linked or last != self.last:
            return "broken", "final record does not match the transcript seal"
        return "sealed", None


def verify_lines(lines: Iterable[bytes], seal_path: str | os.PathLike[str]) -> list[str]:
    """Verify original, decompressed record lines against their sibling seal.

    For complete archive copies. The transcript reader separately understands
    explicitly marked gaps and validates payloads against the blob store.
    """
    chain = Chain()
    for number, line in enumerate(lines, 1):
        if not line.endswith(b"\n"):
            return [f"line {number} has no terminator"]
        try:
            record = Record.from_json(json.loads(line))
        except (TypeError, ValueError, KeyError) as exc:
            return [f"line {number} is not a record ({exc})"]
        chain.observe(record, line)
    if not chain.count:
        return ["empty transcript"]
    _, problem = chain.check(seal_path)
    return [problem] if problem else []
