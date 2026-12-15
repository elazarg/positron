"""Exercise the removable x64 image without firmware, emulation or a drive."""
from hashlib import sha256
import struct
import unittest

from tools import x86_media as media


def loader():
    """Small PE32+ image with one executable section spanning two sectors."""
    app = bytearray(1536)
    app[:2] = b"MZ"
    struct.pack_into("<I", app, 60, 128)
    struct.pack_into("<4sHH12xHH", app, 128, b"PE\0\0", 0x8664, 1, 240, 0x22)
    struct.pack_into("<H14xI", app, 152, 0x20b, 4096)
    struct.pack_into("<QII", app, 152 + 24, 0x400000, 4096, 512)
    struct.pack_into("<II4xH", app, 152 + 56, 8192, 512, 10)
    struct.pack_into("<I", app, 152 + 108, 16)
    struct.pack_into("<8sIIII12xI", app, 392, b".text", 1024, 4096, 1024, 512, 0x60000020)
    app[512:515] = b"\x31\xc0\xc3"
    return bytes(app)


class X86Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.disk = media.build(loader())

    def test_reproducible_boot_file(self):
        self.assertTrue(self.disk == media.build(loader()))
        info = media.verify(self.disk)
        self.assertEqual(info["efi_sha256"], sha256(loader()).hexdigest())
        self.assertEqual(info["image_sha256"], sha256(self.disk).hexdigest())
        self.assertEqual(info["path"], "EFI/BOOT/BOOTX64.EFI")
        self.assertEqual(info["efi_bytes"], len(loader()))
        self.assertNotEqual(info["disk_guid"], info["partition_guid"])

    def test_malformed_or_incompatible_pe(self):
        for bad in (b"", loader()[:300], loader()[:-1]):
            with self.assertRaises(ValueError):
                media.build(bad)
        for offset, value in ((0, 0), (60, 0xff), (128, 1), (133, 0xaa), (134, 0),
                              (148, 0), (153, 1), (169, 0), (185, 0), (189, 3), (220, 3),
                              (260, 255), (392 + 21, 18), (392 + 39, 0)):
            app = bytearray(loader())
            app[offset] = value
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                media.build(bytes(app))

    def test_reject_damage_to_gpt_and_reserved_space(self):
        for short in (b"", self.disk[:-1]):
            with self.assertRaises(ValueError):
                media.verify(short)
        disk = bytearray(self.disk)
        for offset in (446, 510, 512, 1024, -33*512, -512+16, -1, 1000 * 512):
            disk[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                media.verify(disk)
            disk[offset] ^= 1

    def test_fat_copies_boot_record_path_and_payload(self):
        disk = bytearray(self.disk)
        esp = media.ESP_FIRST * 512
        root = media.ROOT_LBA * 512
        first = esp + media.RESERVED * 512
        second = first + media.FAT_SECTORS * 512
        for offset in (esp+13, esp+512, esp+6*512, esp+7*512, first+20, second+20,
                       root+32, root+512+64, root+1024+64, root+1536+514, root+8*512):
            disk[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                media.verify(disk)
            disk[offset] ^= 1
        # Two identical FAT copies can still encode a cycle.
        for table in (first, second):
            struct.pack_into("<I", disk, table + 6*4, 5)
        with self.assertRaisesRegex(ValueError, "chain"):
            media.verify(disk)


if __name__ == "__main__":
    unittest.main()
