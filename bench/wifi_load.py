"""Load the INIT firmware into the Predator's radio and collect its ALIVE message.

One command turns translation on, prepares a receive ring, loads the
firmware cached in RAM, polls for the message, resets the radio and
turns translation off again. With --bare it leaves out the scheduler's
mode and collects the radio's error tables instead. --command requests
the cached NVM version. --no-kick configures the same queue but leaves
the write pointer at zero. --settings continues through the PHY and
regulatory cache reads. --calibrate also requests INIT calibration.
"""

import asyncio
import json
import struct
import sys
from pathlib import Path

from bench import wifi_board as board
from bench import wifi_wake as wake
from bench.operator.progress import Progress
from bench.x86_ble import check

INIT_SHA = "59753bddf259d806ef3fd44f9fd5370a88cd82891a09c8abf5482c734c1a0fb2"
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


def alive(seen):
    said = seen.get("message", {})
    return (
        said.get("kind") == "alive"
        and not seen["fault_status"]
        and all(said[name] == at for name, at in TABLES.items())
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
]


async def init_report(op, page):
    data = (await op.request(offset=page)).data
    return dict(zip(INIT_FIELDS, struct.unpack("<18I", data), strict=True))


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
            if (
                row["stage"] != page - 22
                or row["error"]
                or row["faults"]
                or row["stopped"]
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
                    and 0 < row["stored"] <= 16384
                )
            )
        )
    finally:
        trial["stop"] = await init_report(op, 29)
        check(
            trial["stop"]["stopped"] == 1, "INIT stop unconfirmed, keep pages reserved"
        )
    trial["passed"] = passed and not trial["stop"]["faults"]


async def feed(op, physical, mode=None, partial=None):
    # A caller's dictionary keeps what was collected if the cycle stops.
    result = {} if partial is None else partial
    handoff = False
    continuing = mode in CONTINUE
    if continuing:
        mode = "command"
    idle = load((await op.request(offset=24)).data)
    if not physical:
        check(idle["stage"] == 0, f"Acted without a radio {idle}")
        if mode:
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
        if not mode and loaded["stage"] == 4 and not seen["closed"]:
            result["error"] = why((await op.request(offset=28)).data)
        if seen["closed"] > 1:
            result["second"] = header((await op.request(offset=29)).data)
        if mode and alive(seen) and seen["closed"] == 2:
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


async def stop_loader(op, idle):
    last = load((await op.request(offset=27)).data)
    check(last["stage"] != 6, "DMA stop timed out, pages quarantined")
    check(
        last["stage"] == 5 or not (last["stage"] or idle["stage"]),
        f"Radio not reset {last}",
    )


async def observe(tmp, op, key, platform, bare=False, mode=None):
    source = Path(__file__)
    physical = platform == "physical"
    live = source.with_name("wifi_live.h")
    prior = await board.ready(op)
    if mode:
        check(
            prior["generation"] == 13
            and not bare
            and mode in ("command", "no-kick", *CONTINUE),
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
    firmware, meta = board.template(
        tmp,
        source.with_suffix(".c"),
        31 if mode else 27,
        COMMAND_SHA if mode else LOAD_SHA,
        prior=prior,
        includes=(
            live,
            *queues,
            source.with_name("wifi_send.h" if mode else "wifi_error.h"),
        ),
    )
    if mode in CONTINUE:
        raw, init_meta = board.template(
            tmp,
            source.with_name("wifi_init.c"),
            34,
            INIT_SHA,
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
        check(await board.touch.revision(op) == prior, "Unexpected live state")
        result["restored"] = True
        result["view_selection_and_mouse_preserved"] = before == await board.state(op)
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
        "alive": alive(seen),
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
