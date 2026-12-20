"""Association with the ThinkPad's own temporary protected group only."""

import os
import re
import struct
import subprocess
from hashlib import sha256

from bench import wifi_direct as direct
from bench.x86_ble import check
from tools import live_x86

SINGLE_TRANSFERS = ("transfer", "transfer-24", "transfer-window")
BOOKS = ("handbook", "library")
SERVICES = ("resident", *BOOKS)
TRANSFERS = (*SINGLE_TRANSFERS, "linked", *SERVICES)
APPLICATION = ("message", *TRANSFERS)
RESIDENT_VERSION = 72
RESIDENT_TEMPLATE = "cbd0b3a972768659763fad41a8bb027023069aa8ee35a1f31f7f29b4db0a59a7"
HANDBOOK_TEMPLATE = "f2ce6a6f7e5e32159dc0daa7098648e048898f50c44846164e376193c5391958"
LIBRARY_VERSION = 76
LIBRARY_TEMPLATE = "8aea4c2f0efdf94a6e0100e1ab21f79d524cbeb28efb5d152ce01a2504905453"
LINKED_VERSION = 71
LINKED_TEMPLATE = "077ca02168ed1a17271f9a8f881cbc814cc583e6eb90435c580574f8e47f6bdb"
LINKED_OBJECTS = direct.LINKED_OBJECTS
PAIRED = ("authorize", *APPLICATION)
WINDOW_VERSION = 70
WINDOW_TEMPLATE = "33413ee9d83cb34b0598cc9dbef0020fb6cb3fa33e25a8fa39283e8738d5856c"
TRANSFER_24_VERSION = 69
TRANSFER_24_TEMPLATE = (
    "12ae1fa8758cb240464d9b327297d452e06498def54b9ab345c781220b9d7ba3"
)
TRANSFER_VERSION = 68
TRANSFER_TEMPLATE = "e0194f07fe518fdc63f089ad43d491d691b3e3b41e034b3351edf26755719b7e"
MODES = ("associate-control", "associate", *PAIRED)
MESSAGE_VERSION = 67
MESSAGE_TEMPLATE = "98590236d2d914ae90a55118ae70b820d03fffc73e58c542f49aba88444eae93"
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


def recorded_program(mode):
    """Only for earlier evidence and rebuilding the installed USB catalog."""
    check(mode in MODES, "Unknown station mode")
    return {
        "resident": (RESIDENT_VERSION, RESIDENT_TEMPLATE),
        "handbook": (73, HANDBOOK_TEMPLATE),
        "library": (LIBRARY_VERSION, LIBRARY_TEMPLATE),
        "linked": (LINKED_VERSION, LINKED_TEMPLATE),
        "authorize": (WPA_VERSION, WPA_TEMPLATE),
        "message": (MESSAGE_VERSION, MESSAGE_TEMPLATE),
        "transfer": (TRANSFER_VERSION, TRANSFER_TEMPLATE),
        "transfer-24": (TRANSFER_24_VERSION, TRANSFER_24_TEMPLATE),
        "transfer-window": (WINDOW_VERSION, WINDOW_TEMPLATE),
    }.get(mode, (VERSION, TEMPLATE))


# Current paired programs stop an interrupted handshake before any
# application work. Keep historical images out of the live selection.
STATIONS = {
    "authorize": (
        77,
        "42127e58e8c0141df5ee770f8e1758fb8c5040a7d0a65dc7a4dcfcddb5a1c0ba",
    ),
    "message": (78, "40183190d9893a6ded08bf20665f6afdc9820b893269b7af9e46f672a29d7b6f"),
    "transfer": (
        79,
        "bff2374192cfc5d88ab931259f37037d44054d1b93544497b35d41a530f66cb5",
    ),
    "transfer-24": (
        80,
        "4d4cb6e6b2191eb223fa4a95e9e97878d7fba921121fdf2b824fb8661094e9f5",
    ),
    "transfer-window": (
        81,
        "5dc27c7b041e3708aafedf66e14ff1b50ff654dbd923a2cab9a4022a2917a6cd",
    ),
    "linked": (82, "f0da17bc07bab1ef4d61fb896f77160d4a000ed0898d06a588826d6a2f5698b0"),
    "resident": (
        83,
        "92060c8696dd0aad837cd67f99b2241355deb3efe156772cec42925281d8d63f",
    ),
    "handbook": (
        84,
        "a652f4063f1edd7a01f3dc7dc4956a840befd90089a7b0a8e14ed32f544d28fb",
    ),
    "library": (85, "e43ca6eda409656e4231d9a74292e31f431dc7548c5a61efbf46f592681960b5"),
}


