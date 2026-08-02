"""Raw-wire acceptance test for POSITRON's first TCP/HTTP workload.

The test-side peer implements only enough ARP, IPv4, and TCP to speak to the
guest.  During the network exchange it talks directly to QEMU's socket netdev:
the gate and the operator are deliberately absent from the packet path.
"""

from __future__ import annotations

import os
import socket
import struct
import time
import unittest

from bench.rawnet import (
    GUEST_IP,
    GUEST_MAC,
    HOST_IP,
    HOST_MAC,
    TCP_ACK,
    TCP_PSH,
    TCP_SYN,
    RawHttpPeer,
    arp_request as _arp_request,
    parse_tcp as _parse_tcp,
    peer_recv as _peer_recv,
    peer_send as _peer_send,
    tcp_frame as _tcp_frame,
)
from harness.devices.virtio_net import VirtioNet
from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol.schema import Priv, vec_plic
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.verbs.api import RouteTarget

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")
DRIVER = os.path.join(REPO, "build", "recipes", "virtio-net.elf")
HTTP = os.path.join(REPO, "build", "workloads", "http.elf")

RING_MAGIC = 0x3147_4E49_5257_584D
RING_CAPACITY = 8
RING_STRIDE = 2048
RING_BYTES = 64 + RING_CAPACITY * RING_STRIDE

OK_RESPONSE = (
    b"HTTP/1.1 200 OK\r\n"
    b"Content-Length: 19\r\n"
    b"Content-Type: text/plain\r\n"
    b"Connection: close\r\n"
    b"\r\n"
    b"hello from positron\n"
)

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
needs_images = unittest.skipUnless(
    all(os.path.exists(path) for path in (GATE, DRIVER, HTTP)),
    "build gate, recipes/virtio-net, and workloads/http first",
)


class _NetworkServiceCase(unittest.TestCase):
    """Install one Ethernet-ring service behind the resident NIC owner."""

    SERVICE: str
    ENTRY: str
    PORT: int
    SERVICE_NAME: str
    DRIVER_HART = 1
    SERVICE_HART = 2
    RX_QUEUE = 0x8140_0000
    TX_QUEUE = 0x8140_4000
    RX_BUFFERS = 0x8141_0000
    TX_BUFFERS = 0x8142_0000
    RX_RING = 0x8160_0000
    TX_RING = 0x8160_5000
    DRIVER_STACK = 0x8170_0000
    SERVICE_STACK = 0x8171_0000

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
            device
            for device in summary["devices"]
            if any(cls.base == base for base, _length in (device.get("reg") or []))
        )
        cls.irq = node["interrupts"][0]
        plic = next(
            device
            for device in summary["devices"]
            if "riscv,plic0" in (device.get("compatible") or [])
        )
        cls.plic = plic["reg"][0][0]
        clint = next(
            device
            for device in summary["devices"]
            if "riscv,clint0" in (device.get("compatible") or [])
        )
        cls.mtime = clint["reg"][0][0] + 0xBFF8
        cls.timebase_hz = summary["timebase_hz"]

        with open(DRIVER, "rb") as handle:
            driver_image = ElfImage.parse(handle.read())
        cls.driver_symbols = driver_image.symbols
        for address, data in driver_image.load_plan():
            cls.rig.poke_chunked(address, data)

        with open(cls.SERVICE, "rb") as handle:
            service_image = ElfImage.parse(handle.read())
        cls.service_symbols = service_image.symbols
        for address, data in service_image.load_plan():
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
            cls.service_symbols["CONFIG"],
            struct.pack(
                "<9Q",
                cls.RX_RING,
                cls.TX_RING,
                int.from_bytes(GUEST_MAC, "little"),
                int.from_bytes(GUEST_IP, "little"),
                24,
                cls.PORT,
                cls.mtime,
                cls.timebase_hz,
                0x4D_41_58_57_45_4C_4C,
            ),
        )
        cls.rig.route(
            vec_plic(cls.irq),
            RouteTarget.direct(cls.driver_symbols["_net_reflex"], Priv.S),
        )

        word_offset = 4 * (cls.irq // 32)
        bit = 1 << (cls.irq % 32)
        for hart in range(cls.harts):
            context = 2 * hart + 1
            enable = cls.plic + 0x2000 + 0x80 * context + word_offset
            current = struct.unpack("<I", cls.rig.peek(enable, 4))[0]
            wanted = current | bit if hart == cls.DRIVER_HART else current & ~bit
            cls.rig.poke(enable, struct.pack("<I", wanted))

        cls.rig.run(
            cls.SERVICE_HART,
            cls.service_symbols[cls.ENTRY],
            {"sp": cls.SERVICE_STACK},
            Priv.S,
        )
        cls.rig.run(
            cls.DRIVER_HART,
            cls.driver_symbols["_net_start"],
            {"sp": cls.DRIVER_STACK},
            Priv.S,
        )
        cls._wait_ready()

    @classmethod
    def tearDownClass(cls) -> None:
        for hart in (cls.DRIVER_HART, cls.SERVICE_HART):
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
    def _service_stats(cls) -> tuple[int, ...]:
        return struct.unpack(
            "<8Q", cls.rig.peek(cls.service_symbols["STATS"], 8 * 8)
        )

    @classmethod
    def _wait_ready(cls) -> None:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            driver = cls._driver_stats()
            service = cls._service_stats()
            if driver[1]:
                raise AssertionError(f"virtio-net reflex failed with code {driver[1]}")
            if service[1]:
                raise AssertionError(
                    f"{cls.SERVICE_NAME} failed with code {service[1]}"
                )
            if driver[0] and service[0]:
                return
            time.sleep(0.01)
        raise AssertionError(
            f"virtio-net/{cls.SERVICE_NAME} pair did not become ready"
        )


@needs_qemu
@needs_images
class TestStaticHttp(_NetworkServiceCase):
    SERVICE = HTTP
    ENTRY = "_http_start"
    PORT = 80
    SERVICE_NAME = "http"

    def test_static_http_over_raw_ethernet_without_mind_calls(self) -> None:
        driver_before = self._driver_stats()
        http_before = self._service_stats()

        # No Rig call occurs until the complete response has crossed the wire.
        result = RawHttpPeer(self.peer).get()
        self.assertEqual(result.response, OK_RESPONSE)
        self.assertGreater(result.latency_ns, 0)

        driver_after = self._driver_stats()
        http_after = self._service_stats()
        self.assertGreater(driver_after[2] - driver_before[2], 3, "NIC RX")
        self.assertGreater(driver_after[3] - driver_before[3], 2, "NIC TX")
        self.assertEqual(driver_after[4] - driver_before[4], 0, "driver drops")
        self.assertEqual(http_after[4] - http_before[4], 0, "malformed ring")
        self.assertEqual(http_after[5] - http_before[5], 1, "HTTP request")
        self.assertEqual(http_after[6] - http_before[6], 1, "HTTP response")
        self.assertEqual(http_after[7] - http_before[7], 1, "TCP connection")
        for event in self.rig.poll_events(0.1):
            self.assertNotIn(event.name, {"irq", "trap"})


if __name__ == "__main__":
    unittest.main()
