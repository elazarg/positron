"""Association with the ThinkPad's own temporary protected group only."""

import os
import re
import struct
import subprocess
from hashlib import sha256

from bench import wifi_direct as direct
from bench.x86_ble import check
from tools import live_x86

MODES = ("associate-control", "associate", "authorize")
WPA_VERSION = 66
WPA_TEMPLATE = "150f570c87fd31c94ce2673c6da79e60bc9eb5fce4f976b55fe10220073f7390"
VERSION = 60
TEMPLATE = "57f65831129ef7c38845592c0428d6c46d8cdffceb1e2f313037ac58a2a8611f"
MARKER = b"POSITRON-MANAGED-STATION-CH1".ljust(40, b"\0")
FIELDS = [
    "stage",
    "error",
    "sent",
    "replies",
    "last",
    "cause",
    "faults",
    "elapsed_us",
    "queue",
    "added",
    "updated",
    "event",
    "started",
    "ended",
    "seen",
    "matched",
    "tx",
    "tx_done",
    "tx_length",
    "tx_status",
    "auth",
    "assoc",
    "aid",
    "eapol",
    "rd",
    "wr",
    "lmac",
    "umac",
    "power",
    "rx",
    "config",
    "control",
]


def group():
    """Read public properties of the local interface, without a scan."""
    try:
        info = direct.run(direct.IW, "dev", direct.GROUP, "info")
        rules = direct.run(direct.IW, "phy", "phy0", "info")
        region = direct.run(direct.IW, "reg", "get")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError("Cannot verify the local ThinkPad group") from None
    address = re.search(r"(?m)^\s*addr (02(?::[a-f0-9]{2}){5})$", info)
    name = re.search(r"(?m)^\s*ssid (DIRECT-[0-9a-f]{8}-POSITRON)$", info)
    index = re.search(r"(?m)^\s*ifindex (\d+)$", info)
    check(
        address
        and name
        and index
        and direct.channel(info, "P2P-GO") == 2412
        and "width: 20 MHz" in info
        and direct.allowed(rules)
        and re.search(r"(?m)^country IL: ", region),
        "Need the temporary ThinkPad group on permitted channel 1",
    )
    return bytes.fromhex(address[1].replace(":", "")), name[1].encode(), int(index[1])


def bind(raw, peer, mode):
    header = live_x86.HEADER
    check(
        mode in MODES
        and sha256(raw[: header.size]).hexdigest()
        == (WPA_TEMPLATE if mode == "authorize" else TEMPLATE),
        "Unknown station program",
    )
    magic, version, size, entry, reserved, digest = header.unpack_from(raw)
    code = raw[header.size :]
    check(
        len(code) == size
        and sha256(code).digest() == digest
        and code.count(MARKER) == 1,
        "Unexpected station template layout",
    )
    local = b"\x02" + os.urandom(5)
    control = mode == "associate-control"
    if peer is None:
        ticket = bytes(40)  # guest releases cannot enable transmission
    else:
        owner, name, _ = peer
        check(
            len(owner) == 6
            and owner[0] == 2
            and local != owner
            and re.fullmatch(rb"DIRECT-[0-9a-f]{8}-POSITRON", name),
            "Invalid group",
        )
        ticket = bytes([1, control, 0, 0]) + owner + local + name
    body = code.replace(MARKER, ticket)
    release = (
        header.pack(magic, version, size, entry, reserved, sha256(body).digest()) + body
    )
    return release, local if peer else None


def authorized(local):
    """Check only the current random station on our own group."""
    try:
        dump = direct.run(direct.IW, "dev", direct.GROUP, "station", "dump")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    for block in re.split(r"(?m)^Station ", dump)[1:]:
        if block.startswith(local.hex(":") + " "):
            return direct.authorized(block)
    return False


