"""Decode firmware reports and match acknowledgements to requests."""

import struct

RING = ["stage", "step", "hw", "gp", "dma", "active", "general", "faults", "enabled"]
LOAD = [
    "stage",
    "section",
    "offset",
    "closed",
    "cause",
    "dma",
    "fault_status",
    "fault",
    "page",
    "boot1",
    "boot2",
    "gp",
]
# The first words of the two error tables, as Linux v6.12 names them.
LMAC = [
    "valid",
    "error_id",
    "trm_hw_status0",
    "trm_hw_status1",
    "blink2",
    "ilink1",
    "ilink2",
    "data1",
    "data2",
    "data3",
    "bcon_time",
    "tsf_low",
]
UMAC = [
    "valid",
    "error_id",
    "blink1",
    "blink2",
    "ilink1",
    "ilink2",
    "data1",
    "data2",
    "data3",
    "umac_major",
    "umac_minor",
    "frame_pointer",
]
RFH = ["free_read", "used_write", "status", "free_write"]
MORE = ["umac_pc", "lmac_pc", "power", "scheduler"]
# Where the firmware file says its INIT image keeps the two tables.
TABLES = {"lmac_error_table": "0046f3e0", "umac_error_table": "008800c4"}
RUNTIME_TABLES = TABLES | {"lmac_error_table": "00813a30"}
# What the firmware reports when the scheduler's mode was not set.
STOPPED = {"lmac": "00001044", "umac": "20000070"}


def ring(raw):
    seen = dict(zip(RING, struct.unpack("<9I", raw), strict=True))
    for name in ("hw", "gp", "dma", "active", "general"):
        seen[name] = f"{seen[name]:08x}"
    return seen


def header(packet):
    size = (int.from_bytes(packet[:4], "little") & 0x3FFF) + 4
    sequence = int.from_bytes(packet[6:8], "little")
    return {
        "bytes": size,
        "command": packet[4],
        "group": packet[5],
        "sequence": f"{sequence:04x}",
    }


def message(packet):
    """The first receive buffer, read as the sequencer in wifi_9560.c does."""
    seen = header(packet)
    status, flags = struct.unpack_from("<2H", packet, 8)
    seen |= {"status": f"{status:04x}", "flags": f"{flags:04x}"}
    if (seen["command"], seen["group"]) != (1, 0):
        kind = "other"
    elif seen["bytes"] != 76 or not int(seen["sequence"], 16) & 0x8000:
        kind = "malformed"
    elif status != 0xCAFE:
        kind = "firmware error"
    else:
        kind = "rf kill" if flags & 1 else "alive"
    if kind in ("alive", "rf kill"):
        # The layout Linux v6.12 calls iwl_alive_ntf_v3.
        words = struct.unpack_from("<16I", packet, 12)
        seen |= {
            "firmware": f"{words[0]}.{words[1]:08x}",
            "lmac_error_table": f"{words[4]:08x}",
            "scheduler_base": f"{words[9]:08x}",
            "umac_error_table": f"{words[14]:08x}",
        }
    return seen | {"kind": kind}


def load(raw):
    words = struct.unpack("<32I", raw)
    seen = dict(zip(LOAD, words[:12], strict=True))
    fault, page = seen.pop("fault"), seen.pop("page")
    seen["closed"] &= 0xFFF
    for name in ("cause", "dma", "boot1", "boot2", "gp"):
        seen[name] = f"{seen[name]:08x}"
    if seen["fault_status"] & 2:
        # The first page the unit refused the radio.
        seen["fault"] = {
            "requester": f"{fault & 0xFFFF:04x}",
            "reason": fault >> 16 & 255,
            "access": {2: "write", 3: "read"}.get(fault >> 24 & 3, "unknown"),
            "page": f"{page:x}",
        }
    if seen["closed"]:
        packet = struct.pack("<20I", *words[12:])
        seen["message"] = message(packet) | {"hex": packet.hex()}
    return seen


def why(raw):
    """The radio's own account of a start that produced no message."""
    words = [f"{word:08x}" for word in struct.unpack("<32I", raw)]
    return {
        "lmac": dict(zip(LMAC, words[:12], strict=True)),
        "umac": dict(zip(UMAC, words[12:24], strict=True)),
        "ring": dict(zip(RFH, words[24:28], strict=True)),
        **dict(zip(MORE, words[28:], strict=True)),
    }


def command_report(raw, mode):
    """Match the completion to slot zero and the cache read we issued."""
    values = struct.unpack("<21I", raw)
    fields = [
        "stage",
        "before",
        "baseline",
        "after",
        "id",
        "sent",
        "elapsed_us",
        "faults",
        "sched",
        "read",
        "write",
        "status",
        "gp",
        "cause",
        "dma",
        "error",
    ]
    row = dict(zip(fields, values[:16], strict=True))
    for name in fields[8:]:
        row[name] = f"{row[name]:08x}"
    packet = raw[64:]
    reply = header(packet)
    offset, size, section, status, version = struct.unpack_from("<4HI", packet, 8)
    common = (
        row["before"] == row["baseline"] == 2
        and not row["faults"]
        and row["sched"] == "00817080"
    )
    if row["after"] == 3 and row["id"] == 3:
        row["reply"] = reply | {
            "offset": offset,
            "size": size,
            "section": section,
            "status": status,
        }
    if mode == "no-kick":
        row["passed"] = (
            common
            and row["stage"] == 3
            and row["sent"] == 0
            and row["after"] == 2
            and row["elapsed_us"] >= 200000
        )
    else:
        row["passed"] = (
            mode == "command"
            and common
            and row["stage"] == 4
            and row["sent"] == 1
            and row["after"] == row["id"] == 3
            and reply["bytes"] == 20
            and reply["command"] == 0x88
            and reply["sequence"] == "0000"
            and reply["group"] in (0, 1)
            and (offset, size, section, status) == (0, 4, 1, 0)
            and version not in (0, 0xFFFFFFFF)
        )
        if row["passed"]:
            row["nvm_version"] = f"{version:08x}"
    return row