def program(mode):
    if mode in PAIRED:
        return STATIONS[mode]
    return recorded_program(mode)


def bind_catalog_guest(raw, mode):
    """Exercise the old USB stager with the radio disabled."""
    return _bind(raw, None, mode, recorded_program(mode)[1])


def bind(raw, peer, mode):
    return _bind(raw, peer, mode, program(mode)[1])


def _bind(raw, peer, mode, expected):
    header = live_x86.HEADER
    check(
        sha256(raw[: header.size]).hexdigest() == expected,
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
        return direct.station_authorized(local)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


async def application_report(op, mode):
    """Read the latest challenge and transfer before another request resets them."""
    row = {}
    if mode in APPLICATION:
        names = [
            "sent",
            "protected_rx",
            "status",
            "length",
            "checked",
            "matched",
            "verified",
            "elapsed_us",
        ]
        reply = (await op.request(offset=39)).data
        row["message"] = dict(zip(names, struct.unpack("<8I", reply), strict=True))
    if mode in TRANSFERS:
        names = [
            "down",
            "up",
            "checked",
            "confirmed",
            "down_us",
            "up_us",
            "reads",
            "writes",
            "polls",
            "timeouts",
            "rejected",
            "duplicates",
            "last_size",
            "status",
            "clear",
            "error",
        ]
        if mode in ("transfer-window", "linked", *SERVICES):
            names.extend(("batches", "largest"))
        reply = (await op.request(offset=40)).data
        row["transfer"] = dict(
            zip(names, struct.unpack(f"<{len(names)}I", reply), strict=True)
        )
    return row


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
    if mode in PAIRED:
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
    if mode in APPLICATION:
        row.update(await application_report(op, mode))
    if mode == "linked":
        data = struct.unpack("<32I", (await op.request(offset=41)).data)
        keys = (
            "completed",
            "reads",
            "writes",
            "polls",
            "timeouts",
            "rejected",
            "duplicates",
            "elapsed_us",
        )
        series = dict(zip(keys, data[:8], strict=True))
        series["times_us"] = [list(data[i : i + 3]) for i in range(8, 32, 3)]
        row["series"] = series
    return row


def message_ok(m):
    return (
        m["sent"] == m["verified"] == 72
        and m["protected_rx"] >= 1
        and m["status"] & 0xFCF == 0xA4F
        and m["length"] in (112, 116, 120, 124)
        and m["checked"] == m["matched"] == 1
        and m["elapsed_us"] > 0
    )


def radio_ok(r):
    return (
        r["same_group"]
        and r["event"] in (1, 2)
        and r["power"] == r["started"] == r["matched"] == r["seen"] == r["rx"] == 1
        and r["sent"] == r["replies"] == 9
        and r["added"] == r["updated"] == 1
        and r["queue"] == 0x05080000
        and r["config"] & 15 == 11
        and not (r["lmac"] or r["umac"] or r.get("dma_error"))
        and not (r["faults"] or r["cause"] & 0x22000000 or r["ended"])
    )


def can_reassociate(result, mode):
    """One changed offer before mutual confirmation, with verified cleanup."""
    load = result.get("load", {})
    row = load.get("join", {})
    wpa = row.get("wpa", {})
    if mode not in PAIRED or wpa.get("error") != 16:
        return False
    trial = load.get("build", {})
    try:
        healthy = radio_ok(row)
    except (KeyError, TypeError):
        return False
    return (
        healthy
        and result.get("mode") == mode
        and result.get("platform") == "physical"
        and "previous_association" not in result
        and "unfinished" not in result
        and all(
            result.get(k) is True
            for k in ("alive", "translation_off", "stop_confirmed", "restored")
        )
        and load.get("paging", {}).get("passed") is True
        and (trial.get("trial"), trial.get("template_header_sha256")) == program(mode)
        and row.get("same_group") is True
        and row.get("authorized") is False
        and row.get("error") == 18
        and row.get("stage") in (5, 6)
        and (row.get("tx"), wpa.get("second")) in ((2, 0), (3, 1))
        and row.get("assoc") == 1
        and wpa.get("first") == wpa.get("cleared") == 1
        and all(
            wpa.get(k) == 0
            for k in (
                "third",
                "fourth",
                "mic",
                "wrapped",
                "pair_status",
                "group_status",
            )
        )
        and not any(row.get(k) for k in ("batches", "deliveries", "live_edit"))
        and (
            mode not in SERVICES
            or (
                row.get("service", {}).get("completed") == 0
                and row.get("service", {}).get("commands") == 0
                and row.get("service", {}).get("cleared") == 1
            )
        )
        and (mode not in APPLICATION or row.get("message", {}).get("sent") == 0)
    )


def paired_ok(r):
    w = r["wpa"]
    return (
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
    )


def passed(r, mode):
    if r["error"] or not radio_ok(r):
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
    if mode in PAIRED:
        if not paired_ok(r):
            return False
        count = 4
        if mode in APPLICATION:
            m = r["message"]
            if not message_ok(m):
                return False
            count = 5
    elif mode == "associate":
        count = 2
    else:
        return False
    stage = count + 3
    if mode == "handbook":
        from bench import wifi_handbook

        return wifi_handbook.passed(r)
    if mode == "library":
        from bench import wifi_library

        return wifi_library.passed(r)
    if mode in TRANSFERS:
        t = r["transfer"]
        if mode in ("transfer-window", "linked", "resident") and not (
            t["largest"] == 3 and 6 <= t["batches"] <= t["writes"] <= 3 * t["batches"]
        ):
            return False
        stage = 9
        count = 5 + t["reads"] + t["writes"] + t["polls"]
        if not (
            t["down"] == t["up"] == 65535
            and t["checked"] == t["confirmed"] == 16384
            and t["reads"] >= 4
            and t["writes"] >= 16
            and t["polls"] >= 1
            and 26 <= count <= 32
            and min(t["down_us"], t["up_us"]) > 0
            and t["status"] & 0xFCF == 0xA4F
            and t["last_size"] in (116, 120, 124, 128)
            and t["clear"] == 1
            and not t["error"]
            and not t["rejected"]
        ):
            return False
        if mode == "resident":
            from bench import wifi_service

            return wifi_service.passed(r)
        if mode == "linked":
            series = r["series"]
            times = series["times_us"]
            stage = 10
            count = (
                4
                + LINKED_OBJECTS
                + sum(series[k] for k in ("reads", "writes", "polls"))
            )
            if not (
                series["completed"] == len(times) == LINKED_OBJECTS
                and all(len(v) == 3 and min(v) > 0 for v in times)
                and times[-1] == [m["elapsed_us"], t["down_us"], t["up_us"]]
                and sum(map(sum, times)) + 100000
                <= series["elapsed_us"]
                <= r["elapsed_us"]
                and not series["rejected"]
                and series["reads"] >= 4 * (LINKED_OBJECTS - 1) + t["reads"]
                and series["writes"] >= 16 * (LINKED_OBJECTS - 1) + t["writes"]
                and series["polls"] >= LINKED_OBJECTS - 1 + t["polls"]
                and series["timeouts"] >= t["timeouts"]
                and series["duplicates"] >= t["duplicates"]
                and count <= 224
                and r["consumed"] <= r["closed"] <= r["posted"] <= 504
            ):
                return False
    return (
        r["stage"] == stage
        and r["control"] == 0
        and r["tx"] == r["tx_done"] == r["rd"] == r["wr"] == count
        and r["tx_length"] == 44
        and r["tx_status"] == r["auth"] == r["assoc"] == 1
        and 0 < r["aid"] <= 2007
    )


def outcome(row, mode):
    if row.get("wpa", {}).get("error") == 16:
        return "failed", "Offer changed", "Offline", "Check group and retry"
    if row.get("passed"):
        if mode == "associate-control":
            return "passed", "Group confirmed", "No TX. Offline", "Test association"
        if mode == "handbook":
            detail = "BT recovered" if row["book"]["missed"] else "Wi-Fi receipt"
            return "passed", "1 MiB handbook", f"{detail}. Offline", "Bluetooth ready"
        if mode == "library":
            count = row["service"]["completed"]
            return (
                "passed",
                "Wi-Fi library",
                f"{count} MiB on 1 link. Offline",
                "Bluetooth ready",
            )
        if mode == "resident":
            count = row["service"]["completed"]
            return (
                "passed",
                "Wi-Fi service",
                f"{count} verified. Offline",
                "Ready for next link",
            )
        if mode == "linked":
            return (
                "passed",
                "128 KiB each way",
                "8 on 1 link. Offline",
                "Test longer link",
            )
        if mode in TRANSFERS:
            return "passed", "16 KiB each way", "Verified. Offline", "Test larger file"
        if mode == "message":
            return (
                "passed",
                "Wi-Fi reply verified",
                "Trial ended. Offline",
                "Test transfer",
            )
        if mode == "authorize":
            return "passed", "WPA2 authorized", "Trial ended. Offline", "Test data"
        return "passed", "Associated", "No keys. Offline", "Test WPA2"
    if mode == "handbook" and row.get("stage") == 11:
        detail = "Check receipt" if row["book"]["commits"] else "No publication"
        return "failed", "Handbook test", f"{detail}. Offline", "Inspect result"
    if mode in ("resident", "library") and row.get("stage") == 11:
        station = row["service"]
        if mode == "library" and row["book"]["missed"] and not row["book"]["seen"]:
            # The slot was published locally. No receipt was acknowledged.
            return (
                "failed",
                "Receipt unconfirmed",
                f"{station['completed'] - 1} confirmed. Offline",
                "Check peer receipt",
            )
        label = "confirmed" if mode == "library" else "verified"
        detail = f"{station['completed']} {label}. Offline"
        if not station["commands"] and not station["error"]:
            return (
                "paused",
                "Station stopped",
                "No requests. Offline",
                "Ready for next link",
            )
        issue = {
            16: "Firmware stopped",
            24: "Reply timeout",
            25: "Transfer deadline",
            30: "TX timeout",
            32: "Enrollment expired",
            33: "Station cancelled",
        }.get(station["error"], "Station incomplete")
        return "failed", issue, detail, "Check station report"
    if row.get("tx_status") == 0x83:
        return "failed", "No Wi-Fi ACK", "0x83. Offline", "Check peer timing"
    if row.get("lmac") == 0x34:
        return "failed", "Radio watchdog", "0x34. Offline", "Check TX timing"
    if row.get("stage") == 3 and not row.get("matched"):
        return "blocked", "Peer unconfirmed", "Offline", "Check group"
    if mode in PAIRED:
        if row.get("error") == 17:
            return "blocked", "Need paired group", "Offline", "Check enrollment"
        if mode in TRANSFERS and row.get("message", {}).get("verified"):
            return "failed", "Transfer incomplete", "Offline", "Check receipt"
        if mode in APPLICATION and row.get("wpa", {}).get("fourth"):
            if row.get("message", {}).get("verified"):
                return (
                    "unknown",
                    "Wi-Fi reply seen",
                    "Check peer. Offline",
                    "Check ThinkPad",
                )
            return "failed", "No verified reply", "Offline", "Check ThinkPad"
        if row.get("wpa", {}).get("fourth"):
            return "unknown", "WPA2 exchange", "Owner unconfirmed", "Check ThinkPad"
        if row.get("assoc") == 1:
            return "failed", "WPA2 incomplete", "Offline", "Check key replies"
    return "failed", "Association test", "Offline", "Inspect replies"
