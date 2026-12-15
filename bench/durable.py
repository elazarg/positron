"""Crash a test supervisor mid-command and exercise the owner's reserved capacity."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import select
import signal
import subprocess
import sys
import time

from harness.history import parse
from harness.worlds.unix import durable

CLI = [sys.executable, "-m", "harness.worlds.unix"]


def wait_for(root, process, epoch):
    deadline = time.monotonic()+15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Supervisor stopped during boot")
        descriptor = root/"current.json"
        if descriptor.exists():
            value = parse(descriptor.read_text())
            if value["epoch"] == epoch:
                return value
        time.sleep(.02)
    raise TimeoutError("Timed out awaiting boot")


def command(*args, status=0):
    result = subprocess.run(CLI+list(args), stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=15)
    if result.returncode != status:
        raise RuntimeError(f"Unexpected status {result.returncode}. {result.stderr}")
    return result.stdout.splitlines()


def start(*args):
    return subprocess.Popen(CLI+list(args), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True)


def line(process):
    if not select.select([process.stdout], [], [], 15)[0] or process.stdout.readline() != "ready\n":
        raise RuntimeError("Guest failed to signal readiness")


def signal_worker(watcher, pid, sig):
    """Signal only the child of this experiment, through a pinned process handle."""
    handle = os.pidfd_open(pid)
    try:
        children = Path(f"/proc/{watcher.pid}/task/{watcher.pid}/children").read_text().split()
        if str(pid) not in children:
            raise RuntimeError("Unexpected supervisor process")
        signal.pidfd_send_signal(handle, sig)
    finally:
        os.close(handle)


def cleanup(process):
    if process.poll() is None:
        process.kill()
    process.communicate(timeout=10)


def run(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    root, spare = directory/"machine", directory/"spare"
    marker = secrets.token_hex(16)
    watcher = start("--durable", "--watch", "--workdir", str(root))
    active = branch = None
    try:
        first = wait_for(root, watcher, 1)
        script = (f"echo {marker} >> once; ln once alias; mkdir folder; mv once folder/moved; "
                  "ln -s folder/moved pointer; echo scratch >/tmp/transient; echo ready; "
                  "sleep 60; echo repeated >> alias")
        active = start("--attach", str(root), "--command", script)
        line(active)
        start_ns = time.monotonic_ns()
        signal_worker(watcher, first["supervisor"], signal.SIGKILL)
        lost = active.wait(timeout=10)
        active.communicate()
        second = wait_for(root, watcher, 2)
        ready_ns = time.monotonic_ns()
        answer = command("--attach", str(root), "--expect-machine", first["machine"],
                         "--command", "test ! -e /tmp/transient && cat pointer; echo resumed >> alias; cat folder/moved")
        controlled_ns = time.monotonic_ns()
        command("--attach", str(root), "--expect-world", first["world"], "--command", "false", status=125)
        command("--recover", str(root), status=125)
        command("--backup", str(root), "--workdir", str(spare))
        active = start("--attach", str(root), "--command",
                       "for n in $(seq 1 18); do sleep 45 & done; echo ready; wait")
        line(active)
        rescue = command("--rescue", str(root), "--command", "cat pointer; echo original >> alias")
        if active.poll() is not None:
            raise RuntimeError("Load ended before rescue")
        cleanup(active)
        deadline = time.monotonic()+12
        while time.monotonic() < deadline:
            events = (root/"boot-000002/history.jsonl").read_text().splitlines()
            if sum('"kind":"disconnect"' in e for e in events) == 3:
                break
            time.sleep(.03)
        command("--stop", str(root))
        if watcher.wait(timeout=12):
            raise RuntimeError("Unexpected supervisor result")
        branch = start("--recover", str(spare))
        fork = wait_for(spare, branch, 1)
        copy = command("--attach", str(spare), "--command", "cat folder/moved")
        command("--stop", str(spare))
        if branch.wait(timeout=12):
            raise RuntimeError("Unexpected branch result")
        result = dict(marker=marker, lost_status=lost, machine=first["machine"],
                      worlds=[first["world"], second["world"]], branch=fork["machine"],
                      recovered=answer, rescue=rescue, copy=copy, start_ns=start_ns,
                      ready_ns=ready_ns, controlled_ns=controlled_ns)
        (directory/"client.json").write_text(json.dumps(result, indent=2)+"\n")
    finally:
        if active:
            cleanup(active)
        if branch:
            cleanup(branch)
        if watcher.poll() is None:
            # Isolated process group created by start(), never the caller's.
            try:
                os.killpg(watcher.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        cleanup(watcher)


def verify(directory):
    original = durable.inspect(directory/"machine")
    branch = durable.inspect(directory/"spare")
    client = parse((directory/"client.json").read_text())
    first, second = original["boots"]
    marker = client["marker"]
    if (first["access"] != "unclosed" or second["access"] != "met"
            or first["world"] == second["world"] or [first["world"], second["world"]] != client["worlds"]
            or original["machine"] != client["machine"] or branch["machine"] != client["branch"]
            or branch["machine"] == original["machine"] or branch["boots"][0]["access"] != "met"
            or branch["source"]["machine"] != original["machine"]
            or branch["source"]["revision"] >= original["revision"] or client["lost_status"] != 125
            or client["recovered"] != [marker, marker, "resumed"] or client["rescue"] != [marker, "resumed"]
            or client["copy"] != [marker, "resumed"]):
        raise ValueError("Crash recovery or branch isolation failed")
    transcript = directory/"machine/boot-000002/transcript.jsonl"
    capacity = [parse(line)["args"] for line in transcript.read_text().splitlines()
                if "Owner capacity" in line]
    if not any(r["reserve"] and r["occupied"] == 19 for r in capacity):
        raise ValueError("No reserve use at ordinary capacity")
    if not 0 < client["start_ns"] < client["ready_ns"] < client["controlled_ns"]:
        raise ValueError("Invalid recovery interval")
    return dict(machine=original["machine"], interrupted=first["world"], recovered=second["world"],
                recovered_revision=second["start"], latest_revision=original["revision"],
                branch_revision=branch["revision"], ordinary_tasks=19,
                ready_ms=round((client["ready_ns"]-client["start_ns"])/1e6, 3),
                command_ms=round((client["controlled_ns"]-client["start_ns"])/1e6, 3))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--workdir", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.workdir:
        run(args.workdir)
    print(json.dumps(verify(args.workdir or args.verify), indent=2))
