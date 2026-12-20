"""The USB updater operates on a dedicated, provisioned FAT volume only."""

import json
import os
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from tools import touch_media as media


class Media(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.files = {
            media.PUBLIC: b"public",
            media.BOOT: b"reviewed",
            f"{media.SUPPORT}/START.PIX": b"art",
            "START-HERE.txt": b"guide",
            "SHA256SUMS": b"public file list",
        }
        self.pairing = bytes(range(16))
        self.enterContext(
            patch.object(media.x86_ble, "private_key", return_value=self.pairing)
        )
        for name, data in {
            media.PUBLIC: b"public",
            media.PRIVATE: self.pairing,
            media.BOOT: b"old",
            f"{media.SUPPORT}/TOUCH1.EFI": b"legacy",
            f"{media.SUPPORT}/WIFI.UC": b"other",
            "POSITRON/START-HERE.txt": b"stale",
            "POSITRON/runtime/other.efi": b"legacy",
            "POSITRON/BLE/script.py": b"stale",
            "System Volume Information/metadata": b"system",
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.enterContext(
            patch.object(
                media, "previous_receivers", return_value={sha256(b"old").hexdigest()}
            )
        )

    def snapshot(self):
        return {
            str(f.relative_to(self.root)): f.read_bytes()
            for f in self.root.rglob("*")
            if f.is_file()
        }

    def test_install_retires_old_kit_and_keeps_provisioning(self):
        prior = (self.root / media.PRIVATE).stat().st_ino
        report = media.install(self.root, self.files)
        self.assertEqual(report["efi_files"], 1)
        self.assertEqual(
            self.snapshot(),
            self.files
            | {
                media.PRIVATE: self.pairing,
                "System Volume Information/metadata": b"system",
            },
        )
        self.assertEqual((self.root / media.PRIVATE).stat().st_ino, prior)
        with patch.object(media.os, "replace") as replace:
            self.assertEqual(media.install(self.root, self.files), report)
            replace.assert_not_called()

    def test_mismatch_fails_before_writing(self):
        for name in (media.PRIVATE, media.PUBLIC, media.BOOT):
            with self.subTest(name=name):
                path = self.root / name
                old = path.read_bytes()
                path.write_bytes(b"mismatch")
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    media.install(self.root, self.files)
                self.assertEqual(self.snapshot(), before)
                path.write_bytes(old)

    def test_direct_readback_handles_empty_and_unaligned_file_lengths(self):
        path = self.root / "sample"
        for size in (0, 1, 511, 512, 1 << 20, (2 << 20) + 37):
            with self.subTest(size=size):
                data = bytes(range(251)) * (size // 251) + bytes(range(size % 251))
                path.write_bytes(data)
                with patch.object(os, "open", wraps=os.open) as opened:
                    self.assertEqual(media.readback(path), data)
                self.assertEqual(opened.call_count, 1)
                self.assertTrue(opened.call_args.args[1] & os.O_DIRECT)

    def test_no_buffered_fallback_if_direct_io_unavailable(self):
        before = self.snapshot()
        with (
            patch.object(os, "open", side_effect=OSError("unsupported")),
            self.assertRaisesRegex(OSError, "Direct readback failed"),
        ):
            media.install(self.root, self.files)
        self.assertEqual(self.snapshot(), before)

    def test_direct_staging_failure_preserves_original_and_retires_temp(self):
        path = self.root / media.BOOT
        before = self.snapshot()
        read = os.readv
        for fault in ("short", "corrupt"):

            def readback(fd, blocks, *, fault=fault):
                count = read(fd, blocks)
                if count == len(b"old"):
                    return count
                if fault == "short":
                    return count - 1
                blocks[0][0] ^= 1
                return count

            with (
                self.subTest(fault=fault),
                patch.object(os, "readv", side_effect=readback),
                self.assertRaisesRegex(ValueError, "Short|Staged copy"),
            ):
                media.replace(path, self.files[media.BOOT])
            self.assertEqual(self.snapshot(), before)

    def test_interruption_keeps_previous_default_and_cleans_temporary(self):
        replace = os.replace

        def interrupted(src, dst):
            if dst == self.root / media.BOOT:
                raise OSError("interrupted")
            replace(src, dst)

        with (
            patch.object(media.os, "replace", side_effect=interrupted),
            self.assertRaises(OSError),
        ):
            media.install(self.root, self.files)
        self.assertEqual((self.root / media.BOOT).read_bytes(), b"old")
        self.assertTrue((self.root / "POSITRON/runtime/other.efi").exists())
        self.assertEqual(
            list((self.root / "EFI/BOOT").iterdir()), [self.root / media.BOOT]
        )
        self.assertEqual(media.install(self.root, self.files)["efi_files"], 1)

    def test_verify_rejects_drift_and_a_second_loader(self):
        media.install(self.root, self.files)
        extra = self.root / "EFI/unexpected.efi"
        extra.write_bytes(b"extra")
        with self.assertRaisesRegex(ValueError, "one boot image"):
            media.verify(self.root, self.files)
        extra.unlink()
        (self.root / "START-HERE.txt").write_bytes(b"old")
        with self.assertRaisesRegex(ValueError, "START-HERE"):
            media.verify(self.root, self.files)

    def test_only_a_removable_usb_partition(self):
        mount = {
            "source": "/dev/example",
            "vfs-options": "ro,nodev",
            "fstype": "vfat",
            "label": "POSITRON",
        }
        disk = {"type": "disk", "rm": True, "tran": "usb"}

        def detect(info, drive):
            replies = [
                {"filesystems": [info]},
                {"blockdevices": [{"type": "part", "children": [drive]}]},
            ]
            with patch.object(
                media.subprocess,
                "check_output",
                side_effect=list(map(json.dumps, replies)),
            ):
                return media.mounted(self.root)

        self.assertTrue(detect(mount, disk))
        self.assertFalse(detect(mount | {"vfs-options": "rw"}, disk))
        for change in ({"label": "Other"}, {"fstype": "ext4"}):
            with self.assertRaises(ValueError):
                detect(mount | change, disk)
        for change in ({"tran": "nvme"}, {"rm": False}, {"type": "part"}):
            with self.assertRaises(ValueError):
                detect(mount, disk | change)
