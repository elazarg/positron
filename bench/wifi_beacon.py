"""Single-channel reception test for the ThinkPad's current lab router."""

import os
import re
import struct
import subprocess
from hashlib import sha256

from bench.x86_ble import check
from tools import live_x86

MODES = ("beacon", "beacon-control")
TEMPLATE = "be0abc8cb833b1d405ce6ba650ff053619478aaa04da825588452c66048c1a41"
MARKER = b"POSITRON-CH36-RECEIVE-ONLY".ljust(48, b"\0")


def current():
    """Read link state only. Do not log iw output, even on failure."""
    try:
        link = subprocess.run(
            ["iw", "dev", "wlp0s20f3", "link"],
            capture_output=True,
            check=True,
            timeout=3,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Cannot check the ThinkPad's current link") from None
    match = re.match(rb"Connected to ((?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}) ", link)
    check(
        match
        and re.findall(rb"(?m)^\s*freq: ([^\n]+)$", link) in ([b"5180"], [b"5180.0"]),
        "Need the ThinkPad connected on channel 36",
    )
    address = bytes.fromhex(match[1].replace(b":", b"").decode())
    check(any(address) and not address[0] & 1, "Invalid router address")
    return address


def bind(raw, peer, mode):
    """Personalize only the comparison data in the pinned template, before signing."""
    header = live_x86.HEADER
    check(sha256(raw[: header.size]).hexdigest() == TEMPLATE, "Unknown beacon program")
    magic, version, size, entry, reserved, digest = header.unpack_from(raw)
    code = raw[header.size :]
    check(
        len(code) == size
        and sha256(code).digest() == digest
        and code.count(MARKER) == 1,
        "Unexpected beacon template layout",
    )
    salt = os.urandom(16)
    expected = bytes(6) if mode == "beacon-control" else peer
    body = code.replace(MARKER, salt + sha256(salt + expected).digest())
    return (
        header.pack(magic, version, size, entry, reserved, sha256(body).digest()) + body
    )


async def report(op):
    fields = (
        "stage",
        "error",
        "faults",
        "cause",
        "complete",
        "matched",
        "interval",
        "elapsed_us",
        "ack",
        "lmac_error",
        "umac_error",
        "delivery",
    )
    data = (await op.request(offset=33)).data
    return dict(zip(fields, struct.unpack("<12I", data), strict=True))


def passed(row, mode):
    return (
        row["stage"] == 3
        and row["ack"] == 1
        and row["complete"] == 1
        # A silent receiver cannot demonstrate rejection of a wrong address.
        and row["delivery"] == 15
        and not (row["faults"] or row["error"] or row["cause"] & 0x22000000)
        and row["same_router"]
        and (
            row["matched"] == row["interval"] == 0
            if mode == "beacon-control"
            else row["matched"] > 0 and row["interval"] > 0
        )
    )


def outcome(row, mode):
    if not row.get("passed"):
        if row.get("stage") == 1 and not row.get("error"):
            return ("blocked", "Channel 36", "Check radio flags", "Offline")
        if row.get("stage") == 3 and row.get("delivery") != 15:
            return ("failed", "No usable beacon", "Offline", "Check reception")
        if row.get("stage") == 3 and row.get("same_router") and not row.get("matched"):
            return ("failed", "No router beacon", "Offline", "Check reception")
        return ("failed", "Beacon test", "Offline", "Inspect report")
    if mode == "beacon-control":
        return ("passed", "Beacon control", "No match. Offline", "Check router")
    return ("passed", "Router beacon", "Ch 36 RX. Offline", "Check association")
