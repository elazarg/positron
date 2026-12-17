"""Place every PCI function under its DMA remapping unit. Read-only."""

import asyncio
import json
import struct
from pathlib import Path
from unittest.mock import patch

from bench import wifi_board as board
from bench.x86_ble import check
from harness import x86_boot
from tools import touch_observer

HEADER_SHA = "ce3ecb5b653faa620d6088e699a4d1bacd1de6de0f8fd87137540edef9c7d1f1"
SUMMARY = [
    "board",
    "count",
    "buses",
    "clipped",
    "tables",
    "malformed",
    "units",
    "regions",
    "unplaced",
    "conflicts",
    "other_scopes",
    "unknown_scopes",
    "unresolved_scopes",
]
FUNCTION = struct.Struct("<HBBIIBB2x")
UNIT = struct.Struct("<QQII4B4x")
REGION = struct.Struct("<I2B2x")
NONE, MANY = 255, 254


def name(bdf):
    return f"{bdf >> 8:02x}:{(bdf >> 3) & 31:02x}.{bdf & 7}"


def identity(v):
    return f"{v & 65535:04X}:{v >> 16:04X}"


def capabilities(cap, ecap, status):
    """The fields a driver needs to choose how to flush and drain."""
    return {
        "cap": f"{cap:016x}",
        "ecap": f"{ecap:016x}",
        "translation": bool(status >> 31),
        "queued_invalidation": bool(ecap >> 1 & 1),
        "queued_invalidation_enabled": bool(status >> 26 & 1),
        "interrupt_remapping_enabled": bool(status >> 25 & 1),
        "register_invalidation_offset": (ecap >> 8 & 0x3FF) * 16,
        "page_selective": bool(cap >> 39 & 1),
        "drain_writes": bool(cap >> 54 & 1),
        "drain_reads": bool(cap >> 55 & 1),
        "caching_mode": bool(cap >> 7 & 1),
        "write_buffer_flush": bool(cap >> 4 & 1),
        "pass_through": bool(ecap >> 6 & 1),
        "domains": 1 << (4 + 2 * (cap & 7)),
        "fault_records": (cap >> 40 & 255) + 1,
        "address_widths": cap >> 8 & 31,
    }


def decode(summary, functions, units, regions):
    s = dict(zip(SUMMARY, struct.unpack("<13I", summary), strict=True))
    check(
        s["board"] in (1, 2)
        and 0 < s["count"] <= 96
        and len(functions) == s["count"] * FUNCTION.size
        and s["units"] <= 4
        and s["regions"] <= 8
        and len(units) == 4 * UNIT.size
        and len(regions) == 8 * REGION.size,
        "Invalid survey size",
    )
    check(
        s["tables"] == 1 and not s["malformed"] and not s["clipped"],
        f"Incomplete survey {s}",
    )
    rows = []
    for i, row in enumerate(UNIT.iter_unpack(units)):
        cap, ecap, version, status, every, scopes, other, sampled = row
        if i >= s["units"]:
            check(not any(row), "Data beyond the last unit")
            continue
        unit = {
            "include_all": bool(every),
            "pci_scopes": scopes,
            "other_scopes": other,
            "registers_read": bool(sampled),
            "functions": [],
        }
        if sampled:
            unit |= {"version": version, **capabilities(cap, ecap, status)}
        rows.append(unit)
    check(sum(u["include_all"] for u in rows) <= 1, "Several fallback units")
    reserved = []
    for i, row in enumerate(REGION.iter_unpack(regions)):
        pages, scopes, unresolved = row
        if i >= s["regions"]:
            check(not any(row), "Data beyond the last region")
            continue
        check(pages > 0, "Empty reserved region")
        reserved.append(
            {
                "pages": pages,
                "scopes": scopes,
                "unresolved": unresolved,
                "functions": [],
            }
        )
    placed, unplaced, conflicting = {}, [], []
    for bdf, unit, mask, device, cls, low, high in FUNCTION.iter_unpack(functions):
        key = name(bdf)
        check(
            key not in placed
            and device & 65535 not in (0, 65535)
            and not mask >> s["regions"]
            and (1 <= unit <= s["units"] or unit in (NONE, MANY)),
            "Invalid function record",
        )
        placed[key] = {"id": identity(device), "class": f"{cls >> 8:06X}"}
        if low:
            placed[key]["buses"] = f"{low:02x}-{high:02x}"
        if unit == NONE:
            unplaced.append(key)
        elif unit == MANY:
            conflicting.append(key)
        else:
            placed[key]["unit"] = unit
            rows[unit - 1]["functions"].append(key)
        for i, region in enumerate(reserved):
            if mask >> i & 1:
                region["functions"].append(key)
    # The counts come from the same pass on the machine. Recount here.
    check(
        len(unplaced) == s["unplaced"] and len(conflicting) == s["conflicts"],
        "Placement counts disagree",
    )
    for region in reserved:
        check(
            bool(region["functions"]) == (region["scopes"] > region["unresolved"]),
            "Reserved region scopes disagree",
        )
    return {
        "buses": s["buses"],
        "functions": placed,
        "units": rows,
        "reserved_regions": reserved,
        "unplaced": unplaced,
        "conflicting": conflicting,
        "other_scopes": s["other_scopes"],
        "unknown_scopes": s["unknown_scopes"],
        "unresolved_unit_scopes": s["unresolved_scopes"],
    }


