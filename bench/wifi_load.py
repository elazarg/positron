"""Load the INIT firmware into the Predator's radio and collect its ALIVE message.

One command turns translation on, prepares a receive ring, loads the
firmware cached in RAM, polls for the message, resets the radio and
turns translation off again. With --bare it leaves out the scheduler's
mode and collects the radio's error tables instead. --command requests
the cached NVM version. --no-kick configures the same queue but leaves
the write pointer at zero. --settings continues through the PHY and
regulatory cache reads. --calibrate also requests INIT calibration
and stops the radio locally before reporting its result.
--runtime follows calibration with a fresh ring and a runtime ALIVE check.
--paging sends the paging layout. --phy also applies the calibration records.
--profile configures Bluetooth coexistence and reads current channel flags.
--beacon checks for the current lab router's beacon on channel 36.
--beacon-control uses the same passive request with an impossible match.
--direct and --direct-control use the ThinkPad's group owner on channel 1.
--station adds and removes an unassociated station without sending a frame.
--aux configures and closes an empty auxiliary transmit queue.
--associate and --associate-control test the temporary ThinkPad group.
--authorize uses the paired group for one WPA2 exchange, then resets.
--message also verifies a reply from the paired ThinkPad before reset.
--transfer returns a generated 16 KiB test object to that ThinkPad.
--transfer-24 changes only the requested rate for the return blocks.
--transfer-window also submits up to three return blocks together.
"""

import asyncio
import json
import struct
import sys
from pathlib import Path

from bench import wifi_beacon as beacon
from bench import wifi_board as board
from bench import wifi_join as join
from bench import wifi_wake as wake
from bench.operator.progress import Progress
from bench.x86_ble import check

INIT_SHA = "9e5b91d35e640e44c7893dcdcc6dfd43a8720001bd6c80bc96457869d4687c31"
LOCAL_STOP_SHA = "7efb8698f721daec63d5a2d55860555c83562c6631051ec08f13d748b95f6ad9"
PAGING_SHA = "fe45cf50598a5f1b09e57786a7a67662b9744bc4258237cd7efb424c3d1618a8"
PHY_SHA = "c126909fef340010c2037b038ce27fef00497dd79fa2c203e098e0ee1dc811aa"
PROFILE_SHA = "7e53fee982d4f60daff32125cd8b43abdfabec8630893127df8a6efa9a749d40"
STATION_SHA = "83c05cd283245e74216ae81aa521dc6d04c4c0d749cf95c237cfe2bbc9b8698a"
AUX_SHA = "2fbcdc0bfe87b7df0962fccef1fef31750839042ef39d535767b84811cce68d2"
CHANNEL_ONE = ("station", "aux", *beacon.DIRECT, *join.MODES)
PROFILE = ("profile", *CHANNEL_ONE, *beacon.ROUTER)
APPLY_PHY = ("phy", *PROFILE)
PAGED = ("paging", *APPLY_PHY)
RUNTIME = ("runtime", *PAGED)
RUNTIME_SHA = "88e327ebed6ddaf8e5a20e2c07bfa41367a14a9a01aa897ed3438c502e51aa58"
CONTINUE = ("settings", "calibrate")
RING_SHA = "e3deeef4cb64010f8eaf58b5444a3dc9ead14370bb16a28a7bdbe3e7c49b9ff1"
LOAD_SHA = "e6a62ef6702ca26850b9cbd8c781f32e0a695bf7cc6d25a48cbe4029982e3ccf"
QUEUE_SHA = "a5332149559c2231c44a5d05c5b89cd94f6cc59d7916c5da77c61a495d810e39"
COMMAND_SHA = "bc551a14cc928c34bf85755ec4528b852c02e40896aa7234d3e181cd8f0e465c"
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
SECTIONS, POLLS, PAUSE = 9, 40, 0.1
# What the firmware reports when the scheduler's mode was not set.
STOPPED = {"lmac": "00001044", "umac": "20000070"}


class Unfinished(ValueError):
    """A cycle that stopped part of the way, with what it had collected."""

    def __init__(self, message, partial):
        super().__init__(message)
        self.partial = partial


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


