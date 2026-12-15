"""Explain physical memory handoffs and operate the live exchange from a terminal."""
from __future__ import annotations

import json
import secrets
import select
import shlex
import socket
import sys
import time
from contextlib import contextmanager

from bench.control_loop import machine, read
from bench.exchange import (Exchange, LANES, SEARCH, STREAM, layouts, save, tangled)
from bench.exchange_trials import adapt, observe, plan

GOAL = ("One worker produces 16 KiB frames. The next rewrites each frame in place.\n"
        "Some layouts need a spare copy to avoid overwriting data too soon.\n"
        "The goal is to give that buffer to another job without corrupting a frame.")
HELP = """  status or Enter    Check the counter and who owns the spare buffer
  watch              Measure half a second with no controller commands
  plan               Try changing the order of writes to avoid a full copy
  reclaim            Give the buffer away if every layout fits
  replace            Test and switch to the built-in 256-byte scratch worker
  tune               Measure two stack placements for the replacement
  auto               Let the local controller solve the current case
  show               Print the input pairs for each layout
  say TEXT           Publish a message to the dashboard and recording
  new easy           Start a fresh machine that can give up the buffer now
  new mixed          Start a fresh machine that can benefit from planning
  new tangled        Start a fresh machine with shuffled dependencies
  quit               Verify the final frame and stop
  install ELF or replace ELF    Load a trusted custom guest program"""


def message(event, data):
    if event in ("initial", "planned"):
        prefix = "At launch" if event == "initial" else "After planning"
        n = data["count"]
        needed = n - data["certified"].bit_count()
        return f"{prefix}, {needed} of {n} layouts need a full copy."
    if event == "testing":
        return "Checking a replacement on separate data while the original keeps running..."
    if event == "replaced":
        start, end = data["shadow_window"]
        return (f"Verified {end-start:,} frames during testing. Switched workers after frame "
                f"{data['cutover']:,}.\nHardware blocked the old worker’s test write to the stream. "
                "Another job now owns the spare 16 KiB.")
    if event == "reclaimed":
        return "Hardware blocked a test write by the former owner. Another job now owns the spare 16 KiB."
    if event == "tuned":
        rates = {int(k): v for k, v in data["medians"].items()}
        label = "separate pages" if data["selected"] == 8192 else "one page"
        return (f"Code and stack on one page ran at {rates[4096]:,.0f} frames/s, "
                f"on separate pages at {rates[8192]:,.0f} frames/s. Kept {label}.")
    if event == "quiet":
        def delta(key):
            a, b = data[key]
            return b - a
        result = f"Verified {delta('stream'):,} more frames"
        if delta("tenant"):
            result += f" while the other job rewrote the buffer {delta('tenant'):,} times"
        return result + f". The controller sent {delta('sequence')} commands between readings."
    if event == "final":
        suffix = (f" including {data['replacement_frames']:,} by the replacement"
                  if "replacement_frames" in data else "")
        return f"Verified {data['verified']:,} frames{suffix} with {data['error']} mismatches."
    raise ValueError(event)


def say(event, data):
    print(message(event, data), flush=True)


def status(state, released, passes=None):
    n = state["count"]
    if "replacement_frames" in state:
        result = f"{state['replacement_frames']:,} handled by the replacement"
    else:
        result = f"{state['certified'].bit_count()}/{n} layouts fit in place"
    owner = "second job" if released else "stream worker"
    extra = f" ({passes:,} rewrites)" if passes is not None else ""
    return f"{state['verified']:,} frames verified. {result}. The {owner} owns the spare buffer{extra}."


