#!/usr/bin/env python3
"""Place POSITRON's pinned HSS payload in a BeagleV-Fire disk image.

The pinned HSS does not load a named file.  It finds the GPT partition whose
type is the BIOS Boot GUID and reads an HSS payload from that partition's first
LBA.  This tool prepares a *new regular image file* for the documented HSS
``usbdmsc`` flashing flow.  It never writes a block device.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

SECTOR_SIZE = 512
GPT_SIGNATURE = b"EFI PART"
GPT_REVISION = 0x0001_0000
GPT_HEADER_MIN_SIZE = 92
GPT_ENTRY_SIZE = 128
GPT_MAX_ENTRIES = 128

# Canonical GUID 21686148-6449-6E6F-744E-656564454649, in GPT's on-disk
# byte order.  The bytes deliberately spell the vendor's mnemonic.
HSS_PARTITION_TYPE = b"Hah!IdontNeedEFI"
HSS_PARTITION_GUID = "21686148-6449-6e6f-744e-656564454649"

HSS_REVISION = "c8e60a911688f2359c91ad7601e2422ee68ed1fe"
HSS_MAGIC = 0xB007_C0DE
HSS_VERSION = 1

# These offsets and sizes are the RV64 ABI layout used by the pinned HSS
# generator and firmware.  Keeping them explicit makes a vendor ABI change a
# preparation failure instead of a possibly bootable accident.
HSS_STRUCT_SIZE = 1632
HSS_HEADER_LENGTH_OFFSET = 8
HSS_HEADER_CRC_OFFSET = 16
HSS_CHUNK_TABLE_OFFSET = 24
HSS_ZI_CHUNK_TABLE_OFFSET = 32
HSS_BOOT_IMAGE_LENGTH_OFFSET = 1480
HSS_SIGNATURE_OFFSET = 1488
HSS_SIGNATURE_SIZE = 144

COPY_CHUNK = 1024 * 1024


class ImageError(Exception):
    """An unsafe or incompatible image preparation request."""


@dataclass(frozen=True)
class BootPartition:
    index: int
    first_lba: int
    last_lba: int

    @property
    def offset(self) -> int:
        return self.first_lba * SECTOR_SIZE

    @property
    def size(self) -> int:
        return (self.last_lba - self.first_lba + 1) * SECTOR_SIZE


@dataclass(frozen=True)
class PayloadInfo:
    size: int
    sha256: str
    header_length: int
    signed: bool


def digest_path(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(COPY_CHUNK):
            value.update(chunk)
    return "sha256:" + value.hexdigest()


def _regular_input(path: Path, label: str) -> os.stat_result:
    try:
        info = path.stat()
    except OSError as exc:
        raise ImageError(f"cannot inspect {label} {path}: {exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ImageError(f"{label} must be a regular file, not a device: {path}")
    return info


def _refuse_existing_output(path: Path, label: str) -> None:
    try:
        info = path.stat()
    except FileNotFoundError:
        if os.path.lexists(path):
            raise ImageError(f"{label} already exists (possibly as a symlink): {path}")
        return
    except OSError as exc:
        raise ImageError(f"cannot inspect {label} {path}: {exc}") from exc
    if stat.S_ISBLK(info.st_mode) or stat.S_ISCHR(info.st_mode):
        raise ImageError(
            f"{label} is a device; this tool only creates regular image files: {path}"
        )
    raise ImageError(f"{label} already exists: {path}")


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _u64(data: bytes, offset: int) -> int:
    return struct.unpack_from("<Q", data, offset)[0]


def inspect_gpt(handle: BinaryIO, image_size: int) -> BootPartition:
    if image_size < 3 * SECTOR_SIZE or image_size % SECTOR_SIZE:
        raise ImageError("base image size is not a whole number of 512-byte sectors")

    handle.seek(0)
    mbr = handle.read(SECTOR_SIZE)
    if len(mbr) != SECTOR_SIZE or mbr[510:512] != b"\x55\xaa":
        raise ImageError("base image has no valid protective-MBR signature")

    header = bytearray(handle.read(SECTOR_SIZE))
    if len(header) != SECTOR_SIZE or header[:8] != GPT_SIGNATURE:
        raise ImageError("base image has no primary GPT header at LBA 1")
    if _u32(header, 8) != GPT_REVISION:
        raise ImageError("base image uses an unsupported GPT revision")

    header_size = _u32(header, 12)
    if not GPT_HEADER_MIN_SIZE <= header_size <= SECTOR_SIZE:
        raise ImageError(f"GPT header size {header_size} is out of bounds")
    expected_header_crc = _u32(header, 16)
    crc_header = bytearray(header[:header_size])
    crc_header[16:20] = b"\0" * 4
    if zlib.crc32(crc_header) != expected_header_crc:
        raise ImageError("primary GPT header CRC does not match")

    image_lbas = image_size // SECTOR_SIZE
    current_lba = _u64(header, 24)
    backup_lba = _u64(header, 32)
    first_usable = _u64(header, 40)
    last_usable = _u64(header, 48)
    entries_lba = _u64(header, 72)
    entry_count = _u32(header, 80)
    entry_size = _u32(header, 84)
    expected_entries_crc = _u32(header, 88)

    if current_lba != 1 or entries_lba != 2:
        raise ImageError("GPT geometry does not match the pinned HSS reader")
    if backup_lba >= image_lbas:
        raise ImageError("GPT backup-header LBA lies outside the base image")
    if not (2 < first_usable <= last_usable < image_lbas):
        raise ImageError("GPT usable-LBA range is invalid")
    if not 1 <= entry_count <= GPT_MAX_ENTRIES:
        raise ImageError(f"GPT partition count {entry_count} is unsupported")
    if entry_size != GPT_ENTRY_SIZE:
        raise ImageError(
            f"GPT entry size {entry_size} does not match pinned HSS size 128"
        )

    entries_length = entry_count * entry_size
    entries_offset = entries_lba * SECTOR_SIZE
    if entries_offset + entries_length > image_size:
        raise ImageError("GPT partition-entry array lies outside the base image")
    handle.seek(entries_offset)
    entries = handle.read(entries_length)
    if len(entries) != entries_length:
        raise ImageError("GPT partition-entry array is truncated")
    if zlib.crc32(entries) != expected_entries_crc:
        raise ImageError("GPT partition-entry array CRC does not match")

    matches: list[BootPartition] = []
    for index in range(entry_count):
        entry = entries[index * entry_size : (index + 1) * entry_size]
        if entry[:16] != HSS_PARTITION_TYPE:
            continue
        first_lba = _u64(entry, 32)
        last_lba = _u64(entry, 40)
        if not (first_usable <= first_lba <= last_lba <= last_usable):
            raise ImageError(f"HSS partition {index} lies outside the usable-LBA range")
        matches.append(BootPartition(index, first_lba, last_lba))

    if len(matches) != 1:
        raise ImageError(
            f"base image must contain exactly one HSS boot partition; found {len(matches)}"
        )
    return matches[0]


def inspect_payload(
    payload_path: Path,
    manifest_path: Path,
) -> tuple[PayloadInfo, dict[str, object]]:
    payload_stat = _regular_input(payload_path, "payload")
    _regular_input(manifest_path, "payload manifest")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ImageError(f"cannot read payload manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ImageError("payload manifest is not a JSON object")
    if manifest.get("format") != "polarfire-hss-payload":
        raise ImageError("payload manifest has the wrong format")
    if manifest.get("hss_revision") != HSS_REVISION:
        raise ImageError("payload manifest does not name the pinned HSS revision")
    signed = manifest.get("signed")
    if type(signed) is not bool:
        raise ImageError("payload manifest must state whether the image is signed")
    payload_manifest = manifest.get("payload")
    if not isinstance(payload_manifest, dict):
        raise ImageError("payload manifest has no payload record")

    actual_digest = digest_path(payload_path)
    if payload_manifest.get("size") != payload_stat.st_size:
        raise ImageError("payload size does not match its build manifest")
    if payload_manifest.get("sha256") != actual_digest:
        raise ImageError("payload hash does not match its build manifest")
    if payload_stat.st_size < HSS_STRUCT_SIZE:
        raise ImageError("HSS payload is shorter than its pinned RV64 header")

    with payload_path.open("rb") as handle:
        header = bytearray(handle.read(HSS_STRUCT_SIZE))
    if _u32(header, 0) != HSS_MAGIC:
        raise ImageError("payload does not have the HSS boot-image magic")
    if _u32(header, 4) != HSS_VERSION:
        raise ImageError("payload does not have the pinned HSS boot-image version")
    header_length = _u64(header, HSS_HEADER_LENGTH_OFFSET)
    chunk_offset = _u64(header, HSS_CHUNK_TABLE_OFFSET)
    zi_chunk_offset = _u64(header, HSS_ZI_CHUNK_TABLE_OFFSET)
    boot_image_length = _u64(header, HSS_BOOT_IMAGE_LENGTH_OFFSET)
    if not HSS_STRUCT_SIZE <= header_length <= payload_stat.st_size:
        raise ImageError("payload header length is out of bounds")
    if not HSS_STRUCT_SIZE <= chunk_offset <= header_length:
        raise ImageError("payload chunk table offset is out of bounds")
    if not HSS_STRUCT_SIZE <= zi_chunk_offset <= header_length:
        raise ImageError("payload zero-init chunk table offset is out of bounds")
    if boot_image_length != payload_stat.st_size:
        raise ImageError("payload's embedded boot-image length is not its file size")

    expected_crc = _u32(header, HSS_HEADER_CRC_OFFSET)
    header[HSS_HEADER_CRC_OFFSET : HSS_HEADER_CRC_OFFSET + 4] = b"\0" * 4
    signature = bytes(
        header[HSS_SIGNATURE_OFFSET : HSS_SIGNATURE_OFFSET + HSS_SIGNATURE_SIZE]
    )
    header[
        HSS_SIGNATURE_OFFSET : HSS_SIGNATURE_OFFSET + HSS_SIGNATURE_SIZE
    ] = b"\0" * HSS_SIGNATURE_SIZE
    if zlib.crc32(header) != expected_crc:
        raise ImageError("payload HSS header CRC does not match")
    if signed != any(signature):
        state = "signed" if any(signature) else "unsigned"
        raise ImageError(f"payload is {state}, contrary to its build manifest")

    return (
        PayloadInfo(payload_stat.st_size, actual_digest, header_length, signed),
        manifest,
    )


def _copy_file(source: BinaryIO, destination: BinaryIO) -> None:
    while chunk := source.read(COPY_CHUNK):
        destination.write(chunk)


def _zero(handle: BinaryIO, length: int) -> None:
    block = b"\0" * COPY_CHUNK
    while length:
        count = min(length, len(block))
        handle.write(block[:count])
        length -= count


def _write_json_exclusive(path: Path, value: dict[str, object]) -> None:
    try:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(value, handle, indent=1, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        try:
            path.unlink()
        except OSError:
            pass
        raise ImageError(f"cannot write preparation manifest {path}: {exc}") from exc


def prepare_image(
    base_path: Path,
    payload_path: Path,
    payload_manifest_path: Path,
    output_path: Path,
    report_path: Path,
) -> dict[str, object]:
    base_path = base_path.resolve()
    payload_path = payload_path.resolve()
    payload_manifest_path = payload_manifest_path.resolve()
    output_path = output_path.resolve()
    report_path = report_path.resolve()

    base_stat = _regular_input(base_path, "base image")
    _refuse_existing_output(output_path, "output image")
    _refuse_existing_output(report_path, "preparation manifest")
    if output_path == report_path:
        raise ImageError("output image and preparation manifest are the same path")

    with base_path.open("rb") as base:
        partition = inspect_gpt(base, base_stat.st_size)
    payload, source_manifest = inspect_payload(payload_path, payload_manifest_path)
    if payload.size > partition.size:
        raise ImageError(
            f"payload is {payload.size} bytes but HSS partition holds "
            f"{partition.size} bytes"
        )

    output_created = False
    try:
        try:
            with base_path.open("rb") as source, output_path.open("xb+") as output:
                output_created = True
                _copy_file(source, output)
                output.seek(partition.offset)
                with payload_path.open("rb") as payload_source:
                    _copy_file(payload_source, output)
                _zero(output, partition.size - payload.size)
                output.flush()
                os.fsync(output.fileno())
        except OSError as exc:
            raise ImageError(f"cannot prepare output image {output_path}: {exc}") from exc

        output_stat = _regular_input(output_path, "prepared image")
        if output_stat.st_size != base_stat.st_size:
            raise ImageError("prepared image size differs from the base image")
        with output_path.open("rb") as output:
            verified_partition = inspect_gpt(output, output_stat.st_size)
            if verified_partition != partition:
                raise ImageError("prepared image changed the HSS partition geometry")
            output.seek(partition.offset)
            installed = hashlib.sha256()
            remaining = payload.size
            while remaining:
                chunk = output.read(min(COPY_CHUNK, remaining))
                if not chunk:
                    raise ImageError("installed payload is truncated")
                installed.update(chunk)
                remaining -= len(chunk)
            if "sha256:" + installed.hexdigest() != payload.sha256:
                raise ImageError("installed payload hash does not match")
            tail = partition.size - payload.size
            while tail:
                chunk = output.read(min(COPY_CHUNK, tail))
                if not chunk or any(chunk):
                    raise ImageError("unused HSS partition tail is not zero")
                tail -= len(chunk)

        report: dict[str, object] = {
            "format": "positron-beaglev-fire-image-v1",
            "platform": "beaglev-fire",
            "hss_revision": HSS_REVISION,
            "signed": payload.signed,
            "base": {
                "path": str(base_path),
                "size": base_stat.st_size,
                "sha256": digest_path(base_path),
            },
            "payload": {
                "path": str(payload_path),
                "size": payload.size,
                "sha256": payload.sha256,
                "header_length": payload.header_length,
                "manifest": str(payload_manifest_path),
            },
            "partition": {
                "index": partition.index,
                "type_guid": HSS_PARTITION_GUID,
                "first_lba": partition.first_lba,
                "last_lba": partition.last_lba,
                "offset": partition.offset,
                "size": partition.size,
                "unused_tail_zeroed": partition.size - payload.size,
            },
            "output": {
                "path": str(output_path),
                "size": output_stat.st_size,
                "sha256": digest_path(output_path),
            },
            "checks": {
                "primary_gpt_header_crc": True,
                "partition_entry_array_crc": True,
                "exactly_one_hss_partition": True,
                "payload_build_manifest": True,
                "payload_header_crc": True,
                "installed_payload_hash": True,
                "regular_files_only": True,
            },
            "source_payload_manifest": source_manifest,
        }
        _write_json_exclusive(report_path, report)
        return report
    except Exception:
        if output_created:
            try:
                output_path.unlink()
            except OSError:
                pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=Path, required=True, help="base sdcard.img")
    parser.add_argument(
        "--payload",
        type=Path,
        default=Path("build/gate/gate-beaglev-fire.hss.bin"),
    )
    parser.add_argument(
        "--payload-manifest",
        type=Path,
        default=Path("gate/gate-beaglev-fire.hss.json"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--report",
        type=Path,
        help="default: OUTPUT.positron.json",
    )
    args = parser.parse_args(argv)
    report_path = args.report or Path(str(args.output) + ".positron.json")
    try:
        report = prepare_image(
            args.base,
            args.payload,
            args.payload_manifest,
            args.output,
            report_path,
        )
    except ImageError as exc:
        print(f"prepare_beaglev_fire_image.py: {exc}", file=sys.stderr)
        return 1
    output = report["output"]
    partition = report["partition"]
    assert isinstance(output, dict) and isinstance(partition, dict)
    print(f"{output['path']}  {output['size']} bytes  {output['sha256']}")
    print(
        f"HSS partition {partition['index']}: LBA {partition['first_lba']}.."
        f"{partition['last_lba']}"
    )
    print(f"preparation manifest: {report_path.resolve()}")
    state = "signed" if report["signed"] else "unsigned"
    print(f"This is a {state} development image; no block device was written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
