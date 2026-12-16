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
import time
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


class LanAcceptor(unittest.TestCase):
    """Handshakes that run beside each other, each with its own deadline."""

    def setUp(self):
        self.key = secrets.token_bytes(32)
        self.listener = lan.listen(LOCAL, 0)
        self.addCleanup(self.listener.close)
        self.endpoint = self.listener.getsockname()

    def door(self, timeout=2, **limits):
        door = lan.Acceptor(self.listener, self.key, timeout, **limits)
        self.addCleanup(door.close)
        return door

    def stranger(self):
        """Connect and read the greeting, so the relay is known to hold this peer."""
        sock = socket.create_connection(self.endpoint, timeout=2)
        self.addCleanup(sock.close)
        self.assertTrue(lan._read(sock, len(lan._MAGIC) + 32, lan._deadline(2)).startswith(lan._MAGIC))
        return sock

    def honest(self, door, limit=1):
        start = time.monotonic()
        client = lan.connect(*self.endpoint, self.key, 2)
        self.addCleanup(client.close)
        server = door.get(2)
        self.addCleanup(server.close)
        self.assertLess(time.monotonic() - start, limit)
        client.send({"n": 1})
        server.send({"reply": server.recv()})
        self.assertEqual(client.recv(), {"reply": {"n": 1}})
        return client, server

    def test_control_one_peer_at_a_time_still_works(self):
        door = self.door()
        self.honest(door)
        self.honest(door)
        self.assertEqual(door.counts, dict(authenticated=2, refused=0, expired=0, evicted=0, superseded=0))
        with self.assertRaises(TimeoutError):
            door.get(.05)

    def test_silent_and_partial_peers_do_not_delay_an_honest_one(self):
        door = self.door(timeout=2)
        silent = [self.stranger() for _ in range(3)]
        partial = self.stranger()
        partial.sendall(b"x" * 63)
        self.honest(door)
        # A sequential accept would have spent two seconds on each of the four.
        self.assertEqual(door.counts["authenticated"], 1)
        self.assertEqual(door.counts["expired"], 0)
        for sock in (*silent, partial):
            sock.settimeout(.05)
            with self.assertRaises(TimeoutError):
                sock.recv(1)

    def test_each_handshake_expires_at_its_own_deadline(self):
        door = self.door(timeout=.3)
        first = self.stranger()
        time.sleep(.2)
        second = self.stranger()
        second.sendall(b"x" * 10)
        self.assertEqual(first.recv(1), b"")
        elapsed = time.monotonic()
        self.assertEqual(second.recv(1), b"")
        self.assertGreater(time.monotonic() - elapsed, .05)
        self.assertEqual(door.counts["expired"], 2)
        self.honest(door)

    def test_unauthenticated_connections_are_capped_oldest_first(self):
        door = self.door(timeout=5, pending=3)
        held = [self.stranger() for _ in range(5)]
        for sock in held[:2]:
            self.assertEqual(sock.recv(1), b"")
        for sock in held[2:]:
            sock.settimeout(.05)
            with self.assertRaises(TimeoutError):
                sock.recv(1)
        self.assertEqual((door.counts["evicted"], door.counts["expired"]), (2, 0))
        self.honest(door)
        self.assertEqual(door.counts["evicted"], 3)

    def test_wrong_proof_is_refused_and_counted(self):
        door = self.door()
        with self.assertRaises(OSError):
            lan.connect(*self.endpoint, secrets.token_bytes(32), 2)
        liar = self.stranger()
        liar.sendall(bytes(64))
        self.assertEqual(liar.recv(1), b"")
        self.assertEqual(door.counts["refused"], 2)
        with self.assertRaises(TimeoutError):
            door.get(.05)
        self.honest(door)

    def test_unclaimed_authenticated_peers_are_bounded_newest_kept(self):
        door = self.door(ready=1)
        old = lan.connect(*self.endpoint, self.key, 2)
        self.addCleanup(old.close)
        new = lan.connect(*self.endpoint, self.key, 2)
        self.addCleanup(new.close)
        with self.assertRaises(ConnectionError):
            old.recv()
        server = door.get(2)
        self.addCleanup(server.close)
        server.send({"kept": True})
        self.assertEqual(new.recv(), {"kept": True})
        self.assertEqual(door.counts["superseded"], 1)

    def test_close_drops_held_peers_and_returns_the_listener(self):
        door = self.door(timeout=5)
        held = self.stranger()
        waiting = lan.connect(*self.endpoint, self.key, 2)
        self.addCleanup(waiting.close)
        door.close()
        door.close()
        self.assertEqual(held.recv(1), b"")
        with self.assertRaises(ConnectionError):
            waiting.recv()
        with self.assertRaises(TimeoutError):
            door.get(.05)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(lan.accept, self.listener, self.key, 2)
            with lan.connect(*self.endpoint, self.key, 2) as client, future.result(timeout=3) as server:
                server.send({"again": True})
                self.assertEqual(client.recv(), {"again": True})

    def test_limits_and_key_are_checked_before_any_thread_starts(self):
        for key, timeout, limits in ((self.key[:-1], 1, {}), (self.key, 0, {}), (self.key, 1, dict(pending=0)),
                                     (self.key, 1, dict(ready=0)), (self.key, 1, dict(pending=True))):
            with self.assertRaises(ValueError):
                lan.Acceptor(self.listener, key, timeout, **limits)
        self.assertIsNone(self.listener.gettimeout())
