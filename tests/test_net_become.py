"""A quiesced NIC record crosses a real local world transition."""

from __future__ import annotations

import os
import socket
import struct
import time
import unittest

from harness.become import CapsuleKind, ContinuationCapsule, WorldDescriptor
from harness.devices.virtio_net import NET_CONTINUATION_BYTES, VirtioNet, VirtioNetContinuation
from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol.schema import Nak, Priv, vec_plic
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.verbs.api import RouteTarget, VerbError

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")
DRIVER = os.path.join(REPO, "build", "recipes", "virtio-net.elf")
CONSUMER = os.path.join(REPO, "build", "workloads", "ether-echo.elf")
CONSTRUCTOR = os.path.join(REPO, "build", "workloads", "constructor-net.elf")

GUEST_MAC = b"\x52\x54\x00\x12\x34\x56"
HOST_MAC = b"\x52\x54\x00\x65\x43\x21"

RING_MAGIC = 0x3147_4E49_5257_5850
RING_CAPACITY = 8
RING_STRIDE = 2048
RING_BYTES = 0x4040
RING_PRODUCER = 24

OLD_RX_QUEUE = 0x8140_0000
OLD_TX_QUEUE = 0x8140_4000
OLD_RX_BUFFERS = 0x8141_0000
OLD_TX_BUFFERS = 0x8142_0000
OLD_RX_RING = 0x8160_0000
OLD_TX_RING = 0x8160_5000
SHARED_CELL = OLD_RX_RING | 16
OLD_DRIVER_STACK = 0x8170_0000
OLD_CONSUMER_STACK = 0x8171_0000
NEW_CONSUMER_STACK = 0x8172_0000

SUCCESSOR_BASE = 0x8040_0000
SUCCESSOR_BYTES = 0x2_0000
RECOVERY_BASE = 0x8042_0000
RECOVERY_BYTES = 0x2_0000
BUILDER_BYTES = 0x4_0000
SUCCESSOR_CELL = SUCCESSOR_BASE | 17
RECOVERY_CELL = RECOVERY_BASE | 17
BUILDER_CELL = SUCCESSOR_BASE | 18

IMAGE_SRC = RECOVERY_BASE + 0x4000
CONTINUATION_SRC = RECOVERY_BASE + 0xF000
DESCRIPTOR_ADDR = RECOVERY_BASE + 0xF100
STATUS_ADDR = RECOVERY_BASE + 0xF200
CONFIG_ADDR = RECOVERY_BASE + 0xF300

CAPSULE_ADDR = SUCCESSOR_BASE + 0x1_7000

CONTROL_QUIESCE = 1
CONTROL_QUIESCED = 2

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
needs_images = unittest.skipUnless(
    all(os.path.exists(path) for path in (GATE, DRIVER, CONSUMER, CONSTRUCTOR)),
    "build gate, virtio-net, ether-echo, and constructor-net first",
)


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
    return _recv_exact(sock, length)


