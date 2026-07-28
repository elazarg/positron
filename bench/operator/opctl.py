"""opctl — the event→invocation trigger for a live operator agent.

An agent driven through this harness's Bash tool issues one independent subprocess
per call; there is no standing connection between them. `./mx mcp` and `./mx
console` both assume the opposite — a single process holding the rig open for the
whole session — so neither is directly usable by an agent whose only handle on the
world is "run a shell command and read its output."

This is the bridge. `opctl.py serve` boots the machine once and holds it open behind
a Unix socket; `opctl.py send <command>` is a one-shot client an agent can call from
an ordinary Bash tool call, as many times as it likes, each one a full round trip to
the same live machine. The command syntax is exactly the console's — `peek 0x1000
16`, `poke 0x80000000 deadbeef`, `run 1 0x80200000 priv=S` — because it is the same
`harness.cli.Repl` dispatching it; nothing here reimplements a verb.

**What "trigger" means at this stage.** The mechanism is synchronous and
agent-initiated: the agent decides when to look, sends one command, gets one answer.
There is no reactive half — nothing wakes the agent when the *machine* produces an
event (a trap, a watchdog tick) between the agent's own calls. `opctl.py send
events <timeout>` (the console's own `events` verb) lets the agent poll for what
arrived since it last asked, which is sufficient for a cold bring-up task where
nothing needs the machine's attention while the agent is thinking. It is not sufficient for M3's autonomous-heal loop, where a fault has to
summon the operator rather than wait to be asked — that needs a real wake trigger
(a webhook, a blocking read with a timeout the orchestrator waits on, or handing the
agent a long-lived process instead of one-shot calls) and is out of scope here. Said
plainly rather than left implicit, per this project's own standard.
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
            conn.sendall((out or "").encode("utf-8", errors="replace") + SENTINEL)
        finally:
            conn.close()

    try:
        srv.settimeout(0.5)
        while not stop.is_set():
            try:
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
    deadline = time.monotonic() + args.timeout
    last_err = None
    while time.monotonic() < deadline:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(args.timeout)
            s.connect(args.socket)
            s.sendall(command.encode("utf-8") + b"\n")
            buf = b""
            while not buf.endswith(SENTINEL):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
            s.close()
            text = buf[: -len(SENTINEL)].decode("utf-8", errors="replace")
            print(text)
            return 0
        except (ConnectionRefusedError, FileNotFoundError, OSError) as exc:
            last_err = exc
            time.sleep(0.1)
    print(f"opctl: could not reach {args.socket}: {last_err}", file=sys.stderr)
    return 1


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
