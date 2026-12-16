"""opctl — the event→invocation trigger for a live operator agent.

An agent driven through this harness's Bash tool issues one independent subprocess
per call; there is no standing connection between them. `./positron mcp` and
`./positron console` both assume the opposite — a single process holding the rig
open for the whole session — so neither is directly usable by an agent whose only
handle on the world is "run a shell command and read its output."

This is the bridge. `opctl.py serve` boots the machine once and holds it open
behind a Unix socket; `opctl.py send <command>` is a one-shot client an agent
can call as many times as it likes, each one a full round trip to the same live
machine. The command syntax is exactly the console's — `peek 0x1000 16`, `poke
0x80000000 deadbeef`, `run 1 0x80200000 priv=S` — because it is the same
`harness.cli.Repl` dispatching it; nothing here reimplements a verb.

The bridge itself remains synchronous, but the console's blocking `watch`
composition is a real event trigger: a worker can wait for a trap and only then
invoke its adaptive policy. The daemon independently sustains gate liveness
while no worker exists or a model is thinking, and retains semantic events
collected during that interval. Process supervision—deciding when to create or
replace an agent worker—remains above this deliberately small transport.

Two things keep a client from taking the daemon away from its owner:

* the socket is created owner-only and every connection's peer credentials are
  checked, so only the launching user reaches the machine through it;
* every command has a wall-clock budget (`--command-budget`). A `watch` or
  `events` wait that is not finite or exceeds the budget is refused before it
  is dispatched. Any other command that overruns is cut off: the client is told
  so, the cut-off is written to the transcript as a note, and later commands
  are refused as busy until the overrunning one returns. `__shutdown__` is
  always served, so a stuck command cannot stop the session being closed.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import shlex
import socket
import stat
import struct
import sys
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

SENTINEL = b"\n<<<OPCTL-END>>>\n"

#: Default wall-clock budget for one command, in seconds. `build` and `launch`
#: are the slow ones; a session that needs longer says so with --command-budget.
DEFAULT_COMMAND_BUDGET = 120.0
#: How long a connected client may take to deliver its one command line.
REQUEST_TIMEOUT = 5.0
#: The console's own defaults for a wait with no explicit timeout.
_DEFAULT_WAIT = {"watch": 10.0, "events": 1.0}


class DeliveryUncertain(OSError):
    """The command may have reached the machine but no complete reply came back."""

    def __init__(self, message: str, *, timed_out: bool = False):
        super().__init__(message)
        self.timed_out = timed_out


def send_command(socket_path: str, command: str, timeout: float = 15.0) -> str:
    """Send one POSITRON shell command to a persistent operator daemon."""

    deadline = time.monotonic() + timeout
    last_err: OSError | None = None
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(max(0.1, deadline - time.monotonic()))
            try:
                client.connect(socket_path)
            except (ConnectionRefusedError, FileNotFoundError) as exc:
                last_err = exc
                time.sleep(0.1)
                continue

            # Once delivery starts, retrying here could execute a mutating
            # command twice. A broken reply is an explicitly uncertain outcome
            # for the durable agent journal to reconcile, never a reconnect.
            try:
                client.sendall(command.encode("utf-8") + b"\n")
                buf = b""
                while not buf.endswith(SENTINEL):
                    chunk = client.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            except OSError as exc:
                raise DeliveryUncertain(
                    "command delivery/reply is uncertain; not retried",
                    timed_out=isinstance(exc, TimeoutError),
                ) from exc
            if not buf.endswith(SENTINEL):
                raise DeliveryUncertain(
                    "command delivery/reply is uncertain: response lacked sentinel"
                )
            return buf[: -len(SENTINEL)].decode("utf-8", errors="replace")
    raise OSError(f"could not reach {socket_path}: {last_err}")


def peer_allowed(conn: socket.socket) -> bool:
    """Only the user who launched the daemon may drive its machine."""

    try:
        _pid, uid, _gid = struct.unpack(
            "3i",
            conn.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            ),
        )
    except (OSError, struct.error):
        return False
    return uid == os.geteuid()


def bind_private(path: str) -> socket.socket:
    """Bind an owner-only listening socket, whatever the caller's umask is."""

    try:
        existing = os.lstat(path)
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(existing.st_mode):
            raise FileExistsError(
                f"{path} exists and is not a socket; not replacing it"
            )
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.umask(0o177)
    try:
        srv.bind(path)
    finally:
        os.umask(previous)
    # The umask already made it 0600; say so explicitly rather than by inference.
    os.chmod(path, 0o600)
    srv.listen(4)
    return srv


def wait_error(argv: list[str], budget: float) -> str | None:
    """Why this command's requested wait cannot fit the budget, if it cannot.

    `watch` and `events` block inside the console for as long as the caller
    asked. `float("inf")` parses, so an unchecked operand holds this
    single-threaded daemon forever. Operands the console itself would reject
    are left for it to reject.
    """

    if not argv or argv[0] not in _DEFAULT_WAIT:
        return None
    wait = _DEFAULT_WAIT[argv[0]]
    for option in argv[1:]:
        key, sep, value = option.partition("=")
        if argv[0] == "watch" and sep and key != "timeout":
            continue
        try:
            wait = float(value if sep else option)
        except ValueError:
            return None
    if not math.isfinite(wait) or wait < 0:
        return f"a wait of {wait} s is not a finite, non-negative duration"
    if wait > budget:
        return f"a wait of {wait:g} s exceeds the {budget:g} s command budget"
    return None


