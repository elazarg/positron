"""Lifecycle tests for the QEMU workshop process."""

from __future__ import annotations

import tempfile
import time
import unittest
from unittest import mock

from harness.rig.machine import Machine, MachineConfig, _LIVE


class TestQmpStartup(unittest.TestCase):
    def test_debugger_is_local_and_failed_handshakes_release_resources(self):
        for failure in (RuntimeError("RSP negotiation failed"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure)), tempfile.TemporaryDirectory() as root:
                machine = Machine(MachineConfig(), root)
                with (
                    mock.patch("harness.rig.machine.subprocess.Popen") as spawn,
                    mock.patch("harness.rig.machine.QmpClient") as qmp,
                    mock.patch("harness.rig.machine._wait_port"),
                    mock.patch("harness.rig.machine.RspClient") as rsp,
                ):
                    spawn.return_value.poll.side_effect = (None, 0)
                    rsp.return_value.connect.side_effect = failure
                    with self.assertRaises(type(failure)):
                        machine.start()
                    argv = spawn.call_args.args[0]
                    self.assertRegex(argv[argv.index("-gdb")+1], r"^tcp:127\.0\.0\.1:[0-9]+$")
                    spawn.return_value.terminate.assert_called_once()
                    spawn.return_value.wait.assert_called_once()
                    qmp.return_value.close.assert_called_once()
                    rsp.return_value.close.assert_called_once()
                    self.assertTrue(spawn.call_args.kwargs["stderr"].closed)
                    self.assertIsNone(machine.gdb_port)
                    self.assertIsNone(machine._proc)
                    self.assertNotIn(machine, _LIVE)
                    spawn.return_value.kill.assert_not_called()

    def test_interrupt_during_teardown_still_kills_child(self):
        with tempfile.TemporaryDirectory() as root:
            machine = Machine(MachineConfig(), root)
            process = machine._proc = mock.Mock()
            process.poll.return_value = None
            process.returncode = None
            def reap(_timeout):
                if process.wait.call_count == 1:
                    raise KeyboardInterrupt()
                process.returncode = -9
                return -9
            process.wait.side_effect = reap
            _LIVE.add(machine)
            with self.assertRaises(KeyboardInterrupt):
                machine.stop()
            process.kill.assert_called_once()
            self.assertEqual(process.wait.call_count, 2)
            self.assertIsNone(machine._proc)
            self.assertNotIn(machine, _LIVE)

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