async def prepare(op, physical, bare):
    idle = ring((await op.request(offset=24)).data)
    if not physical:
        check(idle["stage"] == 0, f"Acted without a radio {idle}")
        same = ring((await op.request(offset=25 + bare)).data)
        check(same == idle, f"Acted without a radio {same}")
        return idle
    check(idle["stage"] == 1, f"Radio not adopted {idle}")
    seen = ring((await op.request(offset=25 + bare)).data)
    check(
        seen["stage"] == 4 and seen["enabled"] and not seen["faults"],
        f"No receive ring {seen}",
    )
    return seen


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


async def finish_init(op, physical, mode, trial):
    steps = trial["steps"] = []
    trial["passed"] = False
    if not physical:
        for page in range(24, 30):
            check(
                not any((await init_report(op, page)).values()), "Acted without a radio"
            )
        return
    try:
        for page in range(24, 29 if mode == "calibrate" else 27):
            row = await init_report(op, page)
            steps.append(row)
            # Only calibration reaches page 28. It stops on the Predator
            # before reporting, including when a command failed earlier.
            if mode == "calibrate" and row["stopped"]:
                trial["stop"] = row
            if (
                row["stage"] != page - 22
                or row["error"]
                or row["faults"]
                or row["stopped"] != int(page == 28)
                or row["next"] != page - 24
            ):
                return
        masks = row["chains"]
        passed = bool(
            masks & 3
            and masks & 0x30
            and 28 <= row["regulatory"] <= 512
            and (
                mode == "settings"
                or (
                    row["complete"] == 1
                    and row["sections"] == 0x36
                    and row["records"] >= 4
                    and 0 < row["stored"] <= 14 * 4096
                )
            )
        )
    finally:
        if "stop" not in trial:
            trial["stop"] = await init_report(op, 29)
        check(
            trial["stop"]["stopped"] == 1, "INIT stop unconfirmed, keep pages reserved"
        )
    trial["passed"] = passed and not trial["stop"]["faults"]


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


async def feed(op, physical, mode=None, partial=None):
    # A caller's dictionary keeps what was collected if the cycle stops.
    result = {} if partial is None else partial
    handoff = False
    runtime = mode in RUNTIME
    continuing = mode in CONTINUE
    if continuing:
        mode = "command"
    idle = load((await op.request(offset=24)).data)
    if not physical:
        check(idle["stage"] == 0, f"Acted without a radio {idle}")
        if mode in join.MODES:
            row = await join.report(op, mode)
            check(
                not any(row.pop("wpa", {}).values())
                and not any(row.pop("message", {}).values())
                and not any(row.pop("transfer", {}).values())
                and not any(row.values()),
                "Acted without a radio",
            )
        if mode == "aux":
            check(not any((await aux_report(op)).values()), "Acted without a radio")
        if mode == "station":
            check(not any((await station_report(op)).values()), "Acted without a radio")
        if mode in beacon.MODES:
            check(not any((await beacon.report(op)).values()), "Acted without a radio")
        if mode in PROFILE:
            flags = await profile_report(op, mode in CHANNEL_ONE)
            check(not any(flags.values()), "Acted without a radio")
        if mode in APPLY_PHY:
            check(not any((await phy_report(op)).values()), "Acted without a radio")
        if mode in PAGED:
            check(not any((await page_report(op)).values()), "Acted without a radio")
        if mode and not runtime:
            for page in (30, 31):
                check(
                    (await op.request(offset=page)).data == bytes(84),
                    "Acted without a radio",
                )
        result["loaded"] = idle
        return result
    try:
        check(idle["stage"] == 2, f"Firmware or radio not ready {idle}")
        loaded = load((await op.request(offset=25)).data)
        seen, polls, trail = loaded, 0, []
        # The loader took every section. Give the firmware four seconds.
        while loaded["stage"] == 4 and polls < POLLS:
            await asyncio.sleep(PAUSE)
            seen, polls = load((await op.request(offset=26)).data), polls + 1
            if not trail or trail[-1][1] != seen["cause"]:
                trail.append([polls, seen["cause"]])
            if seen["closed"]:
                break
        result |= {"loaded": loaded, "polls": polls, "trail": trail, "seen": seen}
        if (not mode or runtime) and loaded["stage"] == 4 and not seen["closed"]:
            result["error"] = why((await op.request(offset=28)).data)
        if seen["closed"] > 1:
            result["second"] = header((await op.request(offset=29)).data)
        if mode in PAGED and alive(seen, True) and seen["closed"] == 1:
            result["paging"] = await page_report(op)
            if mode in APPLY_PHY and result["paging"]["stage"] == 4:
                reply = await phy_report(op)
                result["phy"] = reply | {"passed": phy_ack(reply)}
                if mode in PROFILE and result["phy"]["passed"]:
                    flags = await profile_report(op, mode in CHANNEL_ONE)
                    result["profile"] = flags | {"passed": profile_ack(flags)}
                    if mode in beacon.MODES and result["profile"]["passed"]:
                        result["beacon"] = await beacon.report(op)
                    if mode in join.MODES and result["profile"]["passed"]:
                        result["join"] = await join.report(op, mode)
                    if mode == "station" and result["profile"]["passed"]:
                        reply = await station_report(op)
                        result["station"] = reply | {"passed": station_ack(reply)}
                    if mode == "aux" and result["profile"]["passed"]:
                        reply = await aux_report(op)
                        result["aux"] = reply | {"passed": aux_ack(reply)}
        if mode and not runtime and alive(seen) and seen["closed"] == 2:
            page = 30 if mode == "command" else 31
            result["command"] = command_report(
                (await op.request(offset=page)).data, mode
            )
            if result["command"]["faults"]:
                # Keep the record. The off switch will refuse to clear it.
                again = load((await op.request(offset=26)).data)
                result["command"]["fault"] = again.get("fault")
            elif (
                continuing
                and result["command"]["passed"]
                and result["command"]["nvm_version"] == "00001135"
            ):
                handoff = result["handoff"] = True
        return result
    finally:
        if not handoff:
            await stop_loader(op, idle)
            if "paging" in result:
                row = await page_report(op)
                result["paging"] = row | {"passed": page_ack(row)}


