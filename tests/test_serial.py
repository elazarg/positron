"""The physical tty is the same GatePort wire, without imaginary reset control."""

from __future__ import annotations

import os
import select
import socket
import termios
import threading
import time
import unittest

from harness.protocol import codec, schema
from harness.protocol.schema import Kind
from harness.rig.factory import open_rig, parse_spec
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.ttywire import SerialWire
from harness.verbs.api import CAP_RESET, Hello, RigClosed


def _pty() -> tuple[int, int, str]:
    master, slave = os.openpty()
    return master, slave, os.ttyname(slave)


class TestSerialWire(unittest.TestCase):
    def test_raw_bytes_cross_in_both_directions_and_settings_are_restored(self):
        master, slave, path = _pty()
        original = termios.tcgetattr(slave)
        wire = SerialWire(path, 115200)
        try:
            wire.settimeout(0.2)
            os.write(master, b"gate-to-mind")
            self.assertEqual(wire.recv(64), b"gate-to-mind")

            wire.sendall(b"mind-to-gate")
            ready, _, _ = select.select([master], [], [], 0.2)
            self.assertTrue(ready)
            self.assertEqual(os.read(master, 64), b"mind-to-gate")

            attrs = termios.tcgetattr(slave)
            self.assertFalse(attrs[3] & termios.ICANON)
            self.assertFalse(attrs[3] & termios.ECHO)
            self.assertEqual(attrs[2] & termios.CSIZE, termios.CS8)
        finally:
            wire.close()
            self.assertEqual(termios.tcgetattr(slave), original)
            os.close(master)
            os.close(slave)

    def test_read_timeout_matches_the_socket_shaped_contract(self):
        master, slave, path = _pty()
        wire = SerialWire(path)
        try:
            wire.settimeout(0.01)
            with self.assertRaises(socket.timeout):
                wire.recv(1)
        finally:
            wire.close()
            os.close(master)
            os.close(slave)

    def test_unknown_baud_is_refused_before_opening_the_device(self):
        with self.assertRaisesRegex(ValueError, "unsupported serial baud"):
            SerialWire("/definitely/not/a/tty", 12345)


class TestPhysicalGatePort(unittest.TestCase):
    def test_a_physical_hello_uses_the_existing_framed_protocol(self):
        master, slave, path = _pty()
        body = codec.encode_event(
            schema.Event.HELLO,
            gate_ver=2,
            nharts=4,
            boot_hart=1,
            gate_start=0x8000_0000,
            gate_len=0xF000,
            tick_us=100_000,
        )
        hello = codec.encode_frame(Kind.EVENT, int(schema.Event.HELLO), 0, body)

        def boot_board() -> None:
            time.sleep(0.03)
            os.write(master, b"HSS noise before POSITRON\n" + hello)

        thread = threading.Thread(target=boot_board)
        thread.start()
        rig = GatePortRig(GatePortConfig(
            serial_path=path, timeout=1.0, keepalive_s=0.0,
        ))
        try:
            got = rig.hello()
            self.assertEqual(got.backend, "gateport-serial")
            self.assertEqual(got.boot_hart, 1)
            self.assertEqual(got.nharts, 4)
            self.assertGreater(rig._dec.dropped, 0)
            self.assertNotIn(CAP_RESET, rig.capabilities)
            with self.assertRaisesRegex(RigClosed, "reset is not wired"):
                rig.reset()
        finally:
            rig.close()
            thread.join()
            os.close(master)
            os.close(slave)

    def test_keepalive_observes_the_reported_physical_boot_hart(self):
        rig = GatePortRig(GatePortConfig(serial_path="/dev/null", keepalive_s=0.001))
        rig._hello = Hello(
            proto_ver=2,
            gate_ver=3,
            nharts=4,
            boot_hart=1,
            gate_start=0x8000_0000,
            gate_len=0xF000,
            dtb_addr=0,
            dtb_len=0,
            tick_us=schema.TICK_DEFAULT_US,
        )
        bodies: list[bytes] = []
        rig._txn = lambda _verb, body=b"": bodies.append(body)  # type: ignore[method-assign]
        rig._last_sent = time.monotonic() - 1
        rig._keepalive()
        self.assertEqual(codec.decode_cmd(schema.Verb.SYSREG, bodies[0])["hart"], 1)

    def test_factory_requires_an_explicit_tty(self):
        self.assertEqual(
            parse_spec("serial:path=/dev/ttyUSB0,baud=115200"),
            ("serial", {"path": "/dev/ttyUSB0", "baud": "115200"}),
        )
        with self.assertRaisesRegex(ValueError, "needs path="):
            open_rig("serial")


if __name__ == "__main__":
    unittest.main()