def serve(
    session, repl, socket_path: str, *, command_budget: float = DEFAULT_COMMAND_BUDGET
) -> None:
    """Dispatch one console command per connection until told to shut down."""

    from harness.verbs.api import VerbError

    if not math.isfinite(command_budget) or command_budget <= 0:
        raise ValueError("the command budget must be finite, positive seconds")
    srv = bind_private(socket_path)
    print(f"opctl: listening on {socket_path}", flush=True)

    stop = threading.Event()
    # At most one command runs at a time. One that was cut off stays here until
    # its thread returns, and everything except shutdown is refused meanwhile.
    overrun: dict = {}

    def busy() -> bool:
        thread = overrun.get("thread")
        if thread is not None and not thread.is_alive():
            overrun.clear()
        return bool(overrun)

    def reply(conn: socket.socket, text: str) -> None:
        try:
            conn.sendall((text or "").encode("utf-8", errors="replace") + SENTINEL)
        except OSError:
            # The command may already have changed the machine. A vanished
            # client must not also tear down the daemon and its live world.
            pass

    def execute(argv: list[str], box: dict) -> None:
        try:
            box["out"] = repl.dispatch(argv) if argv else ""
        except VerbError as exc:
            # Same formatting `Repl.run` uses, so a refusal reads identically
            # whether the agent is at an interactive console or here.
            box["out"] = f"REFUSED ({exc.reason.name.lower()}): {exc}"
        except Exception as exc:  # noqa: BLE001 - report, never crash the daemon
            box["out"] = f"{type(exc).__name__}: {exc}"

    def handle(conn: socket.socket) -> None:
        try:
            if not peer_allowed(conn):
                print("opctl: refused a connection from another user", flush=True)
                return
            conn.settimeout(REQUEST_TIMEOUT)
            buf = b""
            while b"\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf += chunk
            line = buf.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
            if line == "__shutdown__":
                reply(conn, "ok")
                stop.set()
                return
            if busy():
                reply(
                    conn,
                    f"REFUSED (busy): {overrun['line']!r} overran its "
                    f"{command_budget:g} s budget and is still executing",
                )
                return
            try:
                argv = shlex.split(line)
            except ValueError as exc:
                reply(conn, f"ValueError: {exc}")
                return
            problem = wait_error(argv, command_budget)
            if problem is not None:
                reply(conn, f"REFUSED (budget): {problem}")
                return
            box: dict = {}
            thread = threading.Thread(target=execute, args=(argv, box), daemon=True)
            thread.start()
            thread.join(command_budget)
            if thread.is_alive():
                overrun.update(thread=thread, line=line)
                print(f"opctl: cut off {line!r} after {command_budget:g} s", flush=True)
                try:
                    session.transcript.note(
                        "operator command cut off",
                        command=line,
                        budget_s=command_budget,
                        effect="uncertain; still executing",
                    )
                except Exception as exc:  # noqa: BLE001 - the reply still matters
                    print(f"opctl: could not note the cut-off: {exc}", flush=True)
                reply(
                    conn,
                    f"CUT OFF (budget): {line!r} did not finish within "
                    f"{command_budget:g} s and is still executing; "
                    "its effect is uncertain",
                )
                return
            reply(conn, box.get("out", ""))
        except OSError as exc:
            print(f"opctl: dropped a client: {exc}", flush=True)
        finally:
            conn.close()

    try:
        srv.settimeout(0.5)
        while not stop.is_set():
            # The machine must remain live while no agent process exists or a
            # local model is thinking.  Events collected by this helper are
            # preserved, so the connection that arrives because of a trap can
            # still receive that trap through `events`.  A command that was
            # cut off is still polling the port itself; a second poller would
            # only take its events.
            idle = (
                contextlib.nullcontext()
                if busy()
                else session.raw.keepalive_while_idle()
            )
            with idle:
                # The timeout is caught inside the block on purpose. The helper
                # hands back the events it held only when the block ends
                # normally; letting this routine half-second timeout escape
                # through it discarded any trap collected meanwhile, and the
                # worker that arrived next was told "no trap".
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    conn = None
            if conn is not None:
                handle(conn)
    finally:
        srv.close()
        if os.path.exists(socket_path):
            os.unlink(socket_path)


def cmd_serve(args: argparse.Namespace) -> int:
    from harness.cli import Repl, Session

    session = Session(args.backend, workdir=args.workdir, kernel=args.kernel)
    try:
        session.rig.hello()
        repl = Repl(session)
        print(f"opctl: machine up ({session.raw.name}), transcript at {session.path}",
              flush=True)
        serve(session, repl, args.socket, command_budget=args.command_budget)
    finally:
        session.close()
        print("opctl: machine closed", flush=True)
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    command = " ".join(args.command)
    try:
        print(send_command(args.socket, command, args.timeout))
    except OSError as exc:
        print(f"opctl: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    args.command = ["__shutdown__"]
    return cmd_send(args)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)

    sp = sub.add_parser("serve", help="boot the machine and hold it open")
    sp.add_argument("--backend", default="gate")
    sp.add_argument("--kernel", required=True)
    sp.add_argument("--socket", required=True)
    sp.add_argument("--workdir", default=None)
    sp.add_argument(
        "--command-budget",
        type=float,
        default=DEFAULT_COMMAND_BUDGET,
        help="seconds one command may run before it is cut off (default %(default)s)",
    )
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("send", help="one command, one answer")
    sp.add_argument("--socket", required=True)
    sp.add_argument("--timeout", type=float, default=15.0)
    sp.add_argument("command", nargs="+")
    sp.set_defaults(func=cmd_send)

    sp = sub.add_parser("stop", help="shut the machine down")
    sp.add_argument("--socket", required=True)
    sp.add_argument("--timeout", type=float, default=5.0)
    sp.set_defaults(func=cmd_stop)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