@needs_qemu
@needs_images
class TestVirtioNetBecome(unittest.TestCase):
    def _wait_word(
        self,
        rig: GatePortRig,
        address: int,
        predicate,
        message: str,
        timeout: float = 5.0,
    ) -> int:
        deadline = time.monotonic() + timeout
        value = 0
        while time.monotonic() < deadline:
            value = struct.unpack("<Q", rig.peek(address, 8))[0]
            if predicate(value):
                return value
            time.sleep(0.01)
        self.fail(f"{message}: last value 0x{value:x}")

    def _wait_ring_empty(self, rig: GatePortRig, base: int) -> tuple[int, int]:
        deadline = time.monotonic() + 3.0
        pair = (0, 0)
        while time.monotonic() < deadline:
            pair = struct.unpack("<2Q", rig.peek(base + RING_PRODUCER, 16))
            if pair[0] == pair[1]:
                return pair
            time.sleep(0.01)
        self.fail(f"ring at 0x{base:x} did not drain: {pair}")

    def test_local_successor_consumes_the_nic_capsule_and_keeps_sequences(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        rig = GatePortRig.launch(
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
        self.addCleanup(rig.close)
        listener.settimeout(3.0)
        peer, _ = listener.accept()
        peer.settimeout(3.0)
        self.addCleanup(peer.close)

        hello = rig.hello()
        total = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(rig.peek_chunked(hello.dtb_addr, total)).summary()
        probes = VirtioNet.find(rig, summary)
        self.assertEqual(len(probes), 1)
        mmio = probes[0].base
        node = next(
            dev
            for dev in summary["devices"]
            if any(base == mmio for base, _ in (dev.get("reg") or []))
        )
        irq = node["interrupts"][0]
        plic = next(
            dev
            for dev in summary["devices"]
            if "riscv,plic0" in (dev.get("compatible") or [])
        )["reg"][0][0]

        driver = ElfImage.from_file(DRIVER)
        consumer = ElfImage.from_file(CONSUMER)
        constructor = ElfImage.from_file(CONSTRUCTOR)
        for image in (driver, consumer):
            for address, data in image.load_plan():
                rig.poke_chunked(address, data)

        ring_header = struct.pack(
            "<8Q", RING_MAGIC, RING_CAPACITY, RING_STRIDE, 0, 0, 0, 0, 0
        )
        ring = ring_header + bytes(RING_BYTES - len(ring_header))
        rig.poke_chunked(OLD_RX_RING, ring)
        rig.poke_chunked(OLD_TX_RING, ring)
        claim = plic + 0x20_0000 + 0x1000 * (2 * 1 + 1) + 4
        rig.poke(
            driver.symbols["CONFIG"],
            struct.pack(
                "<9Q",
                mmio,
                claim,
                OLD_RX_QUEUE,
                OLD_TX_QUEUE,
                OLD_RX_BUFFERS,
                OLD_TX_BUFFERS,
                OLD_RX_RING,
                OLD_TX_RING,
                0,
            ),
        )
        rig.poke(consumer.symbols["CONFIG"], struct.pack("<2Q", OLD_RX_RING, OLD_TX_RING))
        rig.route(vec_plic(irq), RouteTarget.direct(driver.symbols["_net_reflex"], Priv.S))

        word_offset = 4 * (irq // 32)
        bit = 1 << (irq % 32)
        for hart in range(hello.nharts):
            context = 2 * hart + 1
            enable = plic + 0x2000 + 0x80 * context + word_offset
            current = struct.unpack("<I", rig.peek(enable, 4))[0]
            rig.poke(
                enable,
                struct.pack("<I", current | bit if hart == 1 else current & ~bit),
            )

        rig.run(2, consumer.symbols["_ether_echo_start"], {"sp": OLD_CONSUMER_STACK}, Priv.S)
        rig.run(1, driver.symbols["_net_start"], {"sp": OLD_DRIVER_STACK}, Priv.S)
        self._wait_word(
            rig, driver.symbols["STATS"], lambda value: value == 1, "old driver not ready"
        )

        before = GUEST_MAC + HOST_MAC + b"\x88\xb5" + b"before become"
        _peer_send(peer, before)
        self.assertEqual(
            _peer_recv(peer),
            HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"before become",
        )
        rig.park(2)
        old_rx = self._wait_ring_empty(rig, OLD_RX_RING)
        old_tx = self._wait_ring_empty(rig, OLD_TX_RING)

        rig.poke(driver.symbols["CONTROL"], struct.pack("<Q", CONTROL_QUIESCE))
        self._wait_word(
            rig,
            driver.symbols["CONTROL"],
            lambda value: value == CONTROL_QUIESCED,
            "old driver did not quiesce",
        )
        continuation_raw = rig.peek(
            driver.symbols["CONTINUATION"], NET_CONTINUATION_BYTES
        )
        continuation = VirtioNetContinuation.decode(continuation_raw)
        self.assertEqual(
            (continuation.rx_producer, continuation.rx_consumer), old_rx
        )
        self.assertEqual(
            (continuation.tx_producer, continuation.tx_consumer), old_tx
        )
        rig.park(1)
        rig.route(vec_plic(irq), RouteTarget.port())
        # The constructor is confined first, then named: the grant binds the
        # world hart 1 holds at the moment of `prepare`.
        io_cell = mmio | 12
        rig.sysreg("pmpcell", "w", BUILDER_CELL, hart=1)
        rig.sysreg("pmpio", "w", io_cell, hart=1)
        rig.sysreg("pmpshared", "w", SHARED_CELL, hart=1)
        identity = rig.prepare(constructor=1)

        for address, data in constructor.load_plan():
            rig.poke_chunked(address, data)
        image_base, driver_image = driver.flat()
        self.assertEqual(image_base, driver.load_addr)
        self.assertLessEqual(len(driver_image), 0x1000)
        rig.poke_chunked(IMAGE_SRC, driver_image)
        rig.poke(CONTINUATION_SRC, continuation_raw)
        rig.poke(STATUS_ADDR, bytes(8))

        config_offset = driver.symbols["CONFIG"] - driver.load_addr
        entry_offset = driver.entry - driver.load_addr
        config = struct.pack(
            "<5Q4I10QHBBI",
            identity.capability,
            0,
            identity.generation,
            101,
            IMAGE_SRC,
            len(driver_image),
            5_000_000,
            config_offset,
            entry_offset,
            OLD_RX_RING,
            OLD_TX_RING,
            CONTINUATION_SRC,
            mmio,
            SUCCESSOR_CELL,
            RECOVERY_CELL,
            io_cell,
            SHARED_CELL,
            DESCRIPTOR_ADDR,
            STATUS_ADDR,
            2,
            int(Priv.S),
            0,
            0,
        )
        self.assertEqual(len(config), 144)
        rig.poke(CONFIG_ADDR, config)
        rig.run(
            1,
            constructor.symbols["_constructor_net_start"],
            {"a0": CONFIG_ADDR, "sp": RECOVERY_BASE + RECOVERY_BYTES},
            Priv.S,
        )

        new_stats = SUCCESSOR_BASE + (driver.symbols["STATS"] - driver.load_addr)
        self._wait_word(rig, new_stats, lambda value: value == 1, "successor not ready")
        descriptor = WorldDescriptor.decode(rig.peek(DESCRIPTOR_ADDR, 112))
        self.assertEqual(descriptor.io_cell, io_cell)
        self.assertEqual(descriptor.shared_cell, SHARED_CELL)
        self.assertEqual(descriptor.cell, SUCCESSOR_CELL)
        capsule = ContinuationCapsule.decode(
            rig.peek(CAPSULE_ADDR, descriptor.capsule_len)
        )
        device = next(
            section
            for section in capsule.sections
            if section.kind is CapsuleKind.DEVICE_CONTINUATIONS
        )
        self.assertEqual(device.payload, continuation_raw)
        self.assertEqual(VirtioNetContinuation.decode(device.payload), continuation)
        inherited_stats = struct.unpack("<10Q", rig.peek(new_stats, 80))
        self.assertEqual(inherited_stats[2], continuation.nic_rx)
        self.assertEqual(inherited_stats[3], continuation.nic_tx)
        self.assertEqual(inherited_stats[4], continuation.drops)

        with self.assertRaises(VerbError) as duplicate_ack:
            rig.ack(identity.generation)
        self.assertEqual(duplicate_ack.exception.reason, Nak.BAD_STATE)
        rig.finalize(identity.generation)
        rig.poke(
            consumer.symbols["CONFIG"], struct.pack("<2Q", OLD_RX_RING, OLD_TX_RING)
        )
        rig.poke(consumer.symbols["STATS"], bytes(32))
        rig.run(
            3,
            consumer.symbols["_ether_echo_start"],
            {"sp": NEW_CONSUMER_STACK},
            Priv.S,
        )
        self._wait_word(
            rig, consumer.symbols["STATS"], lambda value: value == 1, "new policy not ready"
        )

        after = GUEST_MAC + HOST_MAC + b"\x88\xb5" + b"after become"
        _peer_send(peer, after)
        self.assertEqual(
            _peer_recv(peer),
            HOST_MAC + GUEST_MAC + b"\x88\xb5" + b"after become",
        )
        new_rx = self._wait_ring_empty(rig, OLD_RX_RING)
        new_tx = self._wait_ring_empty(rig, OLD_TX_RING)
        self.assertEqual(new_rx, (old_rx[0] + 1, old_rx[1] + 1))
        self.assertEqual(new_tx, (old_tx[0] + 1, old_tx[1] + 1))


if __name__ == "__main__":
    unittest.main()
