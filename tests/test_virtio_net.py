"""The mind-driven virtio-net baseline and split resident transport for M2.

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
    NET_CONTINUATION_BYTES,
    VIRTIO_MAGIC,
    VirtioNet,
    VirtioNetContinuation,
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
CONSUMER = os.path.join(REPO, "build", "workloads", "ether-echo.elf")

RX_QUEUE = 0x8120_0000
TX_QUEUE = 0x8120_4000
RX_BUFFERS = 0x8121_0000
TX_BUFFERS = 0x8122_0000
GUEST_MAC = b"\x52\x54\x00\x12\x34\x56"
HOST_MAC = b"\x52\x54\x00\x65\x43\x21"

RING_MAGIC = 0x3147_4E49_5257_584D
RING_CAPACITY = 8
RING_HEADER = 64
RING_STRIDE = 2048
RING_PAYLOAD = RING_STRIDE - 16
RING_BYTES = RING_HEADER + RING_CAPACITY * RING_STRIDE
RING_PRODUCER = 24
RING_CONSUMER = 32
CONTROL_QUIESCE = 1
CONTROL_QUIESCED = 2
CONTROL_RESUME = 3

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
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
        frame = HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"positron outbound"
        self.net.send(frame)
        self.assertEqual(_peer_recv(self.peer), frame)

    def test_a_frame_enters_the_machine(self):
        frame = GUEST_MAC + HOST_MAC + b"\x88\xb5" + b"positron inbound"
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
@unittest.skipUnless(os.path.exists(CONSUMER), "build workloads/ether-echo first")
class TestVirtioNetReflex(unittest.TestCase):
    """Driver and policy are separate, and neither needs the port per packet."""

    DRIVER_HART = 1
    CONSUMER_HART = 2
    RX_QUEUE = 0x8140_0000
    TX_QUEUE = 0x8140_4000
    RX_BUFFERS = 0x8141_0000
    TX_BUFFERS = 0x8142_0000
    RX_RING = 0x8160_0000
    TX_RING = 0x8160_5000
    DRIVER_STACK = 0x8170_0000
    CONSUMER_STACK = 0x8171_0000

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
        cls.harts = hello.nharts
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
            driver_image = ElfImage.parse(handle.read())
        cls.driver_symbols = driver_image.symbols
        for address, data in driver_image.load_plan():
            cls.rig.poke_chunked(address, data)

        with open(CONSUMER, "rb") as handle:
            consumer_image = ElfImage.parse(handle.read())
        cls.consumer_symbols = consumer_image.symbols
        for address, data in consumer_image.load_plan():
            cls.rig.poke_chunked(address, data)

        ring_header = struct.pack(
            "<8Q",
            RING_MAGIC,
            RING_CAPACITY,
            RING_STRIDE,
            0,
            0,
            0,
            0,
            0,
        )
        ring_image = ring_header + bytes(RING_BYTES - len(ring_header))
        cls.rig.poke_chunked(cls.RX_RING, ring_image)
        cls.rig.poke_chunked(cls.TX_RING, ring_image)

        claim = (
            cls.plic
            + 0x20_0000
            + 0x1000 * (2 * cls.DRIVER_HART + 1)
            + 4
        )
        cls.rig.poke(
            cls.driver_symbols["CONFIG"],
            struct.pack(
                "<9Q",
                cls.base,
                claim,
                cls.RX_QUEUE,
                cls.TX_QUEUE,
                cls.RX_BUFFERS,
                cls.TX_BUFFERS,
                cls.RX_RING,
                cls.TX_RING,
                0,
            ),
        )
        cls.rig.poke(
            cls.consumer_symbols["CONFIG"],
            struct.pack("<2Q", cls.RX_RING, cls.TX_RING),
        )
        cls.rig.route(
            vec_plic(cls.irq),
            RouteTarget.direct(cls.driver_symbols["_net_reflex"], Priv.S),
        )

        # `route` delegates a source machine-wide because its verb intentionally
        # has no hart field. This deployment chooses one queue owner explicitly
        # by narrowing the PLIC enable bit after the route is installed.
        word_offset = 4 * (cls.irq // 32)
        bit = 1 << (cls.irq % 32)
        for hart in range(cls.harts):
            context = 2 * hart + 1
            enable = cls.plic + 0x2000 + 0x80 * context + word_offset
            current = struct.unpack("<I", cls.rig.peek(enable, 4))[0]
            wanted = current | bit if hart == cls.DRIVER_HART else current & ~bit
            cls.rig.poke(enable, struct.pack("<I", wanted))

        cls._start_consumer()
        cls.rig.run(
            cls.DRIVER_HART,
            cls.driver_symbols["_net_start"],
            {"sp": cls.DRIVER_STACK},
            Priv.S,
        )
        cls._wait_driver_ready()

    @classmethod
    def tearDownClass(cls) -> None:
        for hart in (cls.DRIVER_HART, cls.CONSUMER_HART):
            try:
                cls.rig.park(hart)
            except Exception:
                pass
        cls.rig.close()
        cls.peer.close()
        cls.listener.close()

    @classmethod
    def _driver_stats(cls) -> tuple[int, ...]:
        return struct.unpack(
            "<10Q", cls.rig.peek(cls.driver_symbols["STATS"], 10 * 8)
        )

    @classmethod
    def _consumer_stats(cls) -> tuple[int, ...]:
        return struct.unpack(
            "<4Q", cls.rig.peek(cls.consumer_symbols["STATS"], 4 * 8)
        )

    @classmethod
    def _start_consumer(cls) -> None:
        cls.rig.run(
            cls.CONSUMER_HART,
            cls.consumer_symbols["_ether_echo_start"],
            {"sp": cls.CONSUMER_STACK},
            Priv.S,
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            stats = cls._consumer_stats()
            if stats[1]:
                raise AssertionError(f"ether-echo failed with code {stats[1]}")
            if stats[0]:
                return
            time.sleep(0.01)
        raise AssertionError("ether-echo did not become ready")

    @classmethod
    def _wait_driver_ready(cls) -> None:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            stats = cls._driver_stats()
            if stats[1]:
                raise AssertionError(f"virtio-net reflex failed with code {stats[1]}")
            if stats[0]:
                return
            time.sleep(0.01)
        raise AssertionError("virtio-net reflex did not become ready")

    @classmethod
    def _ring_counters(cls, base: int) -> tuple[int, int]:
        raw = cls.rig.peek(base + RING_PRODUCER, 16)
        return struct.unpack("<2Q", raw)

    @classmethod
    def _wait_counter(cls, base: int, offset: int, want: int) -> None:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            got = struct.unpack("<Q", cls.rig.peek(base + offset, 8))[0]
            if got == want:
                return
            time.sleep(0.01)
        raise AssertionError(
            f"ring counter +0x{offset:x} did not reach {want}"
        )

    def _assert_peer_silent(self, seconds: float = 0.15) -> None:
        self.peer.settimeout(seconds)
        try:
            with self.assertRaises(socket.timeout):
                self.peer.recv(1)
        finally:
            self.peer.settimeout(3.0)

    @classmethod
    def _wait_control(cls, want: int) -> None:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            got = struct.unpack(
                "<Q", cls.rig.peek(cls.driver_symbols["CONTROL"], 8)
            )[0]
            if got == want:
                return
            time.sleep(0.01)
        raise AssertionError(f"virtio-net control did not reach {want}")

    def test_driver_buffers_while_policy_is_parked(self):
        self.rig.park(self.CONSUMER_HART)
        producer, consumer = self._ring_counters(self.RX_RING)
        self.assertEqual(producer, consumer)

        payload = b"policy is separate"
        incoming = GUEST_MAC + HOST_MAC + b"\x88\xb5" + payload
        expected = HOST_MAC + GUEST_MAC + b"\x88\xb5" + payload
        _peer_send(self.peer, incoming)
        self._wait_counter(self.RX_RING, RING_PRODUCER, producer + 1)
        self._assert_peer_silent()

        # Restarting policy drains the already-published frame without touching
        # the NIC configuration or queue state.
        self._start_consumer()
        self.assertEqual(_peer_recv(self.peer), expected)
        self._wait_counter(self.RX_RING, RING_CONSUMER, producer + 1)

    def test_malformed_tx_is_dropped_before_dma(self):
        self.rig.park(self.CONSUMER_HART)
        producer, consumer = self._ring_counters(self.TX_RING)
        self.assertEqual(producer, consumer)
        before = self._driver_stats()

        slot = self.TX_RING + RING_HEADER + (producer % RING_CAPACITY) * RING_STRIDE
        self.rig.poke(
            slot,
            struct.pack("<QQ", producer + 1, RING_PAYLOAD + 1),
        )
        self.rig.poke(
            self.TX_RING + RING_PRODUCER,
            struct.pack("<Q", producer + 1),
        )
        self._wait_counter(self.TX_RING, RING_CONSUMER, consumer + 1)
        self._assert_peer_silent()

        after = self._driver_stats()
        self.assertEqual(after[3] - before[3], 0, "malformed frame reached NIC")
        self.assertEqual(after[4] - before[4], 1, "drop was counted")
        self.assertEqual(after[9] - before[9], 1, "ring fault was counted")
        self._start_consumer()

    def test_packets_echo_with_the_mind_and_gate_off_the_path(self):
        count = 32
        driver_before = self._driver_stats()
        consumer_before = self._consumer_stats()
        rx_before = self._ring_counters(self.RX_RING)
        tx_before = self._ring_counters(self.TX_RING)
        # No Rig call occurs inside this window. QEMU's host peer talks directly
        # to the installed driver and policy while the operator is idle.
        for sequence in range(count):
            payload = struct.pack("<I", sequence) + b" reflex packet"
            incoming = GUEST_MAC + HOST_MAC + b"\x88\xb5" + payload
            expected = HOST_MAC + GUEST_MAC + b"\x88\xb5" + payload
            _peer_send(self.peer, incoming)
            self.assertEqual(_peer_recv(self.peer), expected)

        driver_after = self._driver_stats()
        consumer_after = self._consumer_stats()
        rx_after = self._ring_counters(self.RX_RING)
        tx_after = self._ring_counters(self.TX_RING)
        self.assertEqual(driver_after[2] - driver_before[2], count, "NIC RX")
        self.assertEqual(driver_after[3] - driver_before[3], count, "NIC TX")
        self.assertEqual(driver_after[4] - driver_before[4], 0, "drops")
        self.assertEqual(consumer_after[2] - consumer_before[2], count, "policy")
        self.assertEqual(rx_after[0] - rx_before[0], count, "RX publications")
        self.assertEqual(rx_after[1] - rx_before[1], count, "RX releases")
        self.assertEqual(tx_after[0] - tx_before[0], count, "TX publications")
        self.assertEqual(tx_after[1] - tx_before[1], count, "TX releases")
        self.assertEqual(rx_after[0], rx_after[1], "RX ring drained")
        self.assertEqual(tx_after[0], tx_after[1], "TX ring drained")
        for event in self.rig.poll_events(0.1):
            self.assertNotIn(event.name, {"irq", "trap"})

    def test_quiesce_captures_semantics_stops_dma_and_resumes(self):
        self.rig.park(self.CONSUMER_HART)
        rx_before = self._ring_counters(self.RX_RING)
        tx_before = self._ring_counters(self.TX_RING)
        self.assertEqual(tx_before[0], tx_before[1], "TX producer must be stopped")

        self.rig.poke(
            self.driver_symbols["CONTROL"],
            struct.pack("<Q", CONTROL_QUIESCE),
        )
        self._wait_control(CONTROL_QUIESCED)
        continuation_raw = self.rig.peek(
            self.driver_symbols["CONTINUATION"], NET_CONTINUATION_BYTES
        )
        continuation = VirtioNetContinuation.decode(continuation_raw)
        self.assertEqual(continuation.encode(), continuation_raw)
        damaged = bytearray(continuation_raw)
        damaged[40] ^= 1
        with self.assertRaises(VirtioNetError):
            VirtioNetContinuation.decode(bytes(damaged))
        self.assertNotEqual(continuation.features, 0)
        self.assertEqual(continuation.mac, GUEST_MAC)
        self.assertEqual(
            (continuation.rx_producer, continuation.rx_consumer), rx_before
        )
        self.assertEqual(
            (continuation.tx_producer, continuation.tx_consumer), tx_before
        )
        self.assertEqual(
            struct.unpack("<I", self.rig.peek(self.base + 0x70, 4))[0],
            0,
            "virtio status zero is the legacy device reset/DMA boundary",
        )

        rx_used = self.RX_QUEUE + 0x1000 + 2
        used_before = self.rig.peek(rx_used, 2)
        paused = GUEST_MAC + HOST_MAC + b"\x88\xb5" + b"during quiescence"
        _peer_send(self.peer, paused)
        time.sleep(0.1)
        self.assertEqual(self.rig.peek(rx_used, 2), used_before, "DMA continued after reset")

        self.rig.poke(
            self.driver_symbols["CONTROL"],
            struct.pack("<Q", CONTROL_RESUME),
        )
        self._wait_control(0)
        self._wait_driver_ready()
        self._start_consumer()

        fresh = GUEST_MAC + HOST_MAC + b"\x88\xb5" + b"after resume"
        expected_fresh = HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"after resume"
        expected_paused = HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"during quiescence"
        _peer_send(self.peer, fresh)
        echoes = []
        for _ in range(2):
            try:
                echoes.append(_peer_recv(self.peer))
            except socket.timeout:
                break
            if expected_fresh in echoes:
                break
        self.assertIn(expected_fresh, echoes)
        self.assertTrue(all(frame in (expected_paused, expected_fresh) for frame in echoes))


if __name__ == "__main__":
    unittest.main()
