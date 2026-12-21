"""A disposable OVMF short HD/File entry for the USB drive in this guest."""

import struct

from bench.boot_cycle import ovmf
from bench.input_lab.wire import check
from harness import x86_boot

NUMBER = 0xE1


def device_path(disk):
    lba, blocks = struct.unpack_from("<II", disk, 454)
    hd = struct.pack("<BBHIQQ16sBB", 4, 1, 42, 1, lba, blocks, disk[440:444], 1, 1)
    name = "\\EFI\\BOOT\\BOOTX64.EFI\0".encode("utf-16le")
    return (
        hd + struct.pack("<BBH", 4, 4, len(name) + 4) + name + bytes.fromhex("7fff0400")
    )


def variables(disk):
    # Only seed a scratch copy of the clean OVMF test fixture. QEMU will
    # consume its initial BootNext. The later BootNext is the OS's own.
    raw = bytearray((x86_boot.OVMF / "OVMF_VARS_4M.fd").read_bytes())
    check(not ovmf.variables(raw), "Need fresh guest variables")
    at = struct.unpack_from("<H", raw, 48)[0] + 28
    path = device_path(disk)
    entry = (
        struct.pack("<IH", 1, len(path))
        + "USB trial\0".encode("utf-16le")
        + path
        + b"sample"
    )
    packed = struct.pack("<H", NUMBER)
    for key, value in (
        (f"Boot{NUMBER:04X}", entry),
        ("BootOrder", packed),
        ("BootNext", packed),
    ):
        name = (key + "\0").encode("utf-16le")
        row = (
            ovmf.HEADER.pack(0x55AA, 0x3F, 0, 7, len(name), len(value), ovmf.GLOBAL)
            + name
            + value
        )
        check(
            raw[at : at + len(row)] == bytes([255]) * len(row),
            "Guest variable store in use",
        )
        raw[at : at + len(row)] = row
        at = (at + len(row) + 3) & ~3
    check(ovmf.variables(bytes(raw))["BootNext"] == packed, "Missing guest BootNext")
    return bytes(raw)
