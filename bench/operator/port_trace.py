"""Read the port evidence shared by the E0, E1 and E3 scorers."""

from __future__ import annotations

import hashlib
import json
import lzma
import math
from pathlib import Path
from typing import Any

from harness.transcript.integrity import seal_path, verify_lines
from harness.transcript.record import Record
from harness.transcript.writer import is_gap


def read(path: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Read an entire JSONL stream, hashing the original uncompressed bytes."""
    try:
        raw = path.read_bytes() if path.is_file() else lzma.decompress(
            path.with_name(path.name + ".xz").read_bytes())
        if not raw.endswith(b"\n"):
            return None, None
        rows = [json.loads(line) for line in raw.splitlines()]
        if not all(isinstance(row, dict) for row in rows):
            return None, None
        seal = seal_path(path)
        linked = Path(seal).exists() or any("prev_sha256" in row for row in rows)
        if linked and verify_lines(raw.splitlines(keepends=True), seal):
            return None, None
    except (OSError, lzma.LZMAError, EOFError, ValueError):
        return None, None
    return rows, hashlib.sha256(raw).hexdigest()


def missing(rows: list[dict[str, Any]] | None, *, attachments: int = 0) -> str | None:
    """Return the first reason the records cannot witness a complete session."""
    if not rows:
        return "no readable port transcript"
    previous = None
    sessions = 0
    for i, row in enumerate(rows):
        try:
            record = Record.from_json(row)
        except ValueError:
            return f"malformed transcript record at {i}"
        if record.seq != i or is_gap(record):
            return f"gap in port records at {i}"
        header = (record.dir, record.name) == ("note", "session")
        sessions += int(header)
        if i == 0 and not header:
            return "missing port session header"
        t = row.get("t_wall")
        if (type(t) not in (int, float) or t < 0
                or (isinstance(t, float) and not math.isfinite(t))
                or (previous is not None and t < previous)):
            return f"missing or unordered transcript timestamp at {i}"
        previous = t
        if record.dir == "evt" and record.name == "tick" and (
                type(record.args.get("running_mask")) is not int
                or type(record.args.get("count")) is not int):
            return f"malformed heartbeat at {i}"
    last = rows[-1]
    if sessions != attachments + 1:
        return f"expected {attachments + 1} port sessions, saw {sessions}"
    if not attachments and not (last["dir"] == "note" and last["name"] == "note"
                                and last.get("args", {}).get("text") == "rig closed"):
        return "the transcript omits the rig's closing record"
    return None