def emulated(listing):
    """Every function in QEMU's own PCI listing."""
    found = {}

    def walk(buses):
        for bus in buses:
            for d in bus["devices"]:
                key = f"{d['bus']:02x}:{d['slot']:02x}.{d['function']}"
                found[key] = f"{d['id']['vendor']:04X}:{d['id']['device']:04X}"
                child = d.get("pci_bridge", {}).get("devices")
                if child:
                    walk([{"devices": child}])

    walk(listing)
    return found


async def observe(tmp, op, key, platform):
    prior = await board.ready(op)
    raw, meta = board.template(
        tmp, Path(__file__).with_suffix(".c"), 19, HEADER_SHA, prior=prior
    )
    before = await board.state(op)

    async def collect(op):
        summary = (await op.request(offset=24)).data
        count = int.from_bytes(summary[4:8], "little")
        check(0 < count <= 96, "Invalid function count")
        functions = bytearray()
        for i in range(0, count, 8):
            functions.extend((await op.request(offset=25 + i // 8)).data)
        units = (await op.request(offset=40)).data
        regions = (await op.request(offset=41)).data
        return decode(summary, bytes(functions), units, regions)

    survey, times = await board.trial(
        op, board.signed(key, raw), prior, collect=collect
    )
    check(await board.touch.revision(op) == prior, "Unexpected live state")
    seen = {k: v["id"] for k, v in survey["functions"].items()}
    if platform == "physical":
        path = touch_observer.MANIFEST.parent / "inventory-physical.json"
        listed = json.loads(path.read_bytes())["inventory"]["functions"]
        expected = {k: v["id"] for k, v in listed.items()}
    else:
        expected = emulated(op.transport.radio.monitor.execute("query-pci"))
        check(seen == expected, f"Enumeration differs from QEMU {seen} {expected}")
        # QEMU 10.2 names each function or its bridge instead of one fallback unit.
        unit = survey["units"][0]
        check(
            len(survey["units"]) == 1
            and unit["registers_read"]
            and not unit["translation"]
            and len(unit["functions"]) == len(seen)
            and not survey["reserved_regions"],
            f"Unexpected guest remapping layout {survey['units']}",
        )
        check(
            any("buses" in f for f in survey["functions"].values()), "No bridge found"
        )
    return {
        "platform": platform,
        "build": meta,
        "survey": survey,
        "matches_inventory": seen == expected,
        "all_placed": not survey["unplaced"] and not survey["conflicting"],
        **times,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await board.state(op),
        "retries": op.retries,
    }


async def run(args):
    if args.session:
        return await board.run(args, observe)
    base = x86_boot._argv

    def devices(*a, **kw):
        # One function behind a bridge, so a secondary bus must be walked.
        return base(*a, **kw) + [
            "-device",
            "intel-iommu,aw-bits=48,pt=on",
            "-device",
            "pcie-root-port,id=root1,chassis=1,addr=1c.0",
            "-device",
            "edu,bus=root1",
        ]

    with patch.object(x86_boot, "_argv", devices):
        return await board.run(args, observe)


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(board.parser(__doc__).parse_args())), indent=2))