def explain(directory):
    """Read existing artifacts without starting QEMU or modifying a run."""
    path = directory / "verdict.json"
    print(f"Recorded run in {directory}")
    if path.exists():
        report = json.loads(path.read_text())
        if "runs" in report:
            for name, count in report["runs"].items():
                print(f"{name} verified {count:,} frames.")
            return
        print(GOAL)
        if "initial" in report:
            say("initial", report["initial"])
            if "planner_sha256" in report:
                say("planned", report["after_search"])
        if "replacement" in report:
            say("replaced", report["replacement"])
            say("tuned", report["placement"])
        elif "revocation" in report:
            say("reclaimed", report["revocation"])
        if "quiet" in report:
            say("quiet", report["quiet"])
        say("final", report["final"])
        return
    history = json.loads((directory / "history.json").read_text())
    for item in history:
        if item["action"] in ("replaced", "tuned", "reclaimed"):
            say(item["action"], item)
    final = directory / "final.json"
    if final.exists():
        say("final", json.loads(final.read_text()))
    else:
        print(f"Last observation was {history[-1]['action']} at "
              f"{history[-1]['state']['verified']:,} verified frames. No final check was recorded.")


class Console:
    def __init__(self, world, transcript, directory):
        self.x, self.log, self.directory = world, transcript, directory
        self.start = time.monotonic()
        self.history = []
        self.planned = False

    def record(self, action, **fields):
        state = self.x.status()
        item = dict(action=action, elapsed=round(time.monotonic() - self.start, 6),
                    state=state, **fields)
        details = {"action": action, "verified": state["verified"]}
        if action in ("replaced", "tuned", "reclaimed"):
            details["message"] = message(action, fields)
        elif action == "installed":
            details["message"] = message("planned", state)
        elif action == "refused":
            details["message"] = fields["reason"]
        elif action == "watch":
            details["message"] = message("quiet", fields["quiet"])
        elif action == "before replacement":
            details["message"] = message("testing", None)
        self.log.note("exchange observation", **details)
        self.history.append(item)
        save(self.directory / "history.json", self.history)
        return state

    def hint(self, state):
        if self.x.reclaimed:
            return "Try 'watch' to see both jobs run, 'new mixed' for another trial, or 'quit'."
        if state["certified"] == self.x.all_planned:
            return "All layouts fit. Type 'reclaim' to give away the buffer, then 'watch'."
        if self.planned:
            return "Still copying. Type 'replace' to try another worker, then 'watch' or 'tune'."
        return "Type 'plan' to try a new write order, or 'auto' to run the whole experiment."

    def command(self, parts, output):
        x = self.x
        try:
            match parts:
                case ["help"] | ["?"]:
                    output(HELP)
                    return
                case ["say", *words] if words:
                    self.log.note(" ".join(words)[:1000], source="operator")
                    output("Message recorded.")
                    return
                case ["show"]:
                    output(json.dumps(x.graphs))
                    return
                case [] | ["status"]:
                    pass
                case ["watch"]:
                    stats = observe(x, self.log, .5)
                    self.record("watch", quiet=stats)
                    output(message("quiet", stats))
                case ["install", _] | ["plan"]:
                    self.record("before install")
                    sha = plan(x, parts[1] if len(parts) == 2 else SEARCH)
                    self.planned = True
                    output(message("planned", self.record("installed", planner_sha256=sha)))
                case ["replace", _] | ["replace"]:
                    self.record("before replacement")
                    output(message("testing", None))
                    result = x.replace(parts[1] if len(parts) == 2 else LANES)
                    self.record("replaced", **result)
                    output(message("replaced", result))
                case ["tune"]:
                    result = x.tune()
                    self.record("tuned", **result)
                    output(message("tuned", result))
                case ["reclaim"]:
                    result = x.reclaim()
                    self.record("reclaimed", fault=result)
                    output(message("reclaimed", result))
                case ["auto"] if not x.reclaimed:
                    result = {}
                    def emit(event, data):
                        if event == "planned":
                            self.planned = True
                            self.record("installed", planner_sha256=result["planner_sha256"])
                        elif event in ("replaced", "tuned"):
                            self.record(event, **data)
                        elif event == "reclaimed":
                            self.record(event, fault=data)
                        if event != "initial":
                            output(message(event, data))
                    adapt(x, result, emit)
                    output(message("quiet", observe(x, self.log, .5)))
                case ["auto"]:
                    output("The spare buffer is already in use by the second job.")
                case _:
                    raise ValueError("Unknown command. Type 'help' for available commands.")
        except (ValueError, OSError) as error:
            self.record("refused", reason=str(error))
            output(f"Cannot do that yet. {error}")
        passes = read(x.rig, x.progress, 1)[0] if x.reclaimed else None
        state = self.record("status", tenant_passes=passes)
        output(status(state, x.reclaimed, passes))
        output(self.hint(state))