async def stop_loader(op, idle):
    last = load((await op.request(offset=27)).data)
    check(last["stage"] != 6, "DMA stop timed out, pages quarantined")
    check(
        last["stage"] == 5 or not (last["stage"] or idle["stage"]),
        f"Radio not reset {last}",
    )


async def observe(tmp, op, key, platform, bare=False, mode=None):
    if mode not in RUNTIME:
        return await cycle(tmp, op, key, platform, bare, mode)
    check(not bare, "Need a normal calibration before runtime")
    if mode in join.PAIRED and platform == "physical":
        join.group()  # Avoid a calibration cycle when the owner is absent.
    calibration = await cycle(tmp, op, key, platform, False, "calibrate")
    init = calibration.get("init", {})
    if platform == "physical" and not (
        init.get("passed")
        and calibration["stop_confirmed"]
        and calibration["translation_off"]
        and calibration["restored"]
    ):
        return calibration | {"runtime_skipped": True}
    if platform == "physical" and mode in APPLY_PHY:
        stop = init["stop"]
        if (
            stop["chains"],
            stop["records"],
            stop["stored"],
            stop["papd"],
            stop["tx_power"],
        ) != (0x33, 11, 24748, 1, 255):
            return calibration | {"runtime_skipped": True}
    try:
        result = await cycle(tmp, op, key, platform, False, mode)
    except Unfinished as error:
        error.partial["calibration"] = calibration
        raise
    return result | {"calibration": calibration}


