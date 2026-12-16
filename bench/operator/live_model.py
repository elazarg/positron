"""Drive a development E0 or E3 trial through the bounded worker adapter."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import select
import socket
import sys
import tempfile
import threading

from bench.operator import e0_protocol


def forward(endpoint: str) -> int:
    """The adapter subprocess sees a projection and a single decision."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(14)
        sock.connect(endpoint)
        sock.sendall(sys.stdin.buffer.read() + b"\n")
        with sock.makefile("rb") as stream:
            reply = stream.readline(e0_protocol.MAX_LINE + 1)
        if not reply.endswith(b"\n") or len(reply) > e0_protocol.MAX_LINE:
            return 1
        sys.stdout.buffer.write(reply)
    return 0


def present(sock: socket.socket, source, sink) -> None:
    """One line per turn. The tag rejects input intended for an expired turn."""
    with sock.makefile("rb") as stream:
        raw = stream.readline(262144)
    if not raw.endswith(b"\n"):
        return
    tag = hashlib.sha256(raw[:-1]).hexdigest()[:8]
    projection = json.loads(raw)
    print(json.dumps(projection, separators=(",", ":")), file=sink)
    print(f"Reply with {tag} and one operation", file=sink, flush=True)
    while True:
        ready, _, _ = select.select([source, sock], [], [], 14)
        if sock in ready or source not in ready:
            return
        line = source.readline(e0_protocol.MAX_LINE + 10)
        if not line or not line.endswith("\n"):
            return
        received, _, body = line.partition(" ")
        if received == tag:
            payload = body.encode()
            if len(payload) <= e0_protocol.MAX_LINE:
                sock.sendall(payload)
            return
        print("Expired or incorrect tag", file=sink, flush=True)


def serve(listener: socket.socket, stop: threading.Event) -> None:
    while not stop.is_set():
        if not select.select([listener], [], [], 0.2)[0]:
            continue
        peer, _ = listener.accept()
        with peer:
            peer.settimeout(14)
            try:
                present(peer, sys.stdin, sys.stdout)
            except (OSError, ValueError):
                continue


def run(track: str, case: str, workdir: Path, label: str) -> int:
    from bench import operator_e0 as e0, operator_e3 as e3

    if track == "e0":
        if case not in ("healthy-control", "inherited-intrusive"):
            raise ValueError("Choose healthy-control or inherited-intrusive")
    else:
        incident = next((row for row in e3.load_incidents()["incidents"]
                         if row["name"] == case and not row["held_out"]), None)
        if incident is None:
            raise ValueError("Choose a development incident")

    with tempfile.TemporaryDirectory(prefix="positron-turn-") as temp, socket.socket(
            socket.AF_UNIX) as listener:
        endpoint = str(Path(temp) / "worker")
        listener.bind(endpoint)
        listener.listen(1)
        stop = threading.Event()
        thread = threading.Thread(target=serve, args=(listener, stop), daemon=True)
        thread.start()
        name = "mediated"
        profile = {"name": name, "policy": "adapter", "operator_label": label,
                   "command": ["python3", "-m", "bench.operator.live_model", "forward", endpoint],
                   "adapter_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   "command_timeout_s": 15, "decision_timeout_s": 30}
        e0.RUNTIME_PROFILES[name] = profile
        try:
            if track == "e0":
                result = e0.run_case(case, workdir, worker=name)
                print(e0.describe(result))
                return 0 if result["ok"] else 1
            result = e3.run_trial(incident, name, workdir, worker=name)
            print(e3.describe(result))
            return 0 if result["valid"] and set(result["verdicts"].values()) == {"pass"} else 1
        finally:
            del e0.RUNTIME_PROFILES[name]
            stop.set()
            thread.join(timeout=0.5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="track", required=True)
    relay = commands.add_parser("forward", help="internal adapter subprocess")
    relay.add_argument("endpoint")
    for name in ("e0", "e3"):
        cmd = commands.add_parser(name)
        cmd.add_argument("case")
        cmd.add_argument("workdir", type=Path)
        cmd.add_argument("--label", required=True, help="self-reported operator identity")
    args = parser.parse_args(argv)
    if args.track == "forward":
        return forward(args.endpoint)
    return run(args.track, args.case, args.workdir, args.label)


if __name__ == "__main__":
    raise SystemExit(main())
