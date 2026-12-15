"""Exercise the reserved console with an occupied hart and no free guest blocks."""
import argparse
import json
from pathlib import Path
import time

from bench.durable import cleanup, command, line, start, wait_for
from harness.worlds.unix.durable import inspect

FILL = """for name in a b c; do
    truncate -s 33554432 /tmp/$name || exit 10
done
blocks=$(stat -f -c %f /tmp)
truncate -s $((blocks*4096)) /tmp/d || exit 11
echo ready
while :; do :; done"""
RELEASE = """stat -f -c %f /tmp
truncate -s 16384 /tmp/rejected 2>&1 && exit 12
rm /tmp/a && echo rescued > proof && cat proof || exit 13
stat -f -c %f /tmp"""


def run(root):
    server = start("--durable", "--harts", "2", "--workdir", str(root))
    busy = None
    try:
        first = wait_for(root, server, 1)
        busy = start("--attach", str(root), "--command", FILL)
        line(busy)
        before = time.monotonic_ns()
        response = command("--rescue", str(root), "--command", RELEASE)
        after = time.monotonic_ns()
        if (busy.poll() is not None or len(response) != 4 or response[0] != "0"
                or "No space left on device" not in response[1] or response[2] != "rescued"
                or int(response[3]) <= 0):
            raise RuntimeError(f"Unexpected result under guest load: {response}")
        cleanup(busy)
        busy = None
        # Check that ordinary work can resume after the busy client disconnects.
        command("--attach", str(root), "--command", "test -s proof")
        command("--stop", str(root))
        if server.wait(timeout=10):
            raise RuntimeError("First boot failed its access contract")
    finally:
        if busy:
            cleanup(busy)
        cleanup(server)
    server = start("--recover", str(root), "--expect-machine", first["machine"])
    try:
        second = wait_for(root, server, 2)
        persisted = command("--attach", str(root), "--command", "test ! -e /tmp/b && cat proof")
        command("--stop", str(root))
        if server.wait(timeout=10) or persisted != ["rescued"]:
            raise RuntimeError("Evidence of rescue did not survive reboot")
    finally:
        cleanup(server)
    result = inspect(root)
    if [b["world"] for b in result["boots"]] != [first["world"], second["world"]]:
        raise RuntimeError("Unexpected boot identities")
    return dict(machine=result["machine"], boots=result["boots"], harts=2,
                started_ns=before, finished_ns=after, command_ms=round((after-before)/1e6, 3),
                rescue=response, reopened=persisted)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().workdir), indent=2))
