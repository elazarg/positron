"""A tiny POSIX serial byte stream for the physical gate port.

The harness deliberately has no third-party dependencies.  GatePort only needs
four socket-shaped operations, so pulling in a serial framework would make the
host side larger without changing the machine contract.  This adapter configures
an ordinary tty as raw 8N1 and supplies those four operations.
"""

from __future__ import annotations

import errno
import os
import select
import socket
import termios
import time


def _speeds() -> dict[int, int]:
    """Return baud rates this host's termios exposes."""

    out: dict[int, int] = {}
    for baud in (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600):
        value = getattr(termios, f"B{baud}", None)
        if value is not None:
            out[baud] = value
    return out


class SerialWire:
    """A blocking-with-timeout byte stream over one POSIX tty.

    ``os.open`` stays nonblocking so a missing peer cannot wedge shutdown.
    ``select`` implements the timeout expected by ``GatePortRig``.
    """

    def __init__(self, path: str, baud: int = 115200):
        speeds = _speeds()
        if baud not in speeds:
            known = ", ".join(str(n) for n in sorted(speeds))
            raise ValueError(f"unsupported serial baud {baud}; this host supports {known}")

        self.path = path
        self.baud = baud
        self._timeout: float | None = None
        self._fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        self._original = termios.tcgetattr(self._fd)
        try:
            attrs = termios.tcgetattr(self._fd)
            attrs[0] &= ~(
                termios.IGNBRK
                | termios.BRKINT
                | termios.PARMRK
                | termios.ISTRIP
                | termios.INLCR
                | termios.IGNCR
                | termios.ICRNL
                | termios.IXON
            )
            attrs[1] &= ~termios.OPOST
            attrs[2] &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)
            attrs[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
            if hasattr(termios, "CRTSCTS"):
                attrs[2] &= ~termios.CRTSCTS
            attrs[3] &= ~(
                termios.ECHO
                | termios.ECHONL
                | termios.ICANON
                | termios.ISIG
                | termios.IEXTEN
            )
            attrs[4] = speeds[baud]
            attrs[5] = speeds[baud]
            attrs[6][termios.VMIN] = 0
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(self._fd, termios.TCSANOW, attrs)
            termios.tcflush(self._fd, termios.TCIFLUSH)
        except BaseException:
            fd, self._fd = self._fd, -1
            try:
                termios.tcsetattr(fd, termios.TCSANOW, self._original)
            except OSError:
                pass
            os.close(fd)
            raise

    @property
    def closed(self) -> bool:
        return self._fd < 0

    def fileno(self) -> int:
        if self.closed:
            raise OSError(errno.EBADF, "serial port is closed")
        return self._fd

    def settimeout(self, timeout: float | None) -> None:
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be non-negative or None")
        self._timeout = timeout

    def recv(self, length: int) -> bytes:
        fd = self.fileno()
        ready, _, _ = select.select([fd], [], [], self._timeout)
        if not ready:
            raise socket.timeout("serial read timed out")
        try:
            return os.read(fd, length)
        except BlockingIOError:
            raise socket.timeout("serial read timed out") from None

    def sendall(self, data: bytes) -> None:
        fd = self.fileno()
        view = memoryview(data)
        deadline = None if self._timeout is None else time.monotonic() + self._timeout
        while view:
            wait = None if deadline is None else max(0.0, deadline - time.monotonic())
            _, ready, _ = select.select([], [fd], [], wait)
            if not ready:
                raise socket.timeout("serial write timed out")
            try:
                written = os.write(fd, view)
            except BlockingIOError:
                continue
            if written == 0:
                raise OSError(errno.EIO, "serial write made no progress")
            view = view[written:]

    def close(self) -> None:
        if self.closed:
            return
        fd, self._fd = self._fd, -1
        try:
            termios.tcsetattr(fd, termios.TCSANOW, self._original)
        except OSError:
            pass
        finally:
            os.close(fd)
