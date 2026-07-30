"""Lifecycle tests for the QEMU workshop process."""

from __future__ import annotations

import tempfile
import time
import unittest
from unittest import mock

from harness.rig.machine import Machine, MachineConfig


class TestQmpStartup(unittest.TestCase):
    def test_socket_path_may_precede_listen(self):
        """A transient ECONNREFUSED is readiness lag, not a dead QEMU."""

        clients = []

        class FakeQmp:
            def __init__(self, _path, timeout):
                self.timeout = timeout
                self.closed = False
                clients.append(self)

            def connect(self):
                if len(clients) == 1:
                    raise ConnectionRefusedError("not listening yet")

            def close(self):
                self.closed = True

        class LiveProcess:
            @staticmethod
            def poll():
                return None

        with tempfile.TemporaryDirectory() as workdir:
            machine = Machine(MachineConfig(), workdir)
            machine._proc = LiveProcess()  # type: ignore[assignment]
            with (
                mock.patch("harness.rig.machine.QmpClient", FakeQmp),
                mock.patch("harness.rig.machine.time.sleep"),
            ):
                machine._connect_qmp(time.monotonic() + 1.0, 2.0)

        self.assertEqual(len(clients), 2)
        self.assertTrue(clients[0].closed)
        self.assertIs(machine._qmp, clients[1])


if __name__ == "__main__":
    unittest.main()
