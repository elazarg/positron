"""QMP client — the machine's power switch, next to RSP's debugger cable.

RSP can read and write the machine but cannot ask *what the machine is*: it has
no notion of "paused", no way to enumerate vCPUs as QEMU sees them, and no
`quit`.  QMP supplies exactly that, and nothing else is asked of it here.  The
division is deliberate — DESIGN.md §3 says the mind acts through verbs, and a
verb never turns into "ask QEMU nicely"; QMP is workshop equipment
(DESIGN.md §5.3), the bench vice that holds the specimen.

The protocol is line-delimited JSON over a Unix socket:

    server -> {"QMP": {"version": ..., "capabilities": [...]}}     greeting
    client -> {"execute": "qmp_capabilities"}
    server -> {"return": {}}

Two things make a naive implementation wrong, and both are handled here:

* **Asynchronous events interleave with replies.**  `{"event": "STOP", ...}`
  can arrive between a command and its answer, so the reader must queue events
  and keep looking rather than mistaking the first object for the reply.
* **Replies are correlated by `id`, not by order.**  Every command sent by this
  client carries a monotonic `id`; an object without a matching `id` is either
  an event or a straggler from a request that already timed out, and treating
  it as the current reply would silently mispair results.
"""

from __future__ import annotations

import json
import os
import socket
import time
from typing import Any


class QmpError(Exception):
    """QEMU refused a command, or the monitor misbehaved.

    Carries the machine-readable `class`/`desc` when QEMU supplied them, so a
    caller can distinguish "no such command" from "wrong arguments" without
    scraping prose.
    """

    def __init__(self, message: str, error: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.error = error or {}

    @property
    def error_class(self) -> str:
        return str(self.error.get("class", ""))


class QmpClient:
    """A synchronous QMP client over a Unix socket."""

    def __init__(self, path: str, timeout: float = 10.0) -> None:
        self.path = path
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self.greeting: dict[str, Any] = {}
        self._buf = bytearray()
        self._events: list[dict[str, Any]] = []
        self._next_id = 1

    # -- lifecycle ---------------------------------------------------------

    def connect(self) -> dict[str, Any]:
        """Connect, read the greeting, leave capabilities negotiation done.

        Returns the greeting because it names the QEMU version, and a
        transcript that records which emulator produced a measurement is worth
        more than one that does not.
        """
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)
        self._buf.clear()
        self._events.clear()
        greeting = self._read_object(time.monotonic() + self.timeout)
        if "QMP" not in greeting:
            raise QmpError(f"expected a QMP greeting, got {greeting!r}")
        self.greeting = greeting
        self.execute("qmp_capabilities")
        return greeting

    def close(self) -> None:
        """Drop the socket.  Idempotent; never raises."""
        if self.sock is None:
            return
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None

    def __enter__(self) -> "QmpClient":
        if self.sock is None:
            self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @classmethod
    def wait_for_socket(cls, path: str, deadline: float) -> None:
        """Block until `path` exists, or raise once the deadline passes.

        QEMU creates the monitor socket a little after `fork`; polling the file
        is cheaper and far more reliable than sleeping a guessed interval.
        """
        while time.monotonic() < deadline:
            if os.path.exists(path):
                return
            time.sleep(0.01)
        raise QmpError(f"QMP socket {path!r} never appeared")

    # -- commands ----------------------------------------------------------

    def execute(self, cmd: str, **args: Any) -> Any:
        """Run one QMP command and return its `return` value.

        `**args` becomes the `arguments` object; it is omitted entirely when
        empty, because QEMU rejects `"arguments": {}` for some commands.
        """
        if self.sock is None:
            raise QmpError("not connected")
        req_id = self._next_id
        self._next_id += 1
        request: dict[str, Any] = {"execute": cmd, "id": req_id}
        if args:
            request["arguments"] = dict(args)
        payload = (json.dumps(request) + "\r\n").encode("utf-8")
        try:
            self.sock.sendall(payload)
        except OSError as exc:
            raise QmpError(f"QMP send failed: {exc}") from exc
        deadline = time.monotonic() + self.timeout
        while True:
            obj = self._read_object(deadline)
            if "event" in obj:
                self._events.append(obj)
                continue
            if obj.get("id") != req_id:
                # A reply to a request that already timed out.  Dropping it is
                # correct; pairing it with this command would not be.
                continue
            if "error" in obj:
                err = obj["error"]
                raise QmpError(f"{cmd}: {err.get('desc', err)}", err)
            return obj.get("return")

    # -- events ------------------------------------------------------------

    def events(self, timeout: float = 0.0) -> list[dict[str, Any]]:
        """Drain queued asynchronous events, optionally waiting for more.

        `timeout=0` never touches the socket beyond what is already buffered,
        so a caller can poll this in a loop without adding latency.
        """
        deadline = time.monotonic() + timeout
        while True:
            try:
                obj = self._read_object(deadline, block=timeout > 0)
            except (QmpError, TimeoutError):
                break
            if obj is None:
                break
            if "event" in obj:
                self._events.append(obj)
            if timeout <= 0:
                continue
            break
        out = self._events
        self._events = []
        return out

    # -- framing -----------------------------------------------------------

    def _read_object(self, deadline: float, block: bool = True) -> dict[str, Any]:
        """Read one newline-delimited JSON object."""
        if self.sock is None:
            raise QmpError("not connected")
        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                line = bytes(self._buf[:nl])
                del self._buf[:nl + 1]
                line = line.strip()
                if not line:
                    continue
                try:
                    return json.loads(line.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    raise QmpError(f"unparseable QMP line {line[:120]!r}") from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not block:
                raise QmpError("QMP read timed out")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65536)
            except (TimeoutError, socket.timeout) as exc:
                raise QmpError("QMP read timed out") from exc
            except OSError as exc:
                raise QmpError(f"QMP read failed: {exc}") from exc
            if not chunk:
                raise QmpError("QMP monitor closed the connection")
            self._buf.extend(chunk)

    # -- the handful of commands the workshop actually uses -----------------

    def status(self) -> dict[str, Any]:
        """`query-status`: `{"status": "paused"|"running", "running": bool, ...}`."""
        return dict(self.execute("query-status"))

    def cpus(self) -> list[dict[str, Any]]:
        """`query-cpus-fast`: one entry per vCPU, with its thread id."""
        return list(self.execute("query-cpus-fast"))

    def quit(self) -> None:
        """Ask QEMU to exit.  The reply may never arrive — that is success."""
        try:
            self.execute("quit")
        except QmpError:
            pass
