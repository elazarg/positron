"""Load the INIT firmware into the Predator's radio and collect its ALIVE message.

One command turns translation on, prepares a receive ring, loads the
firmware cached in RAM, polls for the message, resets the radio and
turns translation off again. With --bare it leaves out the scheduler's
mode and collects the radio's error tables instead.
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

RING_SHA = "e3deeef4cb64010f8eaf58b5444a3dc9ead14370bb16a28a7bdbe3e7c49b9ff1"
LOAD_SHA = "e6a62ef6702ca26850b9cbd8c781f32e0a695bf7cc6d25a48cbe4029982e3ccf"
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


async def feed(op, physical):
    idle = load((await op.request(offset=24)).data)
    if not physical:
        check(idle["stage"] == 0, f"Acted without a radio {idle}")
        return {"loaded": idle}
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
        result = {"loaded": loaded, "polls": polls, "trail": trail, "seen": seen}
        if loaded["stage"] == 4 and not seen["closed"]:
            result["error"] = why((await op.request(offset=28)).data)
        if seen["closed"] > 1:
            result["second"] = header((await op.request(offset=29)).data)
        return result
    finally:
        # Whatever happened, stop the radio and reset it.
        last = load((await op.request(offset=27)).data)
        check(last["stage"] != 6, "DMA stop timed out, pages quarantined")
        check(
            last["stage"] == 5 or not (last["stage"] or idle["stage"]),
            f"Radio not reset {last}",
        )


async def observe(tmp, op, key, platform, bare=False):
    source = Path(__file__)
    physical = platform == "physical"
    live = source.with_name("wifi_live.h")
    prior = await board.ready(op)
    before = await board.state(op)
    await wake.prepare(tmp, op, key, prior)
    result = {"platform": platform}
    try:
        raw, meta = board.template(
            tmp,
            source.with_name("wifi_ring.c"),
            23,
            RING_SHA,
            prior=prior,
            includes=(live, source.with_name("wifi_radio.h")),
        )
        seen, times = await board.trial(
            op,
            board.signed(key, raw),
            prior,
            collect=lambda op: prepare(op, physical, bare),
        )
        result["ring"] = {"build": meta, "radio": seen, **times}
        raw, meta = board.template(
            tmp, source.with_suffix(".c"), 27, LOAD_SHA, prior=prior, includes=(live,)
        )
        seen, times = await board.trial(
            op, board.signed(key, raw), prior, collect=lambda op: feed(op, physical)
        )
        result["load"] = {"build": meta, **seen, **times}
        if physical:
            result["stop_confirmed"] = True
    finally:
        # The switch itself refuses an unconfirmed or interrupted shutdown.
        raw, _ = wake.program(tmp, off=True, prior=prior)
        await board.trial(
            op,
            board.signed(key, raw),
            prior,
            collect=lambda op: wake.probe(op, physical, True),
        )
    check(await board.touch.revision(op) == prior, "Unexpected live state")
    if not physical:
        check(wake.status(op) >> 31 == 0, "Unit still translating")
    seen = result["load"].get("seen", {})
    said = seen.get("message", {})
    error = result["load"].get("error", {})
    if bare:
        # The same chain without the scheduler's mode must stop the same way.
        result["stopped"] = not seen.get("closed", 1) and STOPPED == {
            name: error.get(name, {}).get("error_id") for name in STOPPED
        }
    return result | {
        # ALIVE with no refused access, naming the tables the file names.
        "alive": said.get("kind") == "alive"
        and not seen["fault_status"]
        and all(said[name] == at for name, at in TABLES.items()),
        "translation_off": True,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await board.state(op),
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

    async def experiment(tmp, op, key, platform):
        if not args.progress:
            return await observe(tmp, op, key, platform, args.bare)
        progress = Progress(op)

        async def publish(*fields):
            record = await progress.report("Wi-Fi", *fields)
            print(json.dumps(record), file=sys.stderr, flush=True)

        # Never delay a live trial, a radio reset or the off switch to paint.
        await publish(
            "running",
            "Bare control" if args.bare else "INIT trial",
            "Predator" if platform == "physical" else "Guest without radio",
            "Check DMA stop",
        )
        try:
            result = await observe(tmp, op, key, platform, args.bare)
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
    p.add_argument("--bare", action="store_true", help="omit the scheduler's mode")
    print(json.dumps(asyncio.run(run(p.parse_args())), indent=2))
