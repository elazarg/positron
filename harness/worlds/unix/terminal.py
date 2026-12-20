"""The operator's terminal. Guest PTYs and redirected byte streams stay raw."""
from __future__ import annotations

import codecs
import os
import signal
import termios
import tty
from contextlib import contextmanager


@contextmanager
def raw_input(fd, enabled=True):
    """Unwind on SIGTERM as well as ordinary exits while fd is in raw mode."""
    if not enabled:
        yield
        return

    def terminate(signum, _frame):
        raise SystemExit(128 + signum)

    saved = termios.tcgetattr(fd)
    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        tty.setraw(fd)
        yield
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, saved)
        finally:
            signal.signal(signal.SIGTERM, previous)


class Display:
    """Pass text, line editing, cursor movement, erasure and SGR to a TTY.

    Interpret UTF-8 and control sequences across write boundaries. Hold an
    incomplete escape until its final byte, then emit an allowed sequence
    as a whole. Escape everything else visibly. No terminal queries, mode
    changes, or strings interpreted by the operator's terminal.
    """

    def __init__(self):
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.pending = ""

    def filter(self, data):
        result = []
        for char in self.decoder.decode(data):
            if self.pending:
                if self.pending == "\x1b" and char == "[":
                    self.pending += char
                    continue
                if self.pending.startswith("\x1b["):
                    if char in "0123456789;" and len(self.pending) < 34:
                        self.pending += char
                        continue
                    if char in "ABCDEFGHJKfm":
                        result.append(self.pending + char)
                        self.pending = ""
                        continue
                result.append("^[" + self.pending[1:])
                self.pending = ""
            if char == "\x1b":
                self.pending = char
            elif char.isprintable() or char in "\r\n\b\t":
                result.append(char)
            else:
                result.append(ascii(char)[1:-1])
        return "".join(result).encode()

    def write(self, fd, data):
        """Write all bytes. Redirected streams still carry binary data."""
        pending = memoryview(self.filter(data) if os.isatty(fd) else data)
        while pending:
            count = os.write(fd, pending)
            if not count:
                raise BrokenPipeError("display closed")
            pending = pending[count:]
        return len(data)
