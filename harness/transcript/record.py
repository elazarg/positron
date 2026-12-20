"""Transcript records — the machine's complete history (DESIGN.md §2.4).

"Every mutation the machine ever underwent is a frame in the port transcript —
replayable, diffable, explainable in prose by the mind that wrote it."

Format (PLAN.md §0): append-only JSONL, one object per line::

    {"seq": 7, "t_wall": 1753..., "dir": "cmd", "name": "poke",
     "args": {"addr": 2147483648, "data": {"blob": "sha256:ab...", "len": 75}},
     "result_digest": "sha256:e3b0...", "ok": true}

Two rules make it replayable:

1. `t_wall` is *advisory* — the replayer ignores it.  Decisions may not replay
   (DESIGN.md §16); operations must.
2. Byte payloads never appear inline.  They are content-addressed into a
   sibling `blobs/` directory, so a transcript stays readable and a 4 MiB poke
   costs one hash in the log.  Small payloads (<= INLINE_MAX) are inlined as
   hex for legibility, and still hashed identically.

One line in a transcript may legitimately not be a record: the bytes a dead
writer left behind, kept in place by the writer that reopened the file and
followed by a `note` record named `gap` that carries their length and hash
(`writer.py`, "Gaps").  `read_jsonl` below is the strict reader and refuses
such a file; `writer.scan` is the one that understands it.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

from ..protocol.schema import Nak

#: Byte payloads at or below this size are written inline as hex.
INLINE_MAX = 64

DIR_CMD = "cmd"
DIR_EVT = "evt"
DIR_NOTE = "note"  # operator prose: why, not what.  Never replayed.

_REFUSALS = frozenset(nak.name.lower() for nak in Nak)


def outcome(ok: bool, error: str | None) -> str:
    """Only a mechanical reason establishes that a command was refused."""
    if ok:
        return "ok"
    if isinstance(error, str) and (
            error in _REFUSALS or
            (error.startswith("unknown_nak_") and error.removeprefix("unknown_nak_").isdecimal())):
        return "refused"
    return "unknown"


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> bytes:
    """Stable JSON encoding used for every digest in the system."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=_default).encode()


def _default(o: Any):
    if isinstance(o, (bytes, bytearray)):
        return {"hex": bytes(o).hex()}
    if hasattr(o, "to_json"):
        return o.to_json()
    if isinstance(o, frozenset):
        return sorted(o)
    raise TypeError(f"not JSON-encodable: {type(o).__name__}")


def digest(value: Any) -> str:
    """Digest of a verb result, for replay comparison."""
    if isinstance(value, (bytes, bytearray)):
        return sha256(bytes(value))
    return sha256(canonical(value))


class BlobStore:
    """Content-addressed side store for payloads too big to inline."""

    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def put(self, data: bytes) -> str:
        h = sha256(data)
        path = self.path(h)
        if not os.path.exists(path):
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        return h

    def get(self, h: str) -> bytes:
        with open(self.path(h), "rb") as f:
            return f.read()

    def path(self, h: str) -> str:
        return os.path.join(self.root, h.replace("sha256:", "") + ".bin")

    def has(self, h: str) -> bool:
        return os.path.exists(self.path(h))


def encode_bytes(data: bytes, store: BlobStore | None) -> dict:
    """Render a byte payload for a record: inline if small, blob if not."""
    h = sha256(data)
    out: dict[str, Any] = {"len": len(data), "sha256": h}
    if len(data) <= INLINE_MAX:
        out["hex"] = data.hex()
    elif store is not None:
        store.put(data)
        out["blob"] = h
    return out


def decode_bytes(d: dict, store: BlobStore | None) -> bytes:
    """Recover a byte payload written by `encode_bytes`."""
    if "hex" in d:
        return bytes.fromhex(d["hex"])
    if "blob" in d:
        if store is None:
            raise KeyError("blob payload but no blob store")
        return store.get(d["blob"])
    raise KeyError(f"no payload in {d!r}")


@dataclass
class Record:
    seq: int
    dir: str
    name: str
    args: dict = field(default_factory=dict)
    result_digest: str | None = None
    result: Any = None  # inlined only when small and useful
    ok: bool = True
    error: str | None = None
    t_wall: float = field(default_factory=time.time)
    meta: dict = field(default_factory=dict)
    prev_sha256: str | None = None

    @property
    def outcome(self) -> str:
        return outcome(self.ok, self.error)

    def to_json(self) -> dict:
        out: dict[str, Any] = {
            "seq": self.seq,
            "t_wall": round(self.t_wall, 6),
            "dir": self.dir,
            "name": self.name,
            "args": self.args,
        }
        if self.result_digest is not None:
            out["result_digest"] = self.result_digest
        if self.result is not None:
            out["result"] = self.result
        if not self.ok:
            out["ok"] = False
            out["error"] = self.error
        if self.meta:
            out["meta"] = self.meta
        if self.prev_sha256 is not None:
            out["prev_sha256"] = self.prev_sha256
        return out

    def line(self) -> str:
        return json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"),
                          default=_default)

    @classmethod
    def from_json(cls, d: dict) -> "Record":
        if (not isinstance(d, dict) or type(d.get("seq")) is not int or d["seq"] < 0
                or d.get("dir") not in (DIR_CMD, DIR_EVT, DIR_NOTE)
                or not isinstance(d.get("name"), str) or not d["name"]
                or type(d.get("ok", True)) is not bool
                or not isinstance(d.get("args", {}), dict)):
            raise ValueError("Invalid record fields")
        return cls(
            seq=d["seq"],
            dir=d["dir"],
            name=d["name"],
            args=d.get("args", {}),
            result_digest=d.get("result_digest"),
            result=d.get("result"),
            ok=d.get("ok", True),
            error=d.get("error"),
            t_wall=d.get("t_wall", 0.0),
            meta=d.get("meta", {}),
            prev_sha256=d.get("prev_sha256"),
        )


def read_jsonl(path: str) -> Iterator[Record]:
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield Record.from_json(json.loads(line))
