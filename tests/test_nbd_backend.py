"""The NBD server that stands between QEMU and a `FaultDisk`.

A minimal NBD client drives it over a real socket: no emulator is involved.
"""

from __future__ import annotations

import socket
import struct
import tempfile
import time
import unittest
from pathlib import Path

from harness.devices import nbd_backend as nbd
from harness.devices.faultdisk import FaultDisk

SIZE = 8192


class Client:
    def __init__(self, port: int, option: int = nbd.OPT_GO):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        greeting = self._exact(18)
        assert greeting[:16] == nbd.NBD_MAGIC + nbd.OPT_MAGIC
        self.sock.sendall(struct.pack(">I", nbd.FLAG_FIXED_NEWSTYLE | nbd.FLAG_NO_ZEROES))
        self.size = self.flags = None
        self.option(option)
        self.cookie = 0

    def _exact(self, length: int) -> bytes:
        data = b""
        while len(data) < length:
            part = self.sock.recv(length - len(data))
            if not part:
                raise ConnectionError("closed")
            data += part
        return data

    def option(self, option: int, payload: bytes | None = None) -> list[int]:
        if payload is None:
            payload = struct.pack(">IH", 0, 0) if option == nbd.OPT_GO else b""
        self.sock.sendall(nbd.OPT_MAGIC + struct.pack(">II", option, len(payload)) + payload)
        if option == nbd.OPT_EXPORT_NAME:
            self.size, self.flags = struct.unpack(">QH", self._exact(10))
            return []
        kinds = []
        while True:
            _magic, _option, kind, length = struct.unpack(">QIII", self._exact(20))
            body = self._exact(length)
            kinds.append(kind)
            if kind == nbd.REP_INFO:
                _info, self.size, self.flags = struct.unpack(">HQH", body)
            else:
                return kinds

    def request(self, kind: int, offset: int = 0, length: int = 0, data: bytes = b"",
                wait: bool = True) -> tuple[int, bytes] | None:
        self.cookie += 1
        self.sock.sendall(struct.pack(">IHHQQI", nbd.REQUEST_MAGIC, 0, kind, self.cookie, offset,
                                      len(data) if kind == nbd.CMD_WRITE else length) + data)
        if not wait:
            return None
        magic, error, cookie = struct.unpack(">IIQ", self._exact(16))
        assert magic == nbd.SIMPLE_REPLY and cookie == self.cookie
        return error, (self._exact(length) if kind == nbd.CMD_READ and not error else b"")

    def close(self) -> None:
        self.sock.close()


class NbdCase(unittest.TestCase):
    volatile = True

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.image = Path(folder.name) / "disk.img"
        self.image.write_bytes(bytes(SIZE))
        self.disk = FaultDisk(self.image, volatile=self.volatile)
        self.addCleanup(self.disk.close)
        self.backend = nbd.NbdBackend(self.disk)
        self.addCleanup(self.backend.close)

    def connect(self, option: int = nbd.OPT_GO) -> Client:
        client = Client(self.backend.port, option)
        self.addCleanup(client.close)
        return client


class NegotiationTests(NbdCase):
    def test_go_reports_the_size_and_offers_flush_and_nothing_else(self) -> None:
        client = self.connect()
        self.assertEqual(client.size, SIZE)
        self.assertEqual(client.flags, 1 | 4)  # HAS_FLAGS | SEND_FLUSH; no FUA, no trim

    def test_export_name_is_accepted_too(self) -> None:
        client = self.connect(nbd.OPT_EXPORT_NAME)
        self.assertEqual((client.size, client.flags), (SIZE, 1 | 4))
        self.assertEqual(client.request(nbd.CMD_READ, 0, 4), (0, bytes(4)))

    def test_an_option_it_does_not_know_is_refused_and_negotiation_continues(self) -> None:
        client = Client.__new__(Client)
        client.sock = socket.create_connection(("127.0.0.1", self.backend.port), timeout=5)
        self.addCleanup(client.close)
        client._exact(18)
        client.sock.sendall(struct.pack(">I", 3))
        self.assertEqual(client.option(5, b""), [nbd.REP_ERR_UNSUP])  # STARTTLS
        self.assertEqual(client.option(nbd.OPT_GO), [nbd.REP_INFO, nbd.REP_ACK])


