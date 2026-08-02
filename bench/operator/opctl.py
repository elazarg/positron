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
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

SENTINEL = b"\n<<<OPCTL-END>>>\n"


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
                raise OSError(
                    "command delivery/reply is uncertain; not retried"
                ) from exc
            if not buf.endswith(SENTINEL):
                raise OSError(
                    "command delivery/reply is uncertain: response lacked sentinel"
                )
            return buf[: -len(SENTINEL)].decode("utf-8", errors="replace")
    raise OSError(f"could not reach {socket_path}: {last_err}")


def cmd_serve(args: argparse.Namespace) -> int:
    from harness.cli import Repl, Session

    session = Session(args.backend, workdir=args.workdir, kernel=args.kernel)
    session.rig.hello()
    repl = Repl(session)
    print(f"opctl: machine up ({session.raw.name}), transcript at {session.path}",
          flush=True)

    if os.path.exists(args.socket):
        os.unlink(args.socket)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(args.socket)
    srv.listen(4)
    print(f"opctl: listening on {args.socket}", flush=True)

    stop = threading.Event()

    def handle(conn: socket.socket) -> None:
        from harness.verbs.api import VerbError

        try:
            conn.settimeout(30.0)
            buf = b""
            while b"\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf += chunk
            line = buf.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
            if line == "__shutdown__":
                conn.sendall(b"ok" + SENTINEL)
                stop.set()
                return
            import shlex

            try:
                argv = shlex.split(line)
                out = repl.dispatch(argv) if argv else ""
            except VerbError as exc:
                # Same formatting `Repl.run` uses, so a refusal reads identically
                # whether the agent is at an interactive console or here.
                out = f"REFUSED ({exc.reason.name.lower()}): {exc}"
            except Exception as exc:  # noqa: BLE001 - report, never crash the daemon
                out = f"{type(exc).__name__}: {exc}"
            try:
                conn.sendall(
                    (out or "").encode("utf-8", errors="replace") + SENTINEL
                )
            except OSError:
                # The command may already have changed the machine. A vanished
                # client must not also tear down the daemon and its live world.
                pass
        finally:
            conn.close()

    try:
        srv.settimeout(0.5)
        while not stop.is_set():
            try:
                # The machine must remain live while no agent process exists or a
                # local model is thinking.  Events collected by this helper are
                # preserved, so the connection that arrives because of a trap can
                # still receive that trap through `events`.
                with session.raw.keepalive_while_idle():
                    conn, _ = srv.accept()
            except socket.timeout:
                continue
            handle(conn)
    finally:
        session.close()
        srv.close()
        if os.path.exists(args.socket):
            os.unlink(args.socket)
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