async def report(op, mode=None):
    data = (await op.request(offset=36)).data
    row = dict(zip(FIELDS, struct.unpack("<32I", data), strict=True))
    fields = [
        "queues",
        "chained",
        "active",
        "fifo",
        "channel",
        "dma",
        "dma_error",
        "before",
        "scratch",
        "last_cmd",
        "handler",
        "at_us",
        "idle_us",
        "consumed",
        "closed",
        "posted",
    ]
    extra = (await op.request(offset=37)).data
    row |= dict(zip(fields, struct.unpack("<16I", extra), strict=True))
    if mode == "authorize":
        names = [
            "ready",
            "data_seen",
            "first",
            "second",
            "third",
            "fourth",
            "mic",
            "wrapped",
            "pair_status",
            "group_status",
            "error",
            "cleared",
            "reply_bytes",
            "info",
            "wait",
            "duplicates",
        ]
        reply = (await op.request(offset=38)).data
        row["wpa"] = dict(zip(names, struct.unpack("<16I", reply), strict=True))
    return row


def passed(r, mode):
    if not (
        r["same_group"]
        and r["event"] in (1, 2)
        and r["power"] == r["started"] == r["matched"] == r["seen"] == r["rx"] == 1
        and r["sent"] == r["replies"] == 9
        and r["added"] == r["updated"] == 1
        and r["queue"] == 0x05080000
        and r["config"] & 15 == 11
        and not (r["lmac"] or r["umac"] or r.get("dma_error"))
        and not (r["faults"] or r["error"] or r["cause"] & 0x22000000 or r["ended"])
    ):
        return False
    if mode == "associate-control":
        return (
            r["stage"] == 3
            and r["control"] == 1
            and r.get("idle_us", 0) >= 250000
            and not any(
                r[k]
                for k in ("tx", "tx_done", "rd", "wr", "auth", "assoc", "aid", "eapol")
            )
        )
    if mode == "authorize":
        w = r["wpa"]
        if not (
            all(
                w[k] == 1
                for k in (
                    "ready",
                    "data_seen",
                    "first",
                    "second",
                    "third",
                    "fourth",
                    "mic",
                    "wrapped",
                    "pair_status",
                    "group_status",
                    "cleared",
                )
            )
            and not w["error"]
            and not w["wait"]
            and w["reply_bytes"] == 4
            and r["eapol"] == 1
            and r.get("authorized") is True
        ):
            return False
        count = 4
    elif mode == "associate":
        count = 2
    else:
        return False
    return (
        r["stage"] == count + 3
        and r["control"] == 0
        and r["tx"] == r["tx_done"] == r["rd"] == r["wr"] == count
        and r["tx_length"] == 44
        and r["tx_status"] == r["auth"] == r["assoc"] == 1
        and 0 < r["aid"] <= 2007
    )


def outcome(row, mode):
    if row.get("passed"):
        if mode == "associate-control":
            return "passed", "Group confirmed", "No TX. Offline", "Test association"
        if mode == "authorize":
            return "passed", "WPA2 authorized", "Trial ended. Offline", "Test data"
        return "passed", "Associated", "No keys. Offline", "Test WPA2"
    if row.get("tx_status") == 0x83:
        return "failed", "No Wi-Fi ACK", "0x83. Offline", "Check peer timing"
    if row.get("lmac") == 0x34:
        return "failed", "Radio watchdog", "0x34. Offline", "Check TX timing"
    if row.get("stage") == 3 and not row.get("matched"):
        return "blocked", "Peer unconfirmed", "Offline", "Check group"
    if mode == "authorize":
        if row.get("error") == 17:
            return "blocked", "Need paired group", "Offline", "Check enrollment"
        if row.get("wpa", {}).get("fourth"):
            return "unknown", "WPA2 exchange", "Owner unconfirmed", "Check ThinkPad"
        if row.get("assoc") == 1:
            return "failed", "WPA2 incomplete", "Offline", "Check key replies"
    return "failed", "Association test", "Offline", "Inspect replies"