class RequestTests(NbdCase):
    def test_what_is_written_is_read_back_and_reaches_the_file_at_a_flush(self) -> None:
        client = self.connect()
        self.assertEqual(client.request(nbd.CMD_WRITE, 512, data=b"A" * 512), (0, b""))
        self.assertEqual(client.request(nbd.CMD_READ, 512, 512), (0, b"A" * 512))
        self.assertEqual(self.image.read_bytes()[512:1024], bytes(512))
        self.assertEqual(client.request(nbd.CMD_FLUSH), (0, b""))
        self.assertEqual(self.image.read_bytes()[512:1024], b"A" * 512)

    def test_an_injected_error_is_answered_eio_and_not_applied(self) -> None:
        client = self.connect()
        self.disk.arm([{"op": "write", "index": 1, "action": "error"}])
        self.assertEqual(client.request(nbd.CMD_WRITE, 0, data=b"A" * 512)[0], 0)
        self.assertEqual(client.request(nbd.CMD_WRITE, 512, data=b"B" * 512)[0], 5)
        self.assertEqual(client.request(nbd.CMD_READ, 0, 1024), (0, b"A" * 512 + bytes(512)))
        self.disk.arm([{"op": "flush", "index": 0, "action": "error"}])
        self.assertEqual(client.request(nbd.CMD_FLUSH)[0], 5)
        self.assertEqual(self.image.read_bytes()[:512], bytes(512))

    def test_a_request_outside_the_disk_is_an_error_not_a_crash(self) -> None:
        client = self.connect()
        self.assertEqual(client.request(nbd.CMD_READ, SIZE, 512)[0], 5)
        self.assertEqual(client.request(nbd.CMD_READ, 0, 512), (0, bytes(512)))
        self.assertEqual(self.backend.errors, [])

    def test_a_delayed_request_is_applied_and_answered_late(self) -> None:
        client = self.connect()
        self.disk.arm([{"op": "write", "index": 0, "action": "delay", "seconds": 0.3}])
        began = time.monotonic()
        self.assertEqual(client.request(nbd.CMD_WRITE, 0, data=b"A" * 512)[0], 0)
        self.assertGreaterEqual(time.monotonic() - began, 0.3)
        self.assertEqual(client.request(nbd.CMD_READ, 0, 512), (0, b"A" * 512))

    def test_every_request_is_logged_in_order(self) -> None:
        client = self.connect()
        client.request(nbd.CMD_READ, 0, 512)
        client.request(nbd.CMD_WRITE, 1024, data=bytes(1024))
        client.request(nbd.CMD_FLUSH)
        self.assertEqual(
            [(e["event"], e.get("offset"), e.get("length")) for e in self.disk.log],
            [("connect", None, None), ("read", 0, 512), ("write", 1024, 1024), ("flush", 0, 0)])


class HoldTests(NbdCase):
    def held_write(self, when: str) -> Client:
        client = self.connect()
        self.assertEqual(client.request(nbd.CMD_WRITE, 0, data=b"A" * 512)[0], 0)
        self.disk.arm([{"op": "write", "index": 0, "action": "hold", "when": when}])
        client.request(nbd.CMD_WRITE, 512, data=b"B" * 512, wait=False)
        self.assertTrue(self.disk.held_event.wait(5))
        client.sock.settimeout(0.3)
        with self.assertRaises(TimeoutError):  # the request is never answered
            client.sock.recv(1)
        return client

    def power_cut(self, client: Client) -> None:
        self.assertFalse(self.backend.wait_disconnected(0.0))
        client.close()
        self.assertTrue(self.backend.wait_disconnected(5))
        self.disk.lose_cache()
        self.disk.restore_power()

    def test_a_request_held_before_it_is_applied_never_happened(self) -> None:
        client = self.held_write("before")
        self.assertEqual(self.disk.held["offset"], 512)
        self.power_cut(client)
        self.assertEqual(self.connect().request(nbd.CMD_READ, 0, 1024), (0, bytes(1024)))

    def test_a_write_held_after_it_is_applied_is_still_lost_without_a_flush(self) -> None:
        self.power_cut(self.held_write("after"))
        self.assertEqual(self.connect().request(nbd.CMD_READ, 0, 1024), (0, bytes(1024)))

    def test_a_flush_held_after_it_is_applied_keeps_what_it_flushed(self) -> None:
        client = self.connect()
        client.request(nbd.CMD_WRITE, 0, data=b"A" * 512)
        self.disk.arm([{"op": "flush", "index": 0, "action": "hold", "when": "after"}])
        client.request(nbd.CMD_FLUSH, wait=False)
        self.assertTrue(self.disk.held_event.wait(5))
        self.power_cut(client)
        self.assertEqual(self.connect().request(nbd.CMD_READ, 0, 512), (0, b"A" * 512))

    def test_flushed_writes_survive_and_later_ones_do_not(self) -> None:
        client = self.connect()
        client.request(nbd.CMD_WRITE, 0, data=b"A" * 512)
        client.request(nbd.CMD_FLUSH)
        client.request(nbd.CMD_WRITE, 512, data=b"B" * 512)
        self.power_cut(client)
        self.assertEqual(self.connect().request(nbd.CMD_READ, 0, 1024),
                         (0, b"A" * 512 + bytes(512)))


class WriteThroughTests(NbdCase):
    volatile = False

    def test_a_completed_write_survives_without_a_flush(self) -> None:
        client = self.connect()
        client.request(nbd.CMD_WRITE, 512, data=b"B" * 512)
        client.close()
        self.assertTrue(self.backend.wait_disconnected(5))
        self.disk.lose_cache()
        self.disk.restore_power()
        self.assertEqual(self.connect().request(nbd.CMD_READ, 512, 512), (0, b"B" * 512))

    def test_the_settings_say_which_kind_of_cache_this_is(self) -> None:
        settings = self.backend.settings()
        self.assertIn("NBD", settings["transport"])
        self.assertEqual(settings["unflushed_writes_at_power_loss"], "kept")
        volatile = FaultDisk(self.image, volatile=True)
        self.addCleanup(volatile.close)
        self.assertEqual(volatile.settings()["unflushed_writes_at_power_loss"], "discarded")


if __name__ == "__main__":
    unittest.main()
