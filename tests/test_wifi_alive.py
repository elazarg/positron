"""Synthetic 9560 file and event cases. CI needs only a C compiler."""

import platform
import shutil
import struct
import tempfile
import unittest

from bench import wifi_alive as wifi

PCI = (0xa3708086, 0x02800010, 0x15521a56)


def tlv(kind, data):
    return struct.pack("<II", kind, len(data)) + data + bytes(-len(data) % 4)


def fixture():
    version = struct.pack("<III", 46, 0x7e3e4b69, 0)
    data = bytearray(b"\0\0\0\0IWL\n" + bytes(64) + version + bytes(4))
    data += tlv(36, version) + tlv(27, struct.pack("<I", 2)) + tlv(48, bytes([1, 0, 99, 3]))
    data += tlv(19, struct.pack("<II", 0xffffcccc, 0))
    data += tlv(55, b"odd")
    for index, (dest, size) in enumerate((
        (0x404000, 712), (0x800000, 96704), (0, 152988), (0x456000, 113980),
        (0x410000, 28928), (0x405000, 696), (0xc0080000, 65536),
        (0xc0880000, 32768), (0x80448000, 56208),
    )):
        data += tlv(20, struct.pack("<I", dest) + bytes([index + 1]) * size)
    data += tlv(0, bytes(1519568 - len(data) - 8))
    return bytes(data)


@unittest.skipUnless(platform.machine() == "x86_64" and shutil.which("cc"),
                     "freestanding test requires x86-64 and cc")
class Startup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            cls.driver = wifi.compile_driver(tmp)
        cls.image = fixture()

    def model(self, **kw):
        return wifi.Model(self.driver, kw.pop("image", self.image), kw.pop("pci", PCI), **kw)

    def test_reassembled_bytes_and_status(self):
        model = self.model()
        sections, chunks, masks = model.transfer()
        self.assertEqual(sections, list(wifi.expected(self.image)))
        self.assertEqual(chunks, 138)
        self.assertEqual(masks, [1, 3, 7, 15, 31, 63, 127, 255, 511])
        self.assertEqual(model.s.ticket, 150)
        self.assertEqual(model.step(wifi.RX, packet=wifi.alive()), wifi.ALIVE)
        self.assertEqual(model.step(wifi.FAILURE), wifi.ALIVE)

    def test_wrong_board_and_invalid_dma_page(self):
        for index in range(3):
            pci = list(PCI)
            pci[index] ^= 1
            self.assertEqual(self.model(pci=pci).s.state, wifi.BAD_BOARD)
        for options in (dict(bus=0), dict(bus=1 << 36), dict(bus=wifi.BUS + 1),
                        dict(capacity=4095), dict(capacity=8192)):
            model = self.model(**options)
            self.assertEqual(model.s.state, wifi.BAD_PAGE)
            self.assertEqual(model.page.raw, b"X" * 4096)
        self.assertEqual(self.model(bus=(1 << 36) - 4096).s.state, wifi.TRANSFER)

    def test_validate_entire_file_before_first_transfer(self):
        last = self.image.index(struct.pack("<I", 0x80448000))
        for offset, value in ((4, 0), (72, 0), (92, 0xffffffff), (96, 42), (116, 1),
                              (128, 0x04000001), (last, 0x404000), (last - 8, 19),
                              (last - 4, 0), (last + 4 + 56208, 25)):
            with self.subTest(offset=offset):
                data = bytearray(self.image)
                struct.pack_into("<I", data, offset, value)
                model = self.model(image=bytes(data))
                self.assertEqual(model.s.state, wifi.BAD_IMAGE)
                self.assertEqual(model.page.raw, b"X" * 4096)
        self.assertEqual(self.model(image=self.image[:-1]).s.state, wifi.BAD_IMAGE)

    def test_timeout_ticket_and_error_are_terminal(self):
        model = self.model()
        self.assertEqual(model.step(ms=4999), wifi.STATUS_OR)
        self.assertEqual(model.step(ticket=1), wifi.BAD_EVENT)
        self.assertEqual(model.step(), wifi.BAD_EVENT)
        self.assertEqual(self.model().step(wifi.RX, packet=wifi.alive()), wifi.BAD_EVENT)
        model = self.model()
        self.assertEqual(model.step(wifi.TICK, ms=4999), wifi.TRANSFER)
        self.assertEqual(model.step(ms=5000), wifi.TIMEOUT)
        self.assertEqual(model.step(), wifi.TIMEOUT)
        self.assertEqual(model.s.ticket, 1)
        model = self.model()
        self.assertEqual(model.step(wifi.TICK, ms=2), wifi.TRANSFER)
        self.assertEqual(model.step(ms=1), wifi.TIMEOUT)
        model = self.model()
        self.assertEqual(model.step(wifi.FAILURE), wifi.IO_ERROR)
        self.assertEqual(model.step(), wifi.IO_ERROR)

    def test_only_complete_unsolicited_v3_alive_counts(self):
        good = wifi.alive()
        for packet, expected in (
            (b"", wifi.BAD_FRAME), (good[:-1], wifi.BAD_FRAME), (good + b"x", wifi.BAD_FRAME),
            (bytes([71]) + good[1:-1], wifi.BAD_FRAME),
            (good[:7] + b"\0" + good[8:], wifi.BAD_FRAME),
            (wifi.alive(0xdead), wifi.FW_ERROR), (wifi.alive(flags=1), wifi.RF_KILL),
            (good[:3] + b"\x20" + good[4:], wifi.ALIVE),
        ):
            model = self.model()
            model.transfer()
            self.assertEqual(model.step(wifi.RX, packet=packet), expected)
            self.assertEqual(model.step(wifi.RX, packet=good), expected)

    def test_unrelated_notification_cannot_extend_deadline(self):
        model = self.model()
        model.transfer()
        then = model.s.last
        other = bytearray(wifi.alive())
        for byte in (4, 5):
            packet = other.copy()
            packet[byte] ^= 1
            self.assertEqual(model.step(wifi.RX, packet=bytes(packet)), wifi.WAIT_ALIVE)
        self.assertEqual(model.step(wifi.TICK, ms=then + 1999), wifi.WAIT_ALIVE)
        self.assertEqual(model.step(wifi.RX, packet=wifi.alive()), wifi.TIMEOUT)
