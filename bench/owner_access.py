"""Test owner access and open file lifetime using separate terminal clients."""
import argparse
import json
from pathlib import Path
import secrets
import select
import subprocess
import sys

from harness.history import parse
from harness.worlds.unix.access import identifier, verify
from harness.worlds.unix.machine import ROOT


CLI = [sys.executable, "-m", "harness.worlds.unix"]
CONTRACT = ROOT / "contracts/owner-access.json"


def line(process):
    if not select.select([process.stdout], [], [], 12)[0]:
        raise TimeoutError("No progress from owner console")
    return process.stdout.readline().strip()


def end(process):
    if process.poll() is None:
        process.kill()
    process.communicate(timeout=10)


def run(directory, budget):
    server = subprocess.Popen(CLI+["--contract", str(CONTRACT), "--workdir", str(directory),
                                   "--harts", "1", "--access-ms", str(budget)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    try:
        if not line(server).startswith("World "):
            raise RuntimeError("World failed to start")
        world = parse((directory/"owner.json").read_text())["world"]
        client = CLI+["--attach", str(directory), "--expect-world", world, "--command"]

        def command(script):
            return subprocess.run(client+[script], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  text=True, timeout=12, check=True).stdout.splitlines()

        marker = secrets.token_hex(16)
        if budget == 1:
            responses = dict(late=command("echo recovered"))
        else:
            # Keep an open description across operations by a different shell.
            script = (f"echo {marker} > before; exec 3<before; echo ready; "
                      "while ! test -e proceed; do sleep 0.02; done; cat <&3")
            reader = subprocess.Popen(client+[script], stdout=subprocess.PIPE, text=True)
            try:
                if line(reader) != "ready":
                    raise RuntimeError("Could not acquire file description")
                moved = command("mv before after && cat after && rm after && "
                                "echo replacement > after && touch proceed")
                previous, _ = reader.communicate(timeout=10)
                if reader.returncode:
                    raise RuntimeError("Reader failed")
            finally:
                end(reader)
            # Deliberately leave a full client pipe and terminate its receiver.
            slow = subprocess.Popen(client+["yes blocked"], stdout=subprocess.PIPE, text=True)
            try:
                if line(slow) != "blocked":
                    raise RuntimeError("No output to stall")
                during = command("test ! -e before && cat after")
                if slow.poll() is not None:
                    raise RuntimeError("Writer exited before the concurrent read")
            finally:
                end(slow)
            fresh = command("cat after; id -u; id -g; cat /proc/sys/kernel/random/boot_id")
            responses = dict(marker=marker, moved=moved, previous=previous.splitlines(),
                             during=during, fresh=fresh)
        subprocess.run(CLI+["--stop", str(directory), "--expect-world", world], check=True, timeout=10)
        if server.wait(timeout=10) != (125 if budget == 1 else 0):
            raise RuntimeError("Unexpected supervisor status")
        (directory/"client.json").write_text(json.dumps(responses, indent=2)+"\n")
    finally:
        end(server)


def check(directory, budget):
    result = verify(directory, parse(CONTRACT.read_text()))
    events = [parse(line) for line in (directory/"history.jsonl").read_text().splitlines()]
    replies = parse((directory/"client.json").read_text())
    if budget == 1:
        expected = dict(late=["recovered"])
        target, count = "violated", 1
        if [f["rule"] for f in result["history"]["violations"]] != ["missed access budget"]:
            raise ValueError("Expected one missed deadline")
    else:
        marker = replies["marker"]
        if not identifier(marker):
            raise ValueError("Invalid file marker")
        expected = dict(marker=marker, moved=[marker], previous=[marker],
                        during=["replacement"], fresh=["replacement", "1000", "1000", events[0]["world"]])
        target, count = "met", 5
        if not any(e["kind"] == "disconnect" and e["status"] == -1 for e in events):
            raise ValueError("Missing abrupt disconnect")
    if (events[0]["budget_ms"] != budget or replies != expected or result["status"] != target
            or result["requests"] != count or result["confirmed"] != count):
        raise ValueError("Access outcome or observed file contents differ")
    if any(tally != dict(held=count, failed=0, unknown=0) for tally in result.get("terms", {}).values()):
        raise ValueError("A control term was unmeasured or did not hold")
    starts = {e["request"]: e["started_ns"] for e in events if e["kind"] == "owner_request"}
    timing = [dict(receiver_ms=round((e["client_ns"]-starts[e["request"]])/1e6, 3),
                   confirmed_ms=round((e["confirmed_ns"]-starts[e["request"]])/1e6, 3))
              for e in events if e["kind"] == "control"]
    # Recordings from before the terms were measured carry no tally.
    return dict(budget_ms=budget, status=target, observations=timing,
                terms=result.get("terms", "stated as constants, not measured"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--workdir", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    results = {}
    for case, budget in (("parallel", 2000), ("late", 1)):
        directory = (args.verify or args.workdir)/case
        if args.workdir:
            run(directory, budget)
        results[case] = check(directory, budget)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
