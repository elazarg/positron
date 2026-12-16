"""Serve a `FaultDisk` to QEMU over NBD.

Test equipment. QEMU's block layer becomes a client of this server, so every
read, write and flush the guest's driver issues arrives here as one request
that can be logged, refused, or held while the emulator is killed. The image
file behind the `FaultDisk` is the durable medium; what the disk has not
flushed when the connection drops is lost or kept as the disk was configured.

Only what QEMU's NBD client needs is implemented: fixed-newstyle negotiation
with `NBD_OPT_GO` or `NBD_OPT_EXPORT_NAME`, and simple replies to read, write,
flush and disconnect. Flush is advertised, so QEMU forwards the guest's flush
requests instead of answering them itself. FUA, trim and write-zeroes are not
advertised.

One connection at a time. Each connection is one boot of the machine.
"""

from __future__ import annotations

import errno
import socket
import struct
import threading
from typing import Any

from .faultdisk import DiskError, FaultDisk, Held

NBD_MAGIC = b"NBDMAGIC"
OPT_MAGIC = b"IHAVEOPT"
REPLY_MAGIC = 0x3E889045565A9
REQUEST_MAGIC = 0x25609513
SIMPLE_REPLY = 0x67446698

FLAG_FIXED_NEWSTYLE = 1
FLAG_NO_ZEROES = 2
OPT_EXPORT_NAME, OPT_ABORT, OPT_GO = 1, 2, 7
REP_ACK, REP_INFO, REP_ERR_UNSUP = 1, 3, 0x80000001
INFO_EXPORT = 0
TRANSMISSION = 1 | 4  # HAS_FLAGS | SEND_FLUSH
CMD_READ, CMD_WRITE, CMD_DISC, CMD_FLUSH = 0, 1, 2, 3


def _exact(sock: socket.socket, length: int) -> bytes:
    data = bytearray()
    while len(data) < length:
        part = sock.recv(length - len(data))
        if not part:
            raise ConnectionError("the NBD client went away")
        data += part
    return bytes(data)


class NbdBackend:
    """A listening NBD server over one `FaultDisk`, on its own thread."""

    def __init__(self, disk: FaultDisk):
        self.disk = disk
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port = self._listener.getsockname()[1]
        self.connections = 0
        self.errors: list[str] = []
        self._closing = False
        self._idle = threading.Event()
        self._idle.set()
        self._thread = threading.Thread(target=self._serve, name="positron-nbd", daemon=True)
        self._thread.start()

    def qemu_drive(self, drive_id: str = "d0") -> list[str]:
        return ["-drive", f"file=nbd://127.0.0.1:{self.port},format=raw,if=none,"
                          f"id={drive_id},cache=writeback"]

    def settings(self) -> dict[str, Any]:
        return {**self.disk.settings(), "transport": "NBD, flush advertised, FUA not advertised",
                "qemu_drive": "format=raw,cache=writeback over nbd://127.0.0.1"}

    def wait_disconnected(self, timeout: float) -> bool:
        """True once no connection is being served: the machine has let go."""
        return self._idle.wait(timeout)

    def close(self) -> None:
        self._closing = True
        self._listener.close()
        self._thread.join(2.0)

    # -- server ---------------------------------------------------------------

    def _serve(self) -> None:
        while not self._closing:
            try:
                sock, _peer = self._listener.accept()
            except OSError:
                return
            self._idle.clear()
            self.connections += 1
            self.disk.log.append({"event": "connect", "connection": self.connections})
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if self._negotiate(sock):
                    self._transmit(sock)
            except (ConnectionError, OSError) as exc:
                self.disk.log.append({"event": "disconnect", "why": str(exc)})
            except Exception as exc:  # noqa: BLE001 - recorded; the run is then unknown
                self.errors.append(f"{type(exc).__name__}: {exc}")
            finally:
                sock.close()
                self._idle.set()

    def _negotiate(self, sock: socket.socket) -> bool:
        sock.sendall(NBD_MAGIC + OPT_MAGIC + struct.pack(">H", FLAG_FIXED_NEWSTYLE | FLAG_NO_ZEROES))
        (client_flags,) = struct.unpack(">I", _exact(sock, 4))
        while True:
            magic, option, length = struct.unpack(">8sII", _exact(sock, 16))
            payload = _exact(sock, length)
            if magic != OPT_MAGIC:
                raise ConnectionError("bad option magic")
            if option == OPT_EXPORT_NAME:
                sock.sendall(struct.pack(">QH", self.disk.size, TRANSMISSION))
                if not client_flags & FLAG_NO_ZEROES:
                    sock.sendall(bytes(124))
                return True
            if option == OPT_GO:
                info = struct.pack(">HQH", INFO_EXPORT, self.disk.size, TRANSMISSION)
                sock.sendall(struct.pack(">QIII", REPLY_MAGIC, option, REP_INFO, len(info)) + info)
                sock.sendall(struct.pack(">QIII", REPLY_MAGIC, option, REP_ACK, 0))
                return True
            if option == OPT_ABORT:
                sock.sendall(struct.pack(">QIII", REPLY_MAGIC, option, REP_ACK, 0))
                return False
            sock.sendall(struct.pack(">QIII", REPLY_MAGIC, option, REP_ERR_UNSUP, 0))

    def _transmit(self, sock: socket.socket) -> None:
        while True:
            magic, _flags, kind, cookie, offset, length = struct.unpack(
                ">IHHQQI", _exact(sock, 28))
            if magic != REQUEST_MAGIC:
                raise ConnectionError("bad request magic")
            data = _exact(sock, length) if kind == CMD_WRITE else b""
            answer, error = b"", 0
            try:
                if kind == CMD_READ:
                    answer = self.disk.read(offset, length)
                elif kind == CMD_WRITE:
                    self.disk.write(offset, data)
                elif kind == CMD_FLUSH:
                    self.disk.flush()
                elif kind == CMD_DISC:
                    self.disk.log.append({"event": "disconnect", "why": "client request"})
                    return
                else:
                    error = errno.EINVAL
            except DiskError:
                error = errno.EIO
            except Held:
                # Answer nothing, now or later, and keep the connection open:
                # to the machine this request simply never completes. The
                # socket is read until the machine goes away.
                while sock.recv(65536):
                    pass
                raise ConnectionError("the client went away while the disk was held")
            sock.sendall(struct.pack(">IIQ", SIMPLE_REPLY, error, cookie)
                         + (answer if not error else b""))
