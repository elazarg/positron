"""Bind a text-stats/1 process to the workspace's count operation."""

import os
import re
import signal
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from harness.workspace import Counts, StatsOffer

from . import WINDOWS

BUILD = (
    Path(sys.executable).parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parents[3] / "build"
)
OPERATOR = BUILD / ("Positron.exe" if WINDOWS else "positron")
GATE = BUILD / "cargo/riscv64imac-unknown-none-elf/release/gate"


class StatsClient:
    """One request at a time. Bound both writing the snapshot and reading the reply."""

    def __init__(self, argv, timeout=15):
        self.timeout = timeout
        self.seq = 0
        self.process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=not WINDOWS,
        )
        self.io = ThreadPoolExecutor(max_workers=1)

    def _exchange(self, packet):
        if packet:
            self.process.stdin.write(packet)
            self.process.stdin.flush()
        line = self.process.stdout.readline(256)
        if not line.endswith(b"\n"):
            raise RuntimeError("Missing or incomplete statistics reply")
        return line[:-1]

    def _line(self, packet=b""):
        exchange = self.io.submit(self._exchange, packet)
        try:
            return exchange.result(self.timeout)
        except TimeoutError:
            self._kill()
            raise TimeoutError("Statistics service timed out") from None
        except KeyboardInterrupt:
            # Unblock the pipe worker before the terminal tries to join it.
            self._kill()
            raise

    def probe(self):
        match = re.fullmatch(
            rb"text-stats/1 ([1-9][0-9]{0,9}) ([ -~]{1,80})", self._line()
        )
        if not match or int(match[1]) > 0xFFFFFFFF:
            raise ValueError("Expected a text-stats/1 offer")
        self.limit = int(match[1])
        return StatsOffer(self.limit, match[2].decode("ascii"))

    def count(self, data):
        if len(data) > self.limit or self.seq == 0xFFFFFFFF:
            raise ValueError("Statistics request exceeds service limits")
        self.seq += 1
        line = self._line(struct.pack("<II", self.seq, len(data)) + data)
        if not re.fullmatch(rb"[0-9]{1,10}( [0-9]{1,10}){3}", line):
            raise ValueError("Malformed statistics reply")
        seq, size, characters, lines = map(int, line.split())
        if (seq, size) != (self.seq, len(data)):
            raise ValueError("Statistics reply refers to a different request")
        return Counts(characters, lines)

    def _kill(self):
        try:
            if WINDOWS:
                self.process.kill()
            else:
                os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def close(self):
        # EOF lets the operator stop its own guest and reap it.
        self.io.shutdown()
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._kill()
            self.process.wait()
        self.process.stdout.close()


def select(statistics, name, path=None):
    if name == "local":
        statistics.close()
        return
    if name == "service" and path:
        argv = [Path(path).expanduser().absolute()]
    elif name in ("hosted", "rv64"):
        if not OPERATOR.is_file() or (name == "rv64" and not GATE.is_file()):
            task = "build" if name == "hosted" else "check"
            raise ValueError(f"Missing provider. Run cargo xtask {task} first.")
        argv = (
            [OPERATOR, "stats"] if name == "hosted" else [OPERATOR, "rv64-stats", GATE]
        )
    else:
        raise ValueError("Choose local, hosted, rv64 or service PATH")
    statistics.attach(name, StatsClient(argv))