def alive(seen, runtime=False):
    tables = RUNTIME_TABLES if runtime else TABLES
    said = seen.get("message", {})
    return (
        said.get("kind") == "alive"
        and not seen["fault_status"]
        and all(said[name] == at for name, at in tables.items())
        and (
            not runtime
            or (
                seen["section"] == 8
                and seen["stage"] == 4
                and said["firmware"] == "46.7e3e4b69"
            )
        )
    )


INIT_FIELDS = [
    "stage",
    "error",
    "next",
    "consumed",
    "last",
    "bytes",
    "faults",
    "gp",
    "chains",
    "regulatory",
    "sections",
    "records",
    "stored",
    "complete",
    "stopped",
    "ignored",
    "valid24",
    "active24",
    "papd",
    "tx_power",
    "largest",
    "packed",
]


async def init_report(op, page):
    data = (await op.request(offset=page)).data
    return dict(
        zip(INIT_FIELDS, struct.unpack(f"<{len(INIT_FIELDS)}I", data), strict=True)
    )


async def page_report(op):
    names = (
        "stage",
        "mapped",
        "flags",
        "before",
        "after",
        "header",
        "length",
        "faults",
        "elapsed_us",
        "restored",
    )
    raw = (await op.request(offset=30)).data
    return dict(zip(names, struct.unpack("<10I", raw), strict=True))


def page_ack(row):
    return (
        row["stage"] == 4
        and row["mapped"] == row["restored"] == 1
        and row["flags"] == 0x303
        and row["before"] == 1
        and 2 <= row["after"] <= 8
        and row["header"] in (0x4F, 0x14F)
        and 4 <= row["length"] <= 4092
        and not row["faults"]
    )


async def phy_report(op):
    names = (
        "stage",
        "sent",
        "replies",
        "consumed",
        "last",
        "error",
        "faults",
        "events",
        "bytes",
    )
    data = (await op.request(offset=31)).data
    return dict(zip(names, struct.unpack("<9I", data), strict=True))


def phy_ack(row):
    return (
        row["stage"] == 3
        and row["sent"] == row["replies"] == 13
        and row["bytes"] == 24748
        and not (row["error"] or row["faults"])
    )


async def profile_report(op, direct=False):
    names = (
        "stage",
        "replies",
        "error",
        "faults",
        "last",
        "length",
        "status",
        "country",
        "source",
        "count",
        "valid_24",
        "channel_36",
    )
    if direct:
        names += ("channel_1",)
    data = (await op.request(offset=32)).data
    return dict(zip(names, struct.unpack(f"<{len(names)}I", data), strict=True))


def profile_ack(row):
    return (
        row["stage"] == 3
        and row["replies"] == 2
        and not (row["error"] or row["faults"])
        and row["count"] in (39, 51)
        and row["length"] == 16 + 4 * row["count"]
        and row["status"] in (0, 1)
    )


async def station_report(op):
    names = (
        "stage",
        "sent",
        "replies",
        "error",
        "faults",
        "cause",
        "elapsed_us",
        "bound",
        "unbound",
        "last",
        "lmac_error",
        "umac_error",
    )
    data = (await op.request(offset=34)).data
    return dict(zip(names, struct.unpack("<12I", data), strict=True))


def station_ack(row):
    return (
        row["stage"] == 3
        and row["sent"] == row["replies"] == 6
        and row["bound"] == row["unbound"] == 1
        and not (row["error"] or row["faults"] or row["cause"] & 0x22000000)
        and not (row["lmac_error"] or row["umac_error"])
    )


async def aux_report(op):
    names = (
        "stage",
        "sent",
        "replies",
        "error",
        "faults",
        "cause",
        "elapsed_us",
        "last",
        "initial",
        "enabled",
        "disabled",
        "read",
        "write",
        "enable_echo",
        "disable_echo",
        "added",
        "lmac_error",
        "umac_error",
        "remove_bytes",
        "remove_word",
    )
    data = (await op.request(offset=35)).data
    return dict(zip(names, struct.unpack("<20I", data), strict=True))


def aux_ack(row):
    return (
        row["stage"] == 3
        and row["sent"] == row["replies"] == 5
        and row["added"] == 1
        and row["remove_bytes"] == 4
        and row["enable_echo"] == 0x01080100
        and row["disable_echo"] == 0x01080100
        and row["enabled"] & 15 == 13
        and not ((row["initial"] | row["disabled"]) & 8)
        and not ((row["read"] | row["write"]) & 255)
        and not (row["error"] or row["faults"] or row["cause"] & 0x22000000)
        and not (row["lmac_error"] or row["umac_error"])
    )
