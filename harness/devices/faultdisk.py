"""A disk image with a volatile write cache and scripted faults.

Test equipment for the record store. The image file is the durable medium.
In `volatile` mode a completed write lives only in memory until a flush
succeeds, and `lose_cache` throws the unflushed writes away: the model of a
device with a write cache that loses power. In write-through mode a completed
write is on the medium at once: the model of an emulator killed while the host
keeps its page cache.

A plan is a list of rules matched against a per-kind counter that starts when
the plan is armed:

    {"op": "write" | "flush" | "read", "index": n, "action": "error"}
    {"op": ..., "index": n, "action": "hold", "when": "before" | "after"}
    {"op": ..., "index": n, "action": "delay", "seconds": s}

`error` refuses the request with an I/O error and does not apply it. `delay`
applies the request and answers it late. `hold`
stops the disk at that request: `before` leaves it unapplied, `after` applies
it and withholds the answer. A held disk answers nothing further; whoever
serves it is expected to cut the machine's power next.

Every request is appended to `log` with what was done to it, so that a run can
show where a fault landed and not merely that one was requested.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any


class DiskError(Exception):
    """The disk refused the request with an I/O error."""


class Held(Exception):
    """The disk stopped at a planned point and answers nothing further."""


class FaultDisk:
    def __init__(self, path: str | os.PathLike, *, volatile: bool = True):
        self.path = os.fspath(path)
        self.volatile = volatile
        self._fd = os.open(self.path, os.O_RDWR)
        self.size = os.fstat(self._fd).st_size
        #: byte offset -> data, in arrival order, not yet on the medium
        self._cache: list[tuple[int, bytes]] = []
        self._rules: list[dict[str, Any]] = []
        self._counts = {"read": 0, "write": 0, "flush": 0}
        self.log: list[dict[str, Any]] = []
        self.held: dict[str, Any] | None = None
        self.held_event = threading.Event()
        self.lost: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    # -- plan ---------------------------------------------------------------

    def arm(self, rules: list[dict[str, Any]]) -> None:
        """Replace the plan and restart the counters it is matched against."""
        for rule in rules:
            if rule.get("op") not in self._counts or rule.get("action") not in ("error", "hold", "delay"):
                raise ValueError(f"unusable fault rule {rule!r}")
            if rule["action"] == "hold" and rule.get("when") not in ("before", "after"):
                raise ValueError(f"a hold needs when=before|after: {rule!r}")
        with self._lock:
            self._rules = [dict(rule) for rule in rules]
            self._counts = {kind: 0 for kind in self._counts}
            self.log.append({"event": "arm", "rules": [dict(rule) for rule in rules]})

    def _match(self, kind: str) -> tuple[int, dict[str, Any] | None]:
        index = self._counts[kind]
        self._counts[kind] += 1
        for rule in self._rules:
            if rule["op"] == kind and rule["index"] == index:
                return index, rule
        return index, None

    def _request(self, kind: str, offset: int, length: int, apply) -> Any:
        with self._lock:
            if self.held is not None:
                raise Held(self.held)
            index, rule = self._match(kind)
            entry = {"event": kind, "index": index, "offset": offset, "length": length,
                     "result": "ok"}
            self.log.append(entry)
            if rule is not None and rule["action"] == "error":
                entry["result"] = "error injected, not applied"
                raise DiskError(f"{kind} {index}: injected I/O error")
            if rule is not None and rule["action"] == "delay":
                entry["result"] = f"applied, answered {rule['seconds']} s late"
                result = apply()
                time.sleep(rule["seconds"])
                return result
            if rule is not None and rule["when"] == "before":
                entry["result"] = "held before applying"
                return self._hold(entry)
            result = apply()
            if rule is not None:
                entry["result"] = "applied, answer withheld"
                return self._hold(entry)
            return result

    def _hold(self, entry: dict[str, Any]):
        self.held = dict(entry)
        self.held_event.set()
        raise Held(self.held)

    # -- requests -----------------------------------------------------------

    def _check(self, offset: int, length: int) -> None:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise DiskError(f"request {offset}+{length} is outside the {self.size}-byte disk")

    def read(self, offset: int, length: int) -> bytes:
        self._check(offset, length)

        def apply() -> bytes:
            data = bytearray(os.pread(self._fd, length, offset))
            for at, cached in self._cache:
                low, high = max(at, offset), min(at + len(cached), offset + length)
                if low < high:
                    data[low - offset:high - offset] = cached[low - at:high - at]
            return bytes(data)

        return self._request("read", offset, length, apply)

    def write(self, offset: int, data: bytes) -> None:
        self._check(offset, len(data))

        def apply() -> None:
            if self.volatile:
                self._cache.append((offset, bytes(data)))
            else:
                os.pwrite(self._fd, data, offset)

        self._request("write", offset, len(data), apply)

    def flush(self) -> None:
        def apply() -> None:
            for at, cached in self._cache:
                os.pwrite(self._fd, cached, at)
            self._cache.clear()
            os.fsync(self._fd)

        self._request("flush", 0, 0, apply)

    # -- power --------------------------------------------------------------

    def lose_cache(self) -> dict[str, Any]:
        """Power is gone: whatever was not flushed never reaches the medium."""
        with self._lock:
            lost = {"event": "cache lost", "writes": len(self._cache),
                    "bytes": sum(len(data) for _at, data in self._cache),
                    "offsets": [at for at, _data in self._cache]}
            self._cache.clear()
            self.log.append(lost)
            self.lost.append(lost)
            return lost

    def restore_power(self) -> None:
        """A new boot sees the medium, no plan and no hold."""
        with self._lock:
            self.held = None
            self.held_event.clear()
            self._rules = []

    def settings(self) -> dict[str, Any]:
        return {
            "backend": "faultdisk",
            "write_cache": "volatile until flush" if self.volatile else "write-through",
            "unflushed_writes_at_power_loss": "discarded" if self.volatile else "kept",
            "flush": "applies cached writes to the image file, then fsync",
        }

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1
