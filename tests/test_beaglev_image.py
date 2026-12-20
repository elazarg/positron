"""Fail-closed tests for BeagleV-Fire boot-image preparation."""

from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from tools import build_beaglev_fire as builder
from tools import prepare_beaglev_fire_image as image


class PayloadGeneration(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.payload = Path(tmp.name) / "gate.bin"
        self.payload.write_bytes(b"previous")

    def generate(self, first: bytes, second: bytes) -> None:
        outputs = iter((first, second))

        def emit(command):
            Path(command[-1]).write_bytes(next(outputs))

        with patch.object(builder, "run", side_effect=emit) as run:
            builder.emit_payload(Path("generator"), self.payload)
        self.assertEqual(run.call_count, 2)

    def test_two_matching_outputs_replace_previous_payload(self):
        self.generate(b"next", b"next")
        self.assertEqual(self.payload.read_bytes(), b"next")

    def test_different_output_leaves_previous_payload_in_place(self):
        with self.assertRaisesRegex(builder.BuildError, "differs"):
            self.generate(b"next", b"NEXT")
        self.assertEqual(self.payload.read_bytes(), b"previous")

    def test_empty_output_cannot_validate_a_previous_payload(self):
        with self.assertRaisesRegex(builder.BuildError, "no payload"):
            self.generate(b"", b"")
        self.assertEqual(self.payload.read_bytes(), b"previous")


def put_u32(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<I", data, offset, value)


def put_u64(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<Q", data, offset, value)


def fake_payload(path: Path, *, size: int = 2048) -> None:
    data = bytearray(size)
    put_u32(data, 0, image.HSS_MAGIC)
    put_u32(data, 4, image.HSS_VERSION)
    put_u64(data, image.HSS_HEADER_LENGTH_OFFSET, image.HSS_STRUCT_SIZE)
    put_u64(data, image.HSS_CHUNK_TABLE_OFFSET, image.HSS_STRUCT_SIZE)
    put_u64(data, image.HSS_ZI_CHUNK_TABLE_OFFSET, image.HSS_STRUCT_SIZE)
    put_u64(data, image.HSS_BOOT_IMAGE_LENGTH_OFFSET, size)
    data[image.HSS_STRUCT_SIZE :] = b"\xa5" * (size - image.HSS_STRUCT_SIZE)
    put_u32(data, image.HSS_HEADER_CRC_OFFSET, 0)
    put_u32(
        data,
        image.HSS_HEADER_CRC_OFFSET,
        zlib.crc32(data[: image.HSS_STRUCT_SIZE]),
    )
    path.write_bytes(data)


def fake_manifest(path: Path, payload: Path) -> None:
    raw = payload.read_bytes()
    path.write_text(
        json.dumps(
            {
                "format": "polarfire-hss-payload",
                "signed": False,
                "hss_revision": image.HSS_REVISION,
                "payload": {
                    "path": str(payload),
                    "size": len(raw),
                    "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                },
            }
        ),
        encoding="utf-8",
    )


def fake_disk(
    path: Path,
    *,
    corrupt_header_crc: bool = False,
    corrupt_entries_crc: bool = False,
    boot_partitions: int = 1,
) -> tuple[int, int]:
    sectors = 128
    first_lba, last_lba = 40, 79
    data = bytearray([0x6B]) * (sectors * image.SECTOR_SIZE)
    data[510:512] = b"\x55\xaa"

    entry_count = 4
    entries = bytearray(entry_count * image.GPT_ENTRY_SIZE)
    for index in range(boot_partitions):
        offset = index * image.GPT_ENTRY_SIZE
        entries[offset : offset + 16] = image.HSS_PARTITION_TYPE
        entries[offset + 16 : offset + 32] = bytes([index + 1]) * 16
        put_u64(entries, offset + 32, first_lba + index * 40)
        put_u64(entries, offset + 40, last_lba + index * 40)
    entries_crc = zlib.crc32(entries)
    if corrupt_entries_crc:
        entries_crc ^= 1
    data[2 * image.SECTOR_SIZE : 2 * image.SECTOR_SIZE + len(entries)] = entries

    header = bytearray(image.SECTOR_SIZE)
    header[:8] = image.GPT_SIGNATURE
    put_u32(header, 8, image.GPT_REVISION)
    put_u32(header, 12, image.GPT_HEADER_MIN_SIZE)
    put_u64(header, 24, 1)
    put_u64(header, 32, sectors - 1)
    put_u64(header, 40, 34)
    put_u64(header, 48, sectors - 2)
    header[56:72] = b"\x19" * 16
    put_u64(header, 72, 2)
    put_u32(header, 80, entry_count)
    put_u32(header, 84, image.GPT_ENTRY_SIZE)
    put_u32(header, 88, entries_crc)
    put_u32(header, 16, zlib.crc32(header[: image.GPT_HEADER_MIN_SIZE]))
    if corrupt_header_crc:
        header[16] ^= 1
    data[image.SECTOR_SIZE : 2 * image.SECTOR_SIZE] = header
    path.write_bytes(data)
    return first_lba, last_lba


class ImageFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.base = root / "sdcard.img"
        self.payload = root / "payload.bin"
        self.manifest = root / "payload.json"
        self.output = root / "positron.img"
        self.report = root / "positron.img.json"
        self.first_lba, self.last_lba = fake_disk(self.base)
        fake_payload(self.payload)
        fake_manifest(self.manifest, self.payload)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def prepare(self) -> dict[str, object]:
        return image.prepare_image(
            self.base, self.payload, self.manifest, self.output, self.report
        )


class TestPreparation(ImageFixture):
    def test_replaces_only_the_named_partition_and_zeroes_its_tail(self) -> None:
        before = self.base.read_bytes()
        report = self.prepare()
        after = self.output.read_bytes()
        start = self.first_lba * image.SECTOR_SIZE
        end = (self.last_lba + 1) * image.SECTOR_SIZE
        payload = self.payload.read_bytes()

        self.assertEqual(after[:start], before[:start])
        self.assertEqual(after[start : start + len(payload)], payload)
        self.assertEqual(after[start + len(payload) : end], bytes(end - start - len(payload)))
        self.assertEqual(after[end:], before[end:])
        self.assertEqual(report["partition"]["index"], 0)
        self.assertTrue(report["checks"]["regular_files_only"])
        self.assertEqual(json.loads(self.report.read_text()), report)

    def test_report_records_hashes_of_all_three_images(self) -> None:
        report = self.prepare()
        for key, path in (
            ("base", self.base),
            ("payload", self.payload),
            ("output", self.output),
        ):
            want = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(report[key]["sha256"], want)

    def test_existing_output_is_never_overwritten(self) -> None:
        self.output.write_bytes(b"operator data")
        with self.assertRaisesRegex(image.ImageError, "already exists"):
            self.prepare()
        self.assertEqual(self.output.read_bytes(), b"operator data")

    def test_device_input_is_refused(self) -> None:
        with self.assertRaisesRegex(image.ImageError, "regular file"):
            image.prepare_image(
                Path("/dev/null"),
                self.payload,
                self.manifest,
                self.output,
                self.report,
            )


class TestGptRejection(ImageFixture):
    def test_bad_header_crc_is_refused_without_output(self) -> None:
        fake_disk(self.base, corrupt_header_crc=True)
        with self.assertRaisesRegex(image.ImageError, "header CRC"):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_bad_partition_array_crc_is_refused_without_output(self) -> None:
        fake_disk(self.base, corrupt_entries_crc=True)
        with self.assertRaisesRegex(image.ImageError, "array CRC"):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_missing_boot_partition_is_refused(self) -> None:
        fake_disk(self.base, boot_partitions=0)
        with self.assertRaisesRegex(image.ImageError, "found 0"):
            self.prepare()

    def test_duplicate_boot_partition_is_refused(self) -> None:
        fake_disk(self.base, boot_partitions=2)
        with self.assertRaisesRegex(image.ImageError, "found 2"):
            self.prepare()


class TestPayloadRejection(ImageFixture):
    def test_manifest_hash_mismatch_is_refused(self) -> None:
        self.payload.write_bytes(self.payload.read_bytes() + b"x")
        with self.assertRaisesRegex(image.ImageError, "size does not match"):
            self.prepare()

    def test_header_crc_mismatch_is_refused(self) -> None:
        payload = bytearray(self.payload.read_bytes())
        payload[100] ^= 1
        self.payload.write_bytes(payload)
        fake_manifest(self.manifest, self.payload)
        with self.assertRaisesRegex(image.ImageError, "header CRC"):
            self.prepare()

    def test_embedded_length_mismatch_is_refused(self) -> None:
        payload = bytearray(self.payload.read_bytes())
        put_u64(payload, image.HSS_BOOT_IMAGE_LENGTH_OFFSET, len(payload) + 1)
        put_u32(payload, image.HSS_HEADER_CRC_OFFSET, 0)
        put_u32(
            payload,
            image.HSS_HEADER_CRC_OFFSET,
            zlib.crc32(payload[: image.HSS_STRUCT_SIZE]),
        )
        self.payload.write_bytes(payload)
        fake_manifest(self.manifest, self.payload)
        with self.assertRaisesRegex(image.ImageError, "embedded"):
            self.prepare()

    def test_payload_larger_than_partition_is_refused(self) -> None:
        fake_payload(self.payload, size=21 * 1024)
        fake_manifest(self.manifest, self.payload)
        with self.assertRaisesRegex(image.ImageError, "partition holds"):
            self.prepare()