async def cycle(tmp, op, key, platform, bare, mode):
    source = Path(__file__)
    physical = platform == "physical"
    runtime = mode in RUNTIME
    live = source.with_name("wifi_live.h")
    prior = await board.ready(op)
    if mode:
        check(
            prior["generation"] == 13
            and not bare
            and mode in ("command", "no-kick", *RUNTIME, *CONTINUE),
            "Need generation 13 and a normal INIT load",
        )
    queues = (source.with_name("wifi_queues.h"),) if mode else ()
    # Prepare every program including cleanup before enabling translation.
    ring_raw, ring_meta = board.template(
        tmp,
        source.with_name("wifi_ring.c"),
        30 if mode else 23,
        QUEUE_SHA if mode else RING_SHA,
        prior=prior,
        includes=(live, source.with_name("wifi_radio.h"), *queues),
    )
    if mode in PAGED:
        version, expected = {
            **dict.fromkeys(beacon.ROUTER, (45, beacon.TEMPLATE)),
            **dict.fromkeys(beacon.DIRECT, (46, beacon.DIRECT_TEMPLATE)),
            **{m: join.program(m) for m in join.MODES},
            "aux": (50, AUX_SHA),
            "station": (47, STATION_SHA),
            "profile": (41, PROFILE_SHA),
            "phy": (40, PHY_SHA),
            "paging": (38, PAGING_SHA),
        }[mode]
        headers = (
            "wifi_runtime.h",
            "wifi_error.h",
            "wifi_queues.h",
            "wifi_scheduler.h",
            "wifi_paging.h",
        )
        if mode in APPLY_PHY:
            headers += ("wifi_phy.h",)
        if mode in PROFILE:
            headers += ("wifi_profile.h",)
        if mode in beacon.MODES:
            headers += ("wifi_beacon.h",)
        if mode == "station":
            headers += ("wifi_station.h",)
        if mode == "aux":
            headers += ("wifi_aux.h",)
        if mode in join.MODES:
            headers += (
                "wifi_aux.h",
                "wifi_station.h",
                "wifi_join.h",
                "wifi_join_run.h",
            )
            if mode in join.PAIRED:
                headers += ("wifi_keys.h", "wifi_rsn.h", "wifi_wpa.h", "wifi_wpa_run.h")
            if mode in join.APPLICATION:
                headers += ("wifi_mac.h", "wifi_message.h", "wifi_message_run.h")
            if mode in join.TRANSFERS:
                headers += ("wifi_transfer.h", "wifi_transfer_run.h")
    elif runtime:
        version, expected = 35, RUNTIME_SHA
        headers = ("wifi_runtime.h", "wifi_error.h")
    elif mode:
        version, expected = 31, COMMAND_SHA
        headers = ("wifi_queues.h", "wifi_send.h", "wifi_scheduler.h")
    else:
        version, expected = 27, LOAD_SHA
        headers = ("wifi_error.h",)
    firmware, meta = board.template(
        tmp,
        source.with_suffix(".c"),
        version,
        expected,
        prior=prior,
        includes=(live, *(source.with_name(name) for name in headers)),
    )
    if mode in join.MODES:
        peer = join.group() if physical else None
        firmware, station_address = join.bind(firmware, peer, mode)
        meta["template_header_sha256"] = meta.pop("header_sha256")
    if mode in beacon.MODES:
        peer = beacon.peer_address(mode) if physical else bytes(6)
        firmware = beacon.bind(firmware, peer, mode)
        meta["template_header_sha256"] = meta.pop("header_sha256")
    if mode in CONTINUE:
        local_stop = mode == "calibrate"
        raw, init_meta = board.template(
            tmp,
            source.with_name("wifi_init.c"),
            63 if local_stop else 39,
            LOCAL_STOP_SHA if local_stop else INIT_SHA,
            prior=prior,
            includes=(live, *queues),
        )
        continuation = board.signed(key, raw)
    off, off_meta = wake.program(tmp, off=True, prior=prior)
    ring_release, loader, switch = (
        board.signed(key, raw) for raw in (ring_raw, firmware, off)
    )
    before = await board.state(op)
    await wake.prepare(tmp, op, key, prior)
    result = {"platform": platform}
    if mode:
        result["mode"] = mode
    try:
        try:
            seen, times = await board.trial(
                op, ring_release, prior, collect=lambda op: prepare(op, physical, bare)
            )
            result["ring"] = {"build": ring_meta, "radio": seen, **times}
            result["load"] = {"build": meta}
            seen, times = await board.trial(
                op,
                loader,
                prior,
                collect=lambda op: feed(op, physical, mode, result["load"]),
            )
            result["load"] |= times
            if mode in CONTINUE and (not physical or result["load"].get("handoff")):
                trial = result["init"] = {"build": init_meta}
                _, times = await board.trial(
                    op,
                    continuation,
                    prior,
                    collect=lambda op: finish_init(op, physical, mode, trial),
                )
                trial.update(times)
            if physical:
                result["stop_confirmed"] = True
        finally:
            # If returning to the dashboard or staging the continuation failed,
            # try a stop-only trial. Never issue a second calibration or override
            # a negative stop acknowledgement.
            if result.get("load", {}).get("handoff") and "stop" not in result.get(
                "init", {}
            ):
                result["recovery"], _ = await board.trial(
                    op, continuation, prior, collect=lambda op: init_report(op, 29)
                )
            # The switch itself refuses an unconfirmed or interrupted shutdown.
            state, times = await board.trial(
                op, switch, prior, collect=lambda op: wake.probe(op, physical, True)
            )
            if mode:
                result["shutdown"] = {"build": off_meta, "radio": state, **times}
        if not physical:
            check(wake.status(op) >> 31 == 0, "Unit still translating")
        result["translation_off"] = True
        check(await board.ready(op) == prior, "Unexpected live state")
        result["restored"] = True
        if mode in join.MODES and physical and "join" in result["load"]:
            row = result["load"]["join"]
            row["same_group"] = False
            try:
                row["same_group"] = peer == join.group()
            except ValueError:
                pass
            if mode in join.PAIRED:
                row["authorized"] = row["same_group"] and join.authorized(
                    station_address
                )
            row["passed"] = join.passed(row, mode)
        if mode in beacon.MODES and physical and "beacon" in result["load"]:
            row = result["load"]["beacon"]
            name = beacon.peer_field(mode)
            row[name] = False
            try:
                row[name] = peer == beacon.peer_address(mode)
            except ValueError:
                pass
            row["passed"] = beacon.passed(row, mode)
        after = await board.state(op)
        result["view_selection_and_mouse_preserved"] = before == after
        if before != after:
            names = ("frames", "edits", "performance", "pin", "held", "mouse_phase")
            result["dashboard_changes"] = [
                name for name, a, b in zip(names, before, after, strict=True) if a != b
            ]
    except (ValueError, OSError, EOFError, struct.error) as error:
        # Whatever stopped the cycle, keep what the radio had already said.
        raise Unfinished(str(error), result) from error
    seen = result["load"].get("seen", {})
    error = result["load"].get("error", {})
    if bare:
        # The same chain without the scheduler's mode must stop the same way.
        result["stopped"] = not seen.get("closed", 1) and STOPPED == {
            name: error.get(name, {}).get("error_id") for name in STOPPED
        }
    return result | {
        # ALIVE with no refused access, naming the tables the file names.
        "alive": alive(seen, runtime),
        "retries": op.retries,
    }


