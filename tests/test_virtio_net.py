"""The mind-driven virtio-net baseline for M2.

The host peer is a QEMU socket netdev.  Its four-byte big-endian packet framing
belongs to QEMU's test cable, not to the guest device: on the machine side the
operator sees ordinary Ethernet frames in legacy virtio queues.
"""

from __future__ import annotations

import os
import socket
import struct
import time
import unittest

from harness.elf import ElfImage
from harness.devices.virtio_net import (
    DEVICE_ID_NET,
    VIRTIO_MAGIC,
    VirtioNet,
    VirtioNetError,
)
from harness.dtb import Dtb
from harness.protocol.schema import Priv, vec_plic
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.verbs.api import RouteTarget

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")
REFLEX = os.path.join(REPO, "build", "recipes", "virtio-net.elf")

RX_QUEUE = 0x8120_0000
TX_QUEUE = 0x8120_4000
RX_BUFFERS = 0x8121_0000
TX_BUFFERS = 0x8122_0000
GUEST_MAC = b"\x52\x54\x00\x12\x34\x56"
HOST_MAC = b"\x52\x54\x00\x65\x43\x21"

needs_qemu = unittest.skipIf(os.environ.get("MAXWELL_NO_QEMU"), "MAXWELL_NO_QEMU is set")
needs_gate = unittest.skipUnless(os.path.exists(GATE), f"no gate image at {GATE}")


def _recv_exact(sock: socket.socket, length: int) -> bytes:
    out = bytearray()
    while len(out) < length:
        part = sock.recv(length - len(out))
        if not part:
            raise EOFError("QEMU closed the network peer")
        out += part
    return bytes(out)


def _peer_send(sock: socket.socket, frame: bytes) -> None:
    sock.sendall(struct.pack(">I", len(frame)) + frame)


def _peer_recv(sock: socket.socket) -> bytes:
    length = struct.unpack(">I", _recv_exact(sock, 4))[0]
    if length > 65536:
        raise AssertionError(f"implausible QEMU packet length {length}")
    return _recv_exact(sock, length)


