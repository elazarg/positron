"""A tiny POSIX serial byte stream for the physical gate port.

The harness deliberately has no third-party dependencies.  GatePort only needs
four socket-shaped operations, so pulling in a serial framework would make the
host side larger without changing the machine contract.  This adapter configures
an ordinary tty as raw 8N1 and supplies those four operations.
"""

from __future__ import annotations

import errno
import fcntl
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

    Two things a socket gives for free and a tty does not:

    * **One listener.** The port protocol pairs each answer with a command by
      arrival, so a second process reading the same tty takes half the first
      one's replies and both fail with "got no answer". The device is locked
      (`flock`) and marked exclusive (`TIOCEXCL`) for as long as it is open;
      a second open is refused as "in use" before it changes a single setting.
    * **A write deadline that knows the line speed.** `settimeout` is the
      *receive* poll interval, which `GatePortRig` sets to 50 ms. The largest
      frame is 4116 bytes, 357 ms at 115200 baud. Applying the receive timeout
      to the write abandoned a frame part-way whenever the line pushed back,
      leaving the gate a truncated frame to resynchronise on. A write is
      instead given the time the bytes need on the wire, with margin.
    """

    #: A write may take this many times the bytes' nominal time on the line.
    write_margin = 4.0
    #: And never less than this, however short the write.
    write_floor_s = 1.0

    def __init__(self, path: str, baud: int = 115200):
        speeds = _speeds()
        if baud not in speeds:
            known = ", ".join(str(n) for n in sorted(speeds))
            raise ValueError(f"unsupported serial baud {baud}; this host supports {known}")

        self.path = path
        self.baud = baud
        self._timeout: float | None = None
        try:
            self._fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as exc:
            if exc.errno == errno.EBUSY:
                raise OSError(
                    errno.EBUSY, f"serial port {path} is in use by another process") from exc
            raise
        try:
            # Advisory, so it also stops a second harness running as root,
            # which `TIOCEXCL` alone does not.
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fd, self._fd = self._fd, -1
            os.close(fd)
            raise OSError(
                errno.EBUSY, f"serial port {path} is in use by another process") from exc
        try:
            self._original = termios.tcgetattr(self._fd)
        except BaseException:
            fd, self._fd = self._fd, -1
            os.close(fd)
            raise
        try:
            fcntl.ioctl(self._fd, termios.TIOCEXCL)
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
            self._release(fd)
            raise

    def _release(self, fd: int) -> None:
        """Give the tty back as it was found: settings, then exclusivity."""
        try:
            termios.tcsetattr(fd, termios.TCSANOW, self._original)
        except OSError:
            pass
        try:
            fcntl.ioctl(fd, termios.TIOCNXCL)
        except OSError:
            pass
        os.close(fd)  # which also drops the lock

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

    def write_deadline(self, nbytes: int) -> float:
        """Seconds a write of `nbytes` is allowed: its time on the line, with margin."""
        on_the_line = nbytes * 10 / self.baud      # 8N1: ten bits a byte
        return max(self.write_floor_s, self.write_margin * on_the_line)

    def sendall(self, data: bytes) -> None:
        fd = self.fileno()
        view = memoryview(data)
        total = len(view)
        started = time.monotonic()
        deadline = started + self.write_deadline(total)
        while view:
            _, ready, _ = select.select([], [fd], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                raise socket.timeout(
                    f"serial write stalled: {total - len(view)} of {total} bytes sent "
                    f"in {time.monotonic() - started:.2f} s at {self.baud} baud")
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
        self._release(fd)