def outcome(result, bare):
    """Report what this particular trial established, including its limits."""
    if result["platform"] != "physical":
        return (
            "passed",
            "Guest shutdown",
            "No radio. Translation off.",
            "Test on hardware",
        )
    if not result.get("stop_confirmed") or not result["translation_off"]:
        return ("unknown", "DMA shutdown", "Stop unverified", "Keep pages reserved")
    if result.get("runtime_skipped"):
        return ("blocked", "Runtime skipped", "Check calibration", "Inspect records")
    if result.get("mode") in APPLY_PHY:
        if (
            result["alive"]
            and result["load"].get("paging", {}).get("passed")
            and result["load"].get("phy", {}).get("passed")
        ):
            if result["mode"] in PROFILE:
                row = result["load"].get("profile", {})
                if not row.get("passed"):
                    return ("failed", "Radio profile", "Offline", "Inspect reply")
                if result["mode"] in beacon.MODES:
                    return beacon.outcome(
                        result["load"].get("beacon", {}), result["mode"]
                    )
                if result["mode"] in join.MODES:
                    return join.outcome(result["load"].get("join", {}), result["mode"])
                if result["mode"] == "station":
                    station = result["load"].get("station", {})
                    if station.get("passed"):
                        return (
                            "passed",
                            "Station tested",
                            "6 replies. Offline",
                            "Check TX queue",
                        )
                    if station.get("stage") == 1:
                        return ("blocked", "Channel 1", "Offline", "Check radio flags")
                    return ("failed", "Station setup", "Offline", "Inspect replies")
                if result["mode"] == "aux":
                    queue = result["load"].get("aux", {})
                    if queue.get("passed"):
                        return (
                            "passed",
                            "TX queue tested",
                            "Empty. Offline",
                            "Check peer join",
                        )
                    if queue.get("stage") == 1:
                        return ("blocked", "TX queue", "Offline", "Check setup")
                    return ("failed", "TX queue", "Offline", "Inspect replies")
                valid = bool(row["channel_36"] & 1)
                return (
                    "passed",
                    "Radio profile",
                    "Ch 36 valid. Offline" if valid else "Ch 36 off. Offline",
                    "Check beacon" if valid else "Check channel",
                )
            return (
                "passed",
                "PHY configured",
                "13 replies. Offline.",
                "Check RF policy",
            )
        return ("failed", "PHY setup", "Offline", "Inspect replies")
    if result.get("mode") == "paging":
        if result["alive"] and result["load"].get("paging", {}).get("passed"):
            return ("passed", "Paging reply", "Runtime offline", "Check PHY records")
        return ("failed", "Runtime paging", "Check cache and reply", "Inspect report")
    if result.get("mode") == "runtime":
        if result["alive"]:
            return ("passed", "Runtime ALIVE", "Offline. Radio reset.", "Check paging")
        return ("failed", "Runtime start", "No verified ALIVE", "Check load report")
    if "mode" in result:
        cmd = result["load"].get("command", {})
        if not cmd.get("passed"):
            return ("failed", "Command trial", "No verified result", "Inspect queue")
        if result["mode"] in CONTINUE:
            trial = result.get("init", {})
            if not trial.get("passed"):
                return ("failed", "INIT incomplete", "Inspect steps", "Check radio")
            if result["mode"] == "settings":
                return ("passed", "Settings read", "Offline", "Try calibration")
            return ("passed", "INIT complete", "Offline", "Check PHY records")
        if result["mode"] == "no-kick":
            return (
                "passed",
                "Queue control",
                "No send. No reply in 200 ms.",
                "Send cache read",
            )
        return (
            "passed",
            "Firmware replied",
            f"NVM {cmd['nvm_version']}. Offline.",
            "Check calibration",
        )
    if bare and result["stopped"]:
        return (
            "passed",
            "Bare control",
            "Error 0x1044. DMA stopped.",
            "Review control",
        )
    if not bare and result["alive"]:
        return (
            "passed",
            "INIT replied",
            "ALIVE, DMA stopped. Offline.",
            "Check first command",
        )
    return (
        "failed",
        "INIT trial",
        "Unexpected firmware result",
        "Inspect trial report",
    )


