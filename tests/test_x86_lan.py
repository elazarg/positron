"""Loopback-only checks of the standalone operator transport."""
from concurrent.futures import ThreadPoolExecutor
import hmac
import os
from pathlib import Path
import secrets
import socket
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch

from harness import x86_lan as lan

LOCAL = "127.0.0.1"


def frame(key, body, seq=0):
    data = struct.pack("!IQ", len(body), seq) + body
    return data + hmac.digest(key, data, "sha256")


class LanSetup(unittest.TestCase):
    def test_private_exact_key_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = (Path(tmp) / name for name in ("first", "second"))
            lan.make_key(a)
            lan.make_key(b)
            key = lan.load_key(a)
            self.assertEqual(len(key), 32)
            self.assertNotEqual(key, lan.load_key(b))
            with self.assertRaises(FileExistsError):
                lan.make_key(a)
            self.assertEqual(lan.load_key(a), key)
            for invalid in (key[:-1], key + b"\n"):
                b.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    lan.load_key(b)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(a.stat().st_mode), 0o600)
                b.unlink()
                b.symlink_to(a)
                with self.assertRaises(OSError):
                    lan.load_key(b)
                a.chmod(0o644)
                with self.assertRaises(ValueError):
                    lan.load_key(a)

    def test_unicast_literal_port_key_and_deadline_checked_before_open(self):
        key = secrets.token_bytes(32)
        with patch.object(socket, "socket") as opened:
            for host in ("", "localhost", "::1", "0.0.0.0", "224.0.0.1", "255.255.255.255"):
                with self.assertRaises(ValueError):
                    lan.listen(host, 0)
                with self.assertRaises(ValueError):
                    lan.connect(host, 1, key, 1)
            for port, secret, timeout in ((0, key, 1), (1, key[:-1], 1), (1, key, 0),
                                          (1, key, float("nan")), (65536, key, 1)):
                with self.assertRaises(ValueError):
                    lan.connect(LOCAL, port, secret, timeout)
            opened.assert_not_called()


class LanChannels(unittest.TestCase):
    def setUp(self):
        self.key = secrets.token_bytes(32)
        self.listener = lan.listen(LOCAL, 0)
        self.addCleanup(self.listener.close)
        self.endpoint = self.listener.getsockname()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)

    def pair(self):
        future = self.pool.submit(lan.accept, self.listener, self.key, 2)
        client = lan.connect(*self.endpoint, self.key, 2)
        self.addCleanup(client.close)
        server = future.result(timeout=3)
        self.addCleanup(server.close)
        return client, server

    def test_bidirectional_multiple_messages_and_disconnect(self):
        client, server = self.pair()
        with client:
            for item in ({"op": 3, "text": "חיבור"}, {"state": [True, None, -1, 2.5]}, {}):
                client.send(item)
                server.send({"reply": server.recv()})
                self.assertEqual(client.recv(), {"reply": item})
        with self.assertRaises(ConnectionError):
            server.recv()
        self.assertEqual(server._peer.fileno(), -1)

    def test_wrong_key_and_wrong_relay_proof(self):
        future = self.pool.submit(lan.accept, self.listener, self.key, 2)
        with self.assertRaises(OSError):
            lan.connect(*self.endpoint, secrets.token_bytes(32), 2)
        with self.assertRaisesRegex(ValueError, "authentication"):
            future.result(timeout=3)

        def fake_relay():
            with self.listener.accept()[0] as sock:
                sock.settimeout(2)
                sock.sendall(lan._MAGIC + secrets.token_bytes(32))
                response = lan._read(sock, 64, lan._deadline(2))
                sock.sendall(response[-32:])  # The client's own proof cannot identify the server.
                self.assertEqual(sock.recv(1), b"")

        future = self.pool.submit(fake_relay)
        with self.assertRaisesRegex(ValueError, "authentication"):
            lan.connect(*self.endpoint, self.key, 2)
        future.result(timeout=3)

    def test_replayed_reflected_modified_and_old_session_frames(self):
        client, server = self.pair()
        first = frame(client._tx_key, b'{"n":1}')
        client._peer.sendall(first * 2)
        self.assertEqual(server.recv(), {"n": 1})
        with self.assertRaisesRegex(ValueError, "sequence"):
            server.recv()
        for kind in ("stale", "reflected", "changed"):
            client, server = self.pair()
            if kind == "reflected":
                data = frame(server._tx_key, b"{}")
            elif kind == "changed":
                data = frame(client._tx_key, b'{"n":1}').replace(b'"n":1', b'"n":2')
            else:
                data = first
            client._peer.sendall(data)
            with self.assertRaisesRegex(ValueError, "authentication"):
                server.recv()

    def test_bounded_strict_incoming_frames(self):
        for raw in (b"[]", b'{"a":1,"a":2}', b'{"x":NaN}', b'{"x":1e999}',
                    b'{"x":"\xff"}', br'{"x":"\ud800"}', b'{"x":' + b"["*32+b"0"+b"]"*32+b"}"):
            client, server = self.pair()
            client._peer.sendall(frame(client._tx_key, raw))
            with self.assertRaises(ValueError):
                server.recv()
            self.assertEqual(server._peer.fileno(), -1)
        client, server = self.pair()
        client._peer.sendall(struct.pack("!IQ", lan.MAX_BODY + 1, 0))
        with self.assertRaisesRegex(ValueError, "length"):
            server.recv()

    def test_invalid_local_messages_do_not_advance_sequence(self):
        client, server = self.pair()
        for obj in ([], {1: "x"}, {"x": (1, 2)}, {"x": float("inf")}, {"x": "x" * lan.MAX_BODY}):
            with self.assertRaises(ValueError):
                client.send(obj)
        client.send({"ok": True})
        self.assertEqual(server.recv(), {"ok": True})

    def test_idle_handshake_and_partial_body_expire_before_reconnect(self):
        with socket.create_connection(self.endpoint, timeout=2):
            with self.assertRaises(TimeoutError):
                lan.accept(self.listener, self.key, .05)
        client, server = self.pair()
        client._peer.sendall(frame(client._tx_key, b"{}")[:-1])
        server._timeout = .05
        with self.assertRaises(TimeoutError):
            server.recv()
        self.assertEqual(server._peer.fileno(), -1)
        client, server = self.pair()
        server.send({"fresh": True})
        self.assertEqual(client.recv(), {"fresh": True})