@contextmanager
def endpoint(directory):
    path = directory / "control.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        listener.bind(str(path))
        try:
            path.chmod(0o600)
            listener.listen(2)
            yield listener
        finally:
            path.unlink(missing_ok=True)


def send(directory, parts):
    """Send one command from a second terminal, including a new active chat turn."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.settimeout(30)
        try:
            sock.connect(str(directory / "control.sock"))
        except (FileNotFoundError, ConnectionRefusedError):
            raise ValueError(f"No live console in {directory}. Use the directory printed at startup.") from None
        sock.sendall(shlex.join(parts or ["status"]).encode())
        reply = sock.recv(65536)
        if not reply:
            raise ValueError("live console closed before replying")
        print(reply.decode())


def interact(console, listener):
    world = console.x
    world.wait(lambda r: r["verified"] >= 64)
    state = console.record("boot")
    print(status(state, False))
    print(console.hint(state))
    print("Type 'help' for commands. 'quit' saves the final check.")
    while True:
        print("exchange> ", end="", flush=True)
        while True:
            ready, _, _ = select.select([listener, sys.stdin], [], [], 2)
            if ready:
                break
            # Sample on the existing live-only liveness tick. Reading the
            # transcript from a browser never sends a port command.
            world.status()
            if world.reclaimed:
                read(world.rig, world.progress, 1)
        if listener in ready:
            with listener.accept()[0] as client:
                client.settimeout(1)
                try:
                    parts = shlex.split(client.recv(8192).decode())
                    print(f"\nSecond terminal requested {shlex.join(parts)}")
                    replies = []
                    console.command(parts, replies.append)
                    reply = "\n".join(replies)
                    print(reply, flush=True)
                    client.sendall(reply.encode())
                except (OSError, ValueError) as error:
                    print(f"Control connection closed. {error}", flush=True)
            continue
        line = sys.stdin.readline()
        if not line:
            return None
        try:
            parts = shlex.split(line)
        except ValueError as error:
            print(error)
            continue
        if parts == ["quit"]:
            return None
        if len(parts) == 2 and parts[0] == "new" and parts[1] in ("easy", "mixed", "tangled"):
            return parts[1]
        console.command(parts, lambda text: print(text, flush=True))


def live(directory, seed, graphs, begin):
    print(GOAL)
    print("You are in control. 'auto' uses local code. No AI is listening.")
    print("To join from a second terminal, run")
    print(f"  ./positron bench exchange --send {shlex.quote(str(directory))} status", flush=True)
    with endpoint(directory) as listener:
        trial = directory
        while True:
            with machine(trial / "machine") as (rig, transcript):
                world = Exchange(rig, seed, graphs)
                world.boot()
                addr = world.hello.dtb_addr
                if addr:
                    head = rig.peek(addr, 8)
                    size = int.from_bytes(head[4:], "big")
                    if head[:4] == bytes.fromhex("d00dfeed") and 8 < size <= 65536:
                        rig.peek_chunked(addr, size)
                case = interact(Console(world, transcript, trial), listener)
                final = world.finish()
                if world.reclaimed:
                    final["tenant_passes"] = read(rig, world.progress, 1)[0]
                save(trial / "final.json", final)
                say("final", final)
            if not case:
                return
            seed = secrets.randbits(64)
            graphs = tangled(seed) if case == "tangled" else layouts(seed)
            if case == "easy":
                graphs = graphs[:2]
            trial = begin(directory / "trial", seed, graphs)
            print(f"Starting a fresh {case} machine in {trial}", flush=True)