async def run(args):
    args.off = False
    mode = getattr(args, "mode", None)

    async def experiment(tmp, op, key, platform):
        if not args.progress:
            return await observe(tmp, op, key, platform, args.bare, mode)
        progress = Progress(op)

        async def publish(*fields):
            record = await progress.report("Wi-Fi", *fields)
            print(json.dumps(record), file=sys.stderr, flush=True)

        # Never delay a live trial, a radio reset or the off switch to paint.
        await publish(
            "running",
            {
                "command": "Read NVM version",
                "no-kick": "Queue control",
                "settings": "Read settings",
                "calibrate": "Calibrate radio",
                "runtime": "INIT then runtime",
                "paging": "Runtime paging",
                "phy": "Apply calibration",
                "profile": "Read radio profile",
                "beacon": "Listen on ch 36",
                "beacon-control": "Beacon control",
                "associate-control": "Check direct peer",
                "associate": "Join ThinkPad",
                "authorize": "Test WPA2",
                "message": "Test Wi-Fi reply",
                "transfer": "Transfer 16 KiB",
                "transfer-24": "Request 24 Mbps",
                "transfer-window": "Test 3 at a time",
                "aux": "Test empty TX queue",
                "station": "Test station",
                "direct": "Hear ThinkPad",
                "direct-control": "Direct control",
            }.get(mode, "Bare control" if args.bare else "INIT trial"),
            "Predator" if platform == "physical" else "Guest without radio",
            "Check DMA stop",
        )
        try:
            result = await observe(tmp, op, key, platform, args.bare, mode)
        except Exception:
            try:
                await publish(
                    "unknown",
                    "Trial interrupted",
                    "State unverified",
                    "Check translation",
                )
            except (ValueError, OSError, EOFError, struct.error) as error:
                print(f"Progress unavailable: {error}", file=sys.stderr)
            raise
        try:
            await publish(*outcome(result, args.bare))
        except (ValueError, OSError, EOFError, struct.error) as error:
            print(f"Progress unavailable: {error}", file=sys.stderr)
        return result

    return await wake.run(args, experiment)


