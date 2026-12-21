"""Test-only SuperSpeed serial peer on QEMU's emulated xHCI controller.

The guest runs its actual USB I/O, descriptor checks, binding and bulk
transfers. Only the device on the other end of the cable is simulated.
"""

import queue
import socket
import struct
import threading
import time
from contextlib import contextmanager

from bench.ble_usb import CONTROL, HEADER, _read

from .wire import Frame, check

DEVICE = bytes.fromhex("12 01 0003 00 00 00 09 feca 0001 0001 000000 01")
CONFIG = bytes.fromhex(
    "09 02 2c00 01 01 00 80 01 09 04 00 00 02 dc 02 01 00 "
    "07 05 81 02 0004 00 06 30 00 00 0000 "
    "07 05 02 02 0004 00 06 30 00 00 0000"
)
BOS = bytes.fromhex("05 0f 0f00 01 0a 10 03 00 0800 03 00 0000")
BULK = struct.Struct("<BBHIH")


class Peer:
    def __init__(self, sock):
        self.sock = sock
        self.header = struct.Struct("<III")
        self.config = 0
        self.pending = queue.Queue()
        self.frames = queue.Queue()
        self.done = False
        self.unplugging = False
        self.failure = None
        self.commands = 0
        self.sent = 0
        self.configured = threading.Event()
        self.cancelled = 0

    def send(self, kind, data=b"", seq=0):
        self.sock.sendall(self.header.pack(kind, len(data), seq) + data)

    def hello(self):
        self.send(0, struct.pack("<64sI", b"POSITRON monitor test", 115))
        self.header = HEADER
        self.send(4, struct.pack("<I32s32s32s32s", 1, b"", b"\xdc", b"\2", b"\1"))
        types = bytearray([255] * 32)
        sizes = [0] * 32
        for ep in (0, 16, 17, 2):
            types[ep] = 0 if ep in (0, 16) else 2
            sizes[ep] = 512 if not types[ep] else 1024
        self.send(5, types + bytes(64) + struct.pack("<32H", *sizes) + bytes(128))
        self.send(1, b"\3" + DEVICE[4:7] + DEVICE[8:14])

    def handle(self):
        kind, n, seq = self.header.unpack(_read(self.sock, self.header.size))
        data = _read(self.sock, n)
        if kind == 0:
            self.hello()
        elif kind == 3:
            self.config = 0
        elif kind in (6, 7):
            if kind == 6:
                self.config = data[0]
            self.send(8, bytes([0, self.config]), seq)
            if self.config == 1:
                self.configured.set()
        elif kind == 100:
            ep, req, ty, _, val, index, size = CONTROL.unpack_from(data)
            status, payload = 0, b""
            descriptors = {256: DEVICE, 512: CONFIG, 0xF00: BOS}
            if ty == 0x80 and req == 6 and val in descriptors:
                payload = descriptors[val][:size]
            elif ty == 0x80 and req == 0:
                payload = bytes(2)
            elif ty != 0 or req not in (0x30, 0x31):
                status = 4
            self.send(
                100,
                CONTROL.pack(ep, req, ty, status, val, index, len(payload)) + payload,
                seq,
            )
        elif kind == 101:
            check(self.config == 1, "Bulk before configuration")
            if data[0] == 2:
                raw = data[BULK.size :]
                frame = Frame.read(raw)
                self.frames.put((frame, raw))
                self.sent += 1
                self.send(101, data[: BULK.size], seq)
            else:
                check(data[0] == 129, "Unknown endpoint")
                try:
                    cmd = self.pending.get_nowait()
                except queue.Empty:
                    return  # Nothing queued. Exercise the firmware timeout.
                self.commands += 1
                self.send(101, BULK.pack(129, 0, len(cmd), 0, 0) + cmd, seq)
        elif kind == 21:
            self.cancelled += 1
            self.send(101, BULK.pack(129, 1, 0, 0, 0), seq)
        else:
            raise ValueError(f"Unexpected USB event {kind}")

    def run(self):
        try:
            while not self.done:
                self.handle()
        except (OSError, ValueError, EOFError, IndexError, struct.error) as exc:
            if not self.done and not (
                self.unplugging
                and isinstance(exc, (EOFError, ConnectionResetError, BrokenPipeError))
            ):
                self.failure = exc

    def read(self, until=lambda f: True, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.failure:
                raise self.failure
            try:
                frame, raw = self.frames.get(timeout=0.1)
            except queue.Empty:
                continue
            if until(frame):
                return frame, raw
        raise TimeoutError("No matching frame")

    def send_command(self, f, action):
        self.pending.put(f.command(action))


@contextmanager
def plugged(vm, factory=Peer):
    with socket.socket(socket.AF_UNIX) as listener:
        path = str(vm.work / "peer.sock")
        listener.bind(path)
        listener.listen(1)
        listener.settimeout(4)
        vm.qmp.execute(
            "chardev-add",
            id="lab",
            backend={
                "type": "socket",
                "data": {
                    "addr": {"type": "unix", "data": {"path": path}},
                    "server": False,
                },
            },
        )
        with listener.accept()[0] as sock:
            peer = factory(sock)
            thread = threading.Thread(target=peer.run)
            thread.start()
            try:
                vm.qmp.execute(
                    "device_add",
                    driver="usb-redir",
                    id="peer",
                    bus="usb.0",
                    chardev="lab",
                    port="3",
                )
                peer.configured.wait(5)
                if peer.failure:
                    raise peer.failure
                check(peer.configured.is_set(), "Peer was not configured")
                yield peer
            finally:
                peer.done = True
                sock.shutdown(socket.SHUT_RDWR)
                thread.join(5)
                if peer.failure:
                    raise peer.failure
