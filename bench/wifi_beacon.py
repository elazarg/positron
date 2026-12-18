"""Single-channel reception test for the ThinkPad group or its lab router."""

import os
import re
import struct
import subprocess
from hashlib import sha256

from bench.wifi_direct import GROUP, IW, channel
from bench.x86_ble import check
from tools import live_x86

ROUTER = ("beacon", "beacon-control")
DIRECT = ("direct", "direct-control")
CONTROLS = ("beacon-control", "direct-control")
MODES = (*ROUTER, *DIRECT)
DIRECT_TEMPLATE = "3169a417724fb2786a011f788fa79b32869cddae4244c452bf875e7095f82ec5"
DIRECT_MARKER = b"POSITRON-CH01-RECEIVE-ONLY".ljust(48, b"\0")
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


def group_address():
    """Use only the dedicated group owner on the ThinkPad, with no scan."""
    try:
        info = subprocess.run(
            [IW, "dev", GROUP, "info"], capture_output=True, check=True, timeout=3
        ).stdout.decode("ascii", "replace")
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Cannot check the ThinkPad group") from None
    match = re.search(r"(?m)^\s*addr ((?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2})$", info)
    check(
        match
        and channel(info, "P2P-GO") == 2412
        and re.search(r"(?m)^\s*ssid DIRECT-[0-9a-f]{8}-POSITRON$", info),
        "Need a POSITRON group on channel 1",
    )
    address = bytes.fromhex(match[1].replace(":", ""))
    check(any(address) and not address[0] & 1, "Invalid group address")
    return address


def peer_address(mode):
    return group_address() if mode in DIRECT else current()


def bind(raw, peer, mode):
    """Personalize only the comparison data in the pinned template, before signing."""
    header = live_x86.HEADER
    template, marker = (
        (DIRECT_TEMPLATE, DIRECT_MARKER) if mode in DIRECT else (TEMPLATE, MARKER)
    )
    check(sha256(raw[: header.size]).hexdigest() == template, "Unknown beacon program")
    magic, version, size, entry, reserved, digest = header.unpack_from(raw)
    code = raw[header.size :]
    check(
        len(code) == size
        and sha256(code).digest() == digest
        and code.count(marker) == 1,
        "Unexpected beacon template layout",
    )
    salt = os.urandom(16)
    expected = bytes(6) if mode in CONTROLS else peer
    body = code.replace(marker, salt + sha256(salt + expected).digest())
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


def peer_field(mode):
    return "same_group" if mode in DIRECT else "same_router"


def passed(row, mode):
    return (
        row["stage"] == 3
        and row["ack"] == 1
        and row["complete"] == 1
        # A silent receiver cannot demonstrate rejection of a wrong address.
        and row["delivery"] == 15
        and not (row["faults"] or row["error"] or row["cause"] & 0x22000000)
        and row[peer_field(mode)]
        and (
            row["matched"] == row["interval"] == 0
            if mode in CONTROLS
            else row["matched"] > 0 and row["interval"] > 0
        )
    )


def outcome(row, mode):
    direct = mode in DIRECT
    if not row.get("passed"):
        if row.get("stage") == 1 and not row.get("error"):
            return (
                "blocked",
                "Channel 1" if direct else "Channel 36",
                "Check radio flags",
                "Offline",
            )
        if row.get("stage") == 3 and row.get("delivery") != 15:
            return ("failed", "No usable beacon", "Offline", "Check reception")
        if (
            row.get("stage") == 3
            and row.get(peer_field(mode))
            and not row.get("matched")
        ):
            return (
                "failed",
                "No ThinkPad beacon" if direct else "No router beacon",
                "Offline",
                "Check reception",
            )
        return ("failed", "Beacon test", "Offline", "Inspect report")
    if mode == "direct-control":
        return ("passed", "Direct control", "No match. Offline", "Check ThinkPad")
    if direct:
        return ("passed", "ThinkPad beacon", "Ch 1 RX. Offline", "Check association")
    if mode == "beacon-control":
        return ("passed", "Beacon control", "No match. Offline", "Check router")
    return ("passed", "Router beacon", "Ch 36 RX. Offline", "Check association")
