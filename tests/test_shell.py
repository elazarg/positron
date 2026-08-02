"""Acceptance test for the first genuinely interactive POSITRON shell."""

from __future__ import annotations

import os
import struct
import unittest

from tests.test_http import (
    GUEST_IP,
    GUEST_MAC,
    HOST_IP,
    HOST_MAC,
    TCP_ACK,
    TCP_PSH,
    TCP_SYN,
    _NetworkServiceCase,
    _arp_request,
    _parse_tcp,
    _peer_recv,
    _peer_send,
    _tcp_frame,
    needs_qemu,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")
DRIVER = os.path.join(REPO, "build", "recipes", "virtio-net.elf")
SHELL = os.path.join(REPO, "build", "workloads", "shell.elf")
SHELL_PORT = 2323

GREETING = b"POSITRON native shell\r\nType 'help' for commands.\r\npositron> "
ID_RESULT = b"positron native shell; no kernel ABI\r\npositron> "
ECHO_RESULT = b"embodied and awake\r\npositron> "

needs_shell = unittest.skipUnless(
    all(os.path.exists(path) for path in (GATE, DRIVER, SHELL)),
    "build gate, recipes/virtio-net, and workloads/shell first",
)


@needs_qemu
@needs_shell
class TestNativeShell(_NetworkServiceCase):
    SERVICE = SHELL
    ENTRY = "_shell_start"
    PORT = SHELL_PORT
    SERVICE_NAME = "shell"

    def _receive_output(
        self,
        expected: bytes,
        client_sequence: int,
        server_sequence: int,
    ) -> int:
        output = bytearray()
        for _attempt in range(8):
            sequence, acknowledgement, _flags, payload = _parse_tcp(
                _peer_recv(self.peer)
            )
            self.assertEqual(acknowledgement, client_sequence)
            if payload:
                self.assertEqual(sequence, server_sequence)
                output += payload
                server_sequence += len(payload)
            if bytes(output) == expected:
                break
        self.assertEqual(bytes(output), expected)
        _peer_send(
            self.peer,
            _tcp_frame(
                client_sequence,
                server_sequence,
                TCP_ACK,
                destination_port=SHELL_PORT,
            ),
        )
        return server_sequence

    def test_prompt_and_commands_run_without_mind_calls(self) -> None:
        driver_before = self._driver_stats()
        shell_before = self._service_stats()

        # No Rig call occurs between ARP and the second command result.
        _peer_send(self.peer, _arp_request())
        arp_reply = _peer_recv(self.peer)
        self.assertEqual(arp_reply[:14], HOST_MAC + GUEST_MAC + b"\x08\x06")
        arp = struct.unpack("!HHBBH6s4s6s4s", arp_reply[14:42])
        self.assertEqual(
            arp,
            (1, 0x0800, 6, 4, 2, GUEST_MAC, GUEST_IP, HOST_MAC, HOST_IP),
        )

        client_sequence = 5000
        _peer_send(
            self.peer,
            _tcp_frame(
                client_sequence,
                0,
                TCP_SYN,
                destination_port=SHELL_PORT,
            ),
        )
        server_sequence, acknowledgement, flags, payload = _parse_tcp(
            _peer_recv(self.peer)
        )
        self.assertEqual(acknowledgement, client_sequence + 1)
        self.assertEqual(flags & (TCP_SYN | TCP_ACK), TCP_SYN | TCP_ACK)
        self.assertEqual(payload, b"")

        client_sequence += 1
        server_sequence += 1
        _peer_send(
            self.peer,
            _tcp_frame(
                client_sequence,
                server_sequence,
                TCP_ACK,
                destination_port=SHELL_PORT,
            ),
        )
        server_sequence = self._receive_output(
            GREETING,
            client_sequence,
            server_sequence,
        )

        command = b"id\r\n"
        _peer_send(
            self.peer,
            _tcp_frame(
                client_sequence,
                server_sequence,
                TCP_PSH | TCP_ACK,
                command,
                destination_port=SHELL_PORT,
            ),
        )
        client_sequence += len(command)
        server_sequence = self._receive_output(
            ID_RESULT,
            client_sequence,
            server_sequence,
        )

        command = b"echo embodied and awake\r\n"
        _peer_send(
            self.peer,
            _tcp_frame(
                client_sequence,
                server_sequence,
                TCP_PSH | TCP_ACK,
                command,
                destination_port=SHELL_PORT,
            ),
        )
        client_sequence += len(command)
        self._receive_output(
            ECHO_RESULT,
            client_sequence,
            server_sequence,
        )

        driver_after = self._driver_stats()
        shell_after = self._service_stats()
        self.assertGreater(driver_after[2] - driver_before[2], 5, "NIC RX")
        self.assertGreater(driver_after[3] - driver_before[3], 4, "NIC TX")
        self.assertEqual(driver_after[4] - driver_before[4], 0, "driver drops")
        self.assertEqual(shell_after[4] - shell_before[4], 0, "malformed ring")
        self.assertEqual(shell_after[5] - shell_before[5], 2, "commands")
        self.assertEqual(shell_after[6] - shell_before[6], 3, "responses")
        self.assertEqual(shell_after[7] - shell_before[7], 1, "connection")
        for event in self.rig.poll_events(0.1):
            self.assertNotIn(event.name, {"irq", "trap"})


if __name__ == "__main__":
    unittest.main()
