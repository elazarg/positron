"""A synthetic USB Bluetooth controller for QEMU's usb-redir device.

No host radio, host drive or network. USB enumeration goes through QEMU's
xHCI hardware model. Only the HCI controller and its remote peer are synthetic.
"""

from __future__ import annotations

import socket
import struct
import subprocess
import tempfile
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from harness import x86_boot
from harness.rig.qmp import QmpClient
from tools import build_x86, x86_media

DEVICE = bytes.fromhex("12 01 0002 e0 01 01 40 8780 aa0a 0200 000000 01")
CONFIG = bytes.fromhex(
    "09 02 2700 01 01 00 80 32 09 04 00 00 03 e0 01 01 00 "
    "07 05 81 03 4000 01 07 05 02 02 4000 00 07 05 82 02 4000 00"
)
HEADER = struct.Struct("<IIQ")
CONTROL = struct.Struct("<BBBBHHH")


def _read(sock, n):
    result = bytearray()
    while len(result) < n:
        block = sock.recv(n - len(result))
        if not block:
            raise EOFError("USB model disconnected")
        result.extend(block)
    return bytes(result)


class Controller:
    def __init__(self, sock, revision, files):
        self.revision = "ax211" if revision == "ax211-alt" else revision
        self.ax = self.revision in ("ax211", "ax211-rsa")
        self.firmware = "BTAX" if self.ax else f"BT{revision}"
        self.device = bytearray(DEVICE)
        self.descriptor = bytearray(CONFIG)
        if revision == "ax211-alt":
            # Synthetic variant on the other port, with the class on interface 0.
            self.device[4:7] = bytes(3)
            self.descriptor[5] = 3
            self.descriptor[22:25] = bytes([16, 0, 7])
        if self.ax:
            self.device[10:12] = b"\x33\x00"
        elif revision == "unsupported":
            self.device[10:12] = b"\x00\x00"
        self.files = files
        self.loaded = revision is None
        self.segments = [bytearray() for _ in range(4)]
        self.ddc = bytearray()
        self.fragments = 0
        self.sock = sock
        self.header = struct.Struct("<III")
        self.interrupt = False
        self.events = deque()
        self.receives = deque()
        self.receive_errors = deque()
        self.acl = deque()
        self.replies = deque()
        self.interval_requests = 0
        self.advertising = False
        self.commands = []
        self.config = 0
        self.stats = {"controls": 0, "bulk": 0, "interrupts": 0, "resets": 0}

    def send(self, kind, data=b"", seq=0):
        self.sock.sendall(self.header.pack(kind, len(data), seq) + data)

    def hello(self):
        self.send(0, struct.pack("<64sI", b"POSITRON USB test", 115))
        self.header = HEADER
        self.send(4, struct.pack("<I32s32s32s32s", 1, b"", b"\xe0", b"\1", b"\1"))
        types = bytearray([255] * 32)
        intervals = bytearray(32)
        sizes = [0] * 32
        for ep, kind in ((0, 0), (16, 0), (17, 3), (2, 2), (18, 2)):
            types[ep] = kind
            sizes[ep] = 64
        sizes[17], intervals[17] = self.descriptor[22], self.descriptor[24]
        self.send(5, types + intervals + bytes(32) + struct.pack("<32H", *sizes) + bytes(128))
        self.send(1, b"\1" + self.device[4:7] + self.device[8:14])

    def event(self, payload):
        size = self.descriptor[22]
        for start in range(0, len(payload), size):
            self.events.append(payload[start : start + size])
        self.flush()

    def flush(self):
        while self.events and self.interrupt:
            data = self.events.popleft()
            self.send(103, struct.pack("<BBH", 129, 0, len(data)) + data)
            self.stats["interrupts"] += 1
        while self.receives and self.acl:
            seq = self.receives.popleft()
            if self.receive_errors and self.receive_errors[0] == self.fragments:
                self.receive_errors.popleft()
                # usb_redir_ioerror on IN. Leave the acknowledgement queued.
                self.send(101, struct.pack("<BBHIH", 130, 3, 0, 0, 0), seq)
                continue
            data = self.acl.popleft()
            self.send(101, struct.pack("<BBHIH", 130, 0, len(data), 0, 0) + data, seq)

    def command(self, p):
        if self.config != self.descriptor[5]:
            raise ValueError("HCI command before selecting the advertised configuration")
        op, n = struct.unpack_from("<HB", p)
        if len(p) != n + 3:
            raise ValueError("Bad HCI command")
        self.commands.append(op)
        result = b"\0"
        if op == 0xFC05 and self.ax:
            if p[3:] != b"\xff":
                raise ValueError("Expected Intel TLV version request")
            # Unknown TLV forces the last fields across a USB packet boundary.
            result = bytes.fromhex("00 10 04 00080001 11 04 10040000 50 30") + bytes(48)
            result += bytes(
                [0x1C, 1, 3 if self.loaded else 1, 0x2E, 1, 0, 0x2F, 1, self.revision == "ax211"]
            )
        elif op == 0xFC05:
            result = bytes([0, 55, 17, self.revision or 0, 35 if self.loaded else 6, 1, 1, 1, 1, 0])
        elif op == 0xFC0D:
            result = bytes(6) + b"\1" + bytes(16)
        elif op == 0xFC01:
            f = self.files[self.firmware + ".SFI"]
            expected = [f[:128], f[964 if self.ax else 644 :], f[388:644], f[128:384]]
            if self.revision == "ax211":
                expected = [f[644:772], f[964:], f[868:964], f[772:868]]
            if self.segments != expected:
                raise ValueError("Radio received the wrong firmware")
            self.loaded = True
            self.event(b"\xff\x07\x02" + bytes(6))
            return
        elif op == 0xFC8B:
            self.ddc.extend(p[3:])
        elif op == 0x0406:
            self.event(bytes.fromhex("0f 04 00 01 0604"))
            self.event(bytes.fromhex("05 04 00 0100 13"))
            return
        elif op == 0x200A:
            self.advertising = bool(p[3])
        elif op == 0x2008:
            if n != 32 or b"POSITRON" not in p:
                raise ValueError("Bad advertising data")
        elif op not in (0x0C03, 0x0C01, 0x0C6D, 0x2001, 0x2006):
            raise ValueError(f"Unknown HCI operation {op:x}")
        self.event(bytes([14, 3 + len(result), 1]) + p[:2] + result)

    def handle(self):
        kind, n, seq = self.header.unpack(_read(self.sock, self.header.size))
        if n > 65536:
            raise ValueError("USB redirection packet too large")
        data = _read(self.sock, n)
        if kind == 0:
            self.hello()
        elif kind == 3:
            self.stats["resets"] += 1
            self.config = 0
            self.interrupt = False
            self.receives.clear()
        elif kind == 6 or kind == 7:
            if kind == 6:
                self.config = data[0]
            self.send(8, bytes([0, self.config]), seq)
        elif kind == 15 or kind == 16:
            self.interrupt = kind == 15
            self.send(17, b"\0" + data, seq)
        elif kind == 21:
            if seq in self.receives:
                self.receives.remove(seq)
                # usb_redir_cancel_data_packet still needs its completion.
                # The guest can reuse this transfer ID after reset.
                self.send(101, struct.pack("<BBHIH", 130, 1, 0, 0, 0), seq)
        elif kind == 100:
            self.stats["controls"] += 1
            ep, req, ty, _, val, index, size = CONTROL.unpack_from(data)
            payload = b""
            status = 0
            if ty == 0x80 and req == 6 and val in (256, 512):
                payload = (self.device if val == 256 else self.descriptor)[:size]
                size = len(payload)
            elif ty == 0x20:
                self.command(data[10:])
            elif ty == 0x80 and req == 0:
                payload = b"\0\0"
                size = len(payload)
            else:
                status, size = 4, 0
            self.send(100, CONTROL.pack(ep, req, ty, status, val, index, size) + payload, seq)
        elif kind == 101:
            self.stats["bulk"] += 1
            if data[0] == 130:
                self.receives.append(seq)
            elif data[0] == 2:
                self.send(101, data[:10], seq)
                if not self.loaded:
                    p = data[10:]
                    if p[:2] != b"\x09\xfc" or len(p) != 3 + p[2] or len(p) % 4 or len(p) > 256:
                        raise ValueError("Invalid Intel Secure Send")
                    self.fragments += 1
                    self.segments[p[3]].extend(p[4:])
                    self.acl.append(bytes.fromhex("0e 04 01 09 fc 00"))
                    if len(self.segments[1]) + (964 if self.ax else 644) == len(
                        self.files[self.firmware + ".SFI"]
                    ):
                        self.event(bytes.fromhex("ff 05 06 00 09 fc 00"))
                else:
                    p = data[10:]
                    if p[6:8] == b"\x05\0":
                        if p != struct.pack("<4HBB5H", 1, 16, 12, 5, 18, 1, 8, 12, 12, 0, 500):
                            raise ValueError("Unexpected LE connection parameters")
                        self.interval_requests += 1
                        # The central can decline the suggestion. ATT must still work.
                        self.acl.append(bytes.fromhex("0120 0a00 0600 0500 13 01 0200 0100"))
                    else:
                        self.replies.append(p)
                    self.event(bytes.fromhex("13 05 01 0100 0100"))
            else:
                raise ValueError("Unexpected USB bulk endpoint")
        else:
            raise ValueError(f"Unexpected usbredir packet {kind}")
        self.flush()

    def wait(self, condition, seconds=10):
        end = time.monotonic() + seconds
        while not condition():
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("No controller progress")
            self.sock.settimeout(left)
            self.handle()

    def connect(self):
        self.wait(lambda: self.advertising, 50)
        self.advertising = False
        self.event(bytes.fromhex("3e 13 01 00 0100 01 00 112233445566 1800 0000 2a00 00"))

    def disconnect(self):
        self.event(bytes.fromhex("05 04 00 0100 13"))
        self.wait(lambda: self.advertising)

    def att(self, data, *, reply=True):
        self.acl.append(struct.pack("<4H", 0x2001, len(data) + 4, len(data), 4) + data)
        self.flush()
        if not reply:
            return
        self.wait(lambda: self.replies)
        p = self.replies.popleft()
        if p[:8] != struct.pack("<4H", 1, len(p) - 4, len(p) - 8, 4):
            raise ValueError("Bad ACL reply")
        return p[8:]