@needs_qemu
@needs_gate
class TestVirtioNetBaseline(unittest.TestCase):
    rig: GatePortRig
    peer: socket.socket
    listener: socket.socket
    base: int

    @classmethod
    def setUpClass(cls) -> None:
        cls.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        cls.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        cls.listener.bind(("127.0.0.1", 0))
        cls.listener.listen(1)
        port = cls.listener.getsockname()[1]
        cls.rig = GatePortRig.launch(
            GatePortConfig(
                kernel=GATE,
                machine=MachineConfig(
                    extra_args=(
                        "-netdev",
                        f"socket,id=n0,connect=127.0.0.1:{port}",
                        "-device",
                        "virtio-net-device,netdev=n0,mac=52:54:00:12:34:56",
                    )
                ),
            )
        )
        cls.listener.settimeout(3.0)
        cls.peer, _address = cls.listener.accept()
        cls.peer.settimeout(3.0)

        hello = cls.rig.hello()
        total = int.from_bytes(cls.rig.peek(hello.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(cls.rig.peek_chunked(hello.dtb_addr, total)).summary()
        found = VirtioNet.find(cls.rig, summary)
        if len(found) != 1:
            raise AssertionError(f"expected one virtio-net device, found {found}")
        cls.base = found[0].base

    @classmethod
    def tearDownClass(cls) -> None:
        cls.rig.close()
        cls.peer.close()
        cls.listener.close()

    def setUp(self) -> None:
        self.peer.setblocking(False)
        try:
            while self.peer.recv(65536):
                pass
        except BlockingIOError:
            pass
        finally:
            self.peer.setblocking(True)
            self.peer.settimeout(3.0)

        self.net = VirtioNet(
            self.rig,
            self.base,
            RX_QUEUE,
            TX_QUEUE,
            RX_BUFFERS,
            TX_BUFFERS,
        )
        self.mac = self.net.bring_up()

    def test_discovery_and_mac_are_machine_facts(self):
        probe = VirtioNet.probe(self.rig, self.base)
        self.assertEqual(probe.magic, VIRTIO_MAGIC)
        self.assertEqual(probe.device_id, DEVICE_ID_NET)
        self.assertEqual(self.mac, GUEST_MAC)

    def test_a_frame_leaves_the_machine(self):
        frame = HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"maxwell outbound"
        self.net.send(frame)
        self.assertEqual(_peer_recv(self.peer), frame)

    def test_a_frame_enters_the_machine(self):
        frame = GUEST_MAC + HOST_MAC + b"\x88\xb5" + b"maxwell inbound"
        _peer_send(self.peer, frame)
        self.assertEqual(self.net.receive(), frame)

    def test_invalid_frames_and_uninitialised_use_are_refused(self):
        cold = VirtioNet(
            self.rig,
            self.base,
            RX_QUEUE,
            TX_QUEUE,
            RX_BUFFERS,
            TX_BUFFERS,
        )
        with self.assertRaises(VirtioNetError):
            cold.send(b"\0" * 64)
        with self.assertRaises(VirtioNetError):
            self.net.send(b"short")

    def test_cost_names_why_a_reflex_is_next(self):
        before = self.net.verbs
        frame = HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"x" * 46
        self.net.send(frame)
        self.assertEqual(_peer_recv(self.peer), frame)
        per_frame = self.net.verbs - before
        self.assertGreater(per_frame, 4)
        self.assertLess(per_frame, 24)
        self.assertEqual(self.net.cost()["resident_bytes"], 0)


@needs_qemu
@needs_gate
@unittest.skipUnless(os.path.exists(REFLEX), "build recipes/virtio-net first")
class TestVirtioNetReflex(unittest.TestCase):
    """Once installed, packets cross no port and execute no gate code."""

    HART = 1
    RX_QUEUE = 0x8140_0000
    TX_QUEUE = 0x8140_4000
    RX_BUFFERS = 0x8141_0000
    TX_BUFFERS = 0x8142_0000
    STACK = 0x8150_0000

    @classmethod
    def setUpClass(cls) -> None:
        cls.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        cls.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        cls.listener.bind(("127.0.0.1", 0))
        cls.listener.listen(1)
        port = cls.listener.getsockname()[1]
        cls.rig = GatePortRig.launch(
            GatePortConfig(
                kernel=GATE,
                machine=MachineConfig(
                    extra_args=(
                        "-netdev",
                        f"socket,id=n0,connect=127.0.0.1:{port}",
                        "-device",
                        "virtio-net-device,netdev=n0,mac=52:54:00:12:34:56",
                    )
                ),
            )
        )
        cls.listener.settimeout(3.0)
        cls.peer, _address = cls.listener.accept()
        cls.peer.settimeout(3.0)

        hello = cls.rig.hello()
        total = int.from_bytes(cls.rig.peek(hello.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(cls.rig.peek_chunked(hello.dtb_addr, total)).summary()
        probes = VirtioNet.find(cls.rig, summary)
        if len(probes) != 1:
            raise AssertionError(f"expected one virtio-net device, found {probes}")
        cls.base = probes[0].base
        node = next(
            dev
            for dev in summary["devices"]
            if any(base == cls.base for base, _length in (dev.get("reg") or []))
        )
        cls.irq = node["interrupts"][0]
        plic = next(
            dev for dev in summary["devices"]
            if "riscv,plic0" in (dev.get("compatible") or [])
        )
        cls.plic = plic["reg"][0][0]

        with open(REFLEX, "rb") as handle:
            image = ElfImage.parse(handle.read())
        cls.symbols = image.symbols
        for address, data in image.load_plan():
            cls.rig.poke_chunked(address, data)

        claim = cls.plic + 0x20_0000 + 0x1000 * (2 * cls.HART + 1) + 4
        cls.rig.poke(
            cls.symbols["CONFIG"],
            struct.pack(
                "<6Q",
                cls.base,
                claim,
                cls.RX_QUEUE,
                cls.TX_QUEUE,
                cls.RX_BUFFERS,
                cls.TX_BUFFERS,
            ),
        )
        cls.rig.route(
            vec_plic(cls.irq),
            RouteTarget.direct(cls.symbols["_net_reflex"], Priv.S),
        )
        cls.rig.run(
            cls.HART,
            cls.symbols["_net_start"],
            {"sp": cls.STACK},
            Priv.S,
        )
        cls._wait_ready()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.rig.park(cls.HART)
        except Exception:
            pass
        cls.rig.close()
        cls.peer.close()
        cls.listener.close()

    @classmethod
    def _stats(cls) -> tuple[int, ...]:
        return struct.unpack("<7Q", cls.rig.peek(cls.symbols["STATS"], 7 * 8))

    @classmethod
    def _wait_ready(cls) -> None:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            stats = cls._stats()
            if stats[1]:
                raise AssertionError(f"virtio-net reflex failed with code {stats[1]}")
            if stats[0]:
                return
            time.sleep(0.01)
        raise AssertionError("virtio-net reflex did not become ready")

    def test_packets_echo_with_the_mind_and_gate_off_the_path(self):
        count = 32
        before = self._stats()
        # No Rig call occurs inside this window. QEMU's host peer talks directly
        # to the installed RX/TX queues while the operator is idle.
        for sequence in range(count):
            payload = struct.pack("<I", sequence) + b" reflex packet"
            incoming = GUEST_MAC + HOST_MAC + b"\x88\xb5" + payload
            expected = HOST_MAC + GUEST_MAC + b"\x88\xb5" + payload
            _peer_send(self.peer, incoming)
            self.assertEqual(_peer_recv(self.peer), expected)

        after = self._stats()
        self.assertEqual(after[2] - before[2], count, "received frames")
        self.assertEqual(after[3] - before[3], count, "transmitted frames")
        self.assertEqual(after[4] - before[4], 0, "drops")
        for event in self.rig.poll_events(0.1):
            self.assertNotIn(event.name, {"irq", "trap"})


if __name__ == "__main__":
    unittest.main()