if __name__ == "__main__":
    p = board.parser(__doc__)
    p.add_argument(
        "--progress", action="store_true", help="report to the dashboard and stderr"
    )
    options = p.add_mutually_exclusive_group()
    options.add_argument(
        "--settings",
        dest="mode",
        action="store_const",
        const="settings",
        help="read PHY masks and regulatory settings after the version check",
    )
    options.add_argument(
        "--calibrate",
        dest="mode",
        action="store_const",
        const="calibrate",
        help="also configure antennas and collect INIT calibration results",
    )
    options.add_argument(
        "--transfer-window",
        dest="mode",
        action="store_const",
        const="transfer-window",
        help="request 24 Mbps and submit up to three return blocks per batch",
    )
    options.add_argument(
        "--transfer-24",
        dest="mode",
        action="store_const",
        const="transfer-24",
        help="request 24 Mbps for the return blocks of the same transfer",
    )
    options.add_argument(
        "--transfer",
        dest="mode",
        action="store_const",
        const="transfer",
        help="verify a generated 16 KiB object both ways with wifi_pair --echo",
    )
    options.add_argument(
        "--message",
        dest="mode",
        action="store_const",
        const="message",
        help="check one authenticated Wi-Fi reply from wifi_pair --echo",
    )
    options.add_argument(
        "--authorize",
        dest="mode",
        action="store_const",
        const="authorize",
        help="test WPA2 with the enrolled ThinkPad group on channel 1",
    )
    options.add_argument(
        "--associate",
        dest="mode",
        action="store_const",
        const="associate",
        help="associate with the private ThinkPad group on channel 1",
    )
    options.add_argument(
        "--associate-control",
        dest="mode",
        action="store_const",
        const="associate-control",
        help="confirm the local group without sending a connection request",
    )
    options.add_argument(
        "--aux",
        dest="mode",
        action="store_const",
        const="aux",
        help="test the lifetime of an empty auxiliary transmit queue",
    )
    options.add_argument(
        "--station",
        dest="mode",
        action="store_const",
        const="station",
        help="add, bind and remove an unassociated managed station on channel 1",
    )
    options.add_argument(
        "--direct",
        dest="mode",
        action="store_const",
        const="direct",
        help="listen for the ThinkPad's POSITRON group on channel 1",
    )
    options.add_argument(
        "--direct-control",
        dest="mode",
        action="store_const",
        const="direct-control",
        help="same passive channel 1 request with an impossible match",
    )
    options.add_argument(
        "--beacon",
        dest="mode",
        action="store_const",
        const="beacon",
        help="listen for the connected lab router on channel 36, once",
    )
    options.add_argument(
        "--beacon-control",
        dest="mode",
        action="store_const",
        const="beacon-control",
        help="same passive listen with an impossible address",
    )
    options.add_argument(
        "--profile",
        dest="mode",
        action="store_const",
        const="profile",
        help="after PHY setup, configure coexistence and query the current profile",
    )
    options.add_argument(
        "--phy",
        dest="mode",
        action="store_const",
        const="phy",
        help="apply the complete calibration to the runtime after paging",
    )
    options.add_argument(
        "--paging",
        dest="mode",
        action="store_const",
        const="paging",
        help="start runtime and send the signed image's paging layout",
    )
    options.add_argument(
        "--runtime",
        dest="mode",
        action="store_const",
        const="runtime",
        help="calibrate, reset, then check for ALIVE from the runtime image",
    )
    options.add_argument(
        "--command",
        dest="mode",
        action="store_const",
        const="command",
        help="read four cached software version bytes",
    )
    options.add_argument(
        "--no-kick",
        dest="mode",
        action="store_const",
        const="no-kick",
        help="prepare the command without advancing its queue",
    )
    options.add_argument(
        "--bare", action="store_true", help="omit the scheduler's mode"
    )
    try:
        print(json.dumps(asyncio.run(run(p.parse_args())), indent=2))
    except Unfinished as error:
        print(json.dumps(error.partial | {"unfinished": str(error)}, indent=2))
        raise