@contextmanager
def boot(accel="tcg", image=None, revision=None, files=None, *, trace=None, speaker=False):
    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
        work = Path(tmp)
        if image is None:
            image = build_x86.verified_image(ble=True)
        (work / "usb.img").write_bytes(image)
        for name in ("code", "vars"):
            (work / f"{name}.fd").write_bytes(
                (x86_boot.OVMF / f"OVMF_{name.upper()}_4M.fd").read_bytes()
            )
        args = x86_boot._argv(accel, standalone=True)
        if speaker:
            args[args.index("-machine") + 1] += ",pcspk-audiodev=tones"
            args += ["-audiodev", "wav,id=tones,path=tones.wav,out.frequency=16000,out.channels=1"]
            args += ["-trace", "enable=pit_ioport_write", "-trace", "enable=pcspk_io_write"]
            if trace is None:
                args += ["-D", "speaker.log"]
        if trace is not None:
            args += [
                "-msg",
                "timestamp=on",
                "-trace",
                "enable=usb_xhci_*_write",
                "-trace",
                "enable=usb_xhci_*_read",
                "-D",
                str(trace.resolve()),
            ]
        if files:
            app = work / "stick" / x86_media.PATH
            app.parent.mkdir(parents=True)
            app.write_bytes(x86_media._read_loader(image))
            dest = work / "stick/EFI/POSITRON"
            dest.mkdir()
            for name in files:
                (dest / name).write_bytes(files[name])
            args = [arg.replace("file=usb.img", "file=fat:stick") for arg in args]
        args[args.index("qemu-xhci,id=xhci")] += ",addr=14.0,p2=8,p3=8"
        # Exercise product selection independently of port with ax211-alt.
        port = 2 if revision in ("ax211", "ax211-rsa") else 6
        args += [
            "-chardev",
            "socket,id=bt,path=bt.sock",
            "-device",
            f"usb-redir,chardev=bt,bus=xhci.0,port={port}",
        ]
        listener.bind(str(work / "bt.sock"))
        listener.listen(1)
        listener.settimeout(10)
        proc = subprocess.Popen(args, cwd=work)
        try:
            with listener.accept()[0] as sock:
                radio = Controller(sock, revision, files)
                if speaker:
                    radio.wav = work / "tones.wav"
                    radio.pit = trace or work / "speaker.log"
                QmpClient.wait_for_socket(str(work / "qmp.sock"), time.monotonic() + 8)
                with QmpClient(str(work / "qmp.sock"), timeout=4) as monitor:
                    radio.monitor = monitor
                    radio.work = work

                    def capture():
                        monitor.execute("screendump", filename="screen.ppm")
                        return (work / "screen.ppm").read_bytes()

                    def press(*keys):
                        monitor.execute(
                            "send-key",
                            keys=[{"type": "qcode", "data": key} for key in keys],
                            **{"hold-time": 20},
                        )
                        time.sleep(0.055)

                    yield radio, capture, press
        finally:
            proc.terminate()
            proc.wait(timeout=5)
