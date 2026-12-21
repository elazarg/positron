"""Inspect active boot variables in a disposable OVMF 4M pflash snapshot."""

import re
import struct
from uuid import UUID

STORE = UUID("aaf32c78-947b-439a-a180-2e144ec37792").bytes_le
GLOBAL = UUID("8be4df61-93ca-11d2-aa0d-00e098032b8c").bytes_le
HEADER = struct.Struct("<HBBI28xII16s")  # EDK II AUTHENTICATED_VARIABLE_HEADER
# Fixed Q35 profile, xHCI at 14.0, USB mass storage on root port 1.
USB_PATH = bytes.fromhex(
    "02010c00 d041030a 00000000 01010600 0014 03050600 0000 7fff0400"
)


def variables(raw):
    """Walk the variable store, excluding deleted records and spare space."""
    if len(raw) < 72 or raw[40:44] != b"_FVH":
        raise ValueError("Missing OVMF variable volume")
    start = struct.unpack_from("<H", raw, 48)[0]
    if start + 28 > len(raw) or raw[start : start + 16] != STORE:
        raise ValueError("Expected authenticated variable store")
    size, fmt, health = struct.unpack_from("<IBB", raw, start + 16)
    at, end = start + 28, start + size
    if (fmt, health) != (0x5A, 0xFE) or not at <= end <= len(raw):
        raise ValueError("Invalid variable store")
    result = {}
    while at < end:
        if raw[at : at + 2] == b"\xff\xff":
            if raw[at:end].strip(b"\xff"):
                raise ValueError("Unexpected data after variables")
            break
        if at + HEADER.size > end:
            raise ValueError("Incomplete variable header")
        tag, state, _, attrs, n, size, vendor = HEADER.unpack_from(raw, at)
        at += HEADER.size
        if tag != 0x55AA or n < 2 or n % 2 or at + n + size > end:
            raise ValueError("Invalid variable record")
        if raw[at + n - 2 : at + n] != b"\0\0":
            raise ValueError("Unterminated variable name")
        name = raw[at : at + n - 2].decode("utf-16le")
        if vendor == GLOBAL and re.fullmatch(r"Boot(Order|Next|[A-F0-9]{4})", name):
            if state == 0x3F:
                if attrs != 7 or name in result:
                    raise ValueError("Ambiguous boot variable")
                result[name] = raw[at + n : at + n + size]
            elif state not in (0x3C, 0x3D):
                raise ValueError("Unfinished boot variable update")
        at = (at + n + size + 3) & ~3
    return result


def device_path(entry):
    """Extract the path in an active EFI_LOAD_OPTION without using its label."""
    if len(entry) < 8:
        raise ValueError("Missing boot option")
    attrs, size = struct.unpack_from("<IH", entry)
    for at in range(6, len(entry) - 1, 2):
        if entry[at : at + 2] == b"\0\0":
            path = entry[at + 2 : at + 2 + size]
            if attrs & 1 and len(path) == size and path.endswith(b"\x7f\xff\x04\0"):
                return path
            break
    raise ValueError("Invalid active option")


def selection(raw, *, expected_path=USB_PATH):
    active = variables(raw)
    order = active.get("BootOrder", b"")
    pending = active.get("BootNext")
    if not order or len(order) % 2 or (pending is not None and len(pending) != 2):
        raise ValueError("Invalid BootOrder or BootNext")
    entries = [x for (x,) in struct.iter_unpack("<H", order)]
    usb = [
        i
        for i in entries
        if device_path(active.get(f"Boot{i:04X}", b"")) == expected_path
    ]
    if len(usb) != 1 or len(set(entries)) != len(entries):
        raise ValueError("Expected one exact USB option")
    return {
        "order": entries,
        "usb": usb[0],
        "next": int.from_bytes(pending, "little") if pending else None,
    }
