"""Read fixed PCI identities and ACPI hints in a temporary signed dashboard trial."""

import argparse
import asyncio
import json
import struct
import subprocess
import tempfile
import time
from functools import cache
from hashlib import sha256
from pathlib import Path

from bench.cockpit_focus import inspect
from bench.touch_observer import dashboard
from bench.x86_ble import check
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render
from harness.cockpit.mouse import inspect as mouse
from tools import build_x86 as build
from tools import kloc, live_x86, touch_observer

TABLES = [
    "DSDT",
    "SSDT",
    "FACP",
    "MCFG",
    "DMAR",
    "APIC",
    "HPET",
    "LPIT",
    "NHLT",
    "TPM2",
    "BGRT",
]
HINTS = [
    "_BIF",
    "_BIX",
    "_BST",
    "_PSR",
    "_BTP",
    "_BCT",
    "_BMC",
    "_BCL",
    "_BCM",
    "_BQC",
    "_DOD",
    "_DDC",
    "_LID",
    "_TMP",
    "_CRT",
    "_PSV",
    "_AC0",
    "_FST",
    "_FSL",
    "_PTS",
    "_WAK",
    "_S3_",
]
FUNCTION = struct.Struct("<HBBIII")
HEADER_SHA = "bc76e4791a8e3a7596f87ee38cb179b06a1d74590053b9a0788ebd838c82b00d"


# Generation 13 now also identifies the confirmed Wi-Fi dashboard. A
# temporary release must have a higher version than its predecessor.
INVENTORY = {
    12: (13, HEADER_SHA),
    13: (29, "c1b467f45aefd261facc6c63541c009d288c000901c79c667976009aa1d91207"),
}


@cache
def boot_lines(receiver):
    """All programs in a build hand off from the same pinned dashboard."""
    from tools import touch_startup, usb_programs

    if receiver in usb_programs.CATALOGS and receiver != touch_observer.PRELOAD_SOURCE:
        release = json.loads(usb_programs.CATALOGS[receiver].read_text())
        check(release["receiver"] == receiver, "Wrong USB release")
        return release["lines"]
    if receiver == touch_observer.BOOT_SOURCE:
        release = json.loads(
            (touch_observer.MANIFEST.parent / "dashboard-boot.json").read_text()
        )["build"]
        check(release["receiver"] == receiver, "Wrong boot release")
        return release["lines"]
    inventory = touch_startup.line_inventory(
        preload=receiver == touch_observer.PRELOAD_SOURCE
    )
    return inventory["total"]


def compile_trial(
    tmp, code, generation, *, includes=(), dashboard_generation=12, wifi_receiver=None
):
    manifest = touch_observer.MANIFEST
    receiver = json.loads(manifest.read_bytes())
    if dashboard_generation == 12:
        previous = json.loads((manifest.parent / "physical12.json").read_bytes())[
            "build"
        ]
        # Use the same distinct-source accounting as the 12-to-13 handoff.
        shared = {
            name
            for name, digest in previous["sources"].items()
            if receiver["sources"].get(name) == digest
        }
        check(
            shared == {"touch/ports.S", "touch/pad.h", "boot.h", "ble/seed.h"},
            "Unexpected overlap",
        )
        counts = kloc.count_tree(str(build.SOURCE))
        for name in shared:
            check(
                sha256((build.SOURCE / name).read_bytes()).hexdigest()
                == receiver["sources"][name],
                "Unexpected shared source",
            )
        base = (
            receiver["lines"]
            + previous["lines_with_headers"]
            - sum(counts["gate/x86/" + name] for name in shared)
        )
    elif dashboard_generation == 13:
        previous = json.loads((manifest.parent / "physical13.json").read_bytes())[
            "build"
        ]
        base = previous["resident_lines"]
    else:
        raise ValueError("Unknown dashboard")
    check(
        previous["sha256"] == touch_observer.BACKLIGHT_BUILDS[dashboard_generation],
        "Unknown dashboard digest",
    )
    for name in ("touch/pad.h", "ble/seed.h", "boot.h"):
        check(
            sha256((build.SOURCE / name).read_bytes()).hexdigest()
            == receiver["sources"][name],
            "ABI mismatch",
        )
    lines = base + sum(
        len(kloc.strip_c(unit.read_text())) for unit in (code, *includes)
    )
    if wifi_receiver is None:
        check(lines <= kloc.BUDGETS["stage2"], "Oversize dashboard trial")
    else:
        # Wi-Fi bring-up measures the whole handoff while work on size is deferred.
        check(wifi_receiver in touch_observer.DASHBOARD_RECEIVERS, "Wrong receiver")
        if wifi_receiver in touch_observer.BOOT_RECEIVERS:
            check(dashboard_generation == 13, "Wrong boot dashboard")
            lines += boot_lines(wifi_receiver) - base
    compiler = build.compiler()
    subprocess.run(
        [
            compiler,
            *build.FLAGS,
            "-Oz",
            "-DBLE_BOOT",
            "-DTOUCH_BOOT",
            f"-DPOS_VERSION={generation}",
            "-I",
            str(build.SOURCE),
            "-c",
            str(code.resolve()),
            "-o",
            "control.c.obj",
        ],
        cwd=tmp,
        check=True,
    )
    (tmp / "empty.S").write_text(".text\n")
    subprocess.run(
        [compiler, build.FLAGS[0], "-c", "empty.S", "-o", "ports.S.obj"],
        cwd=tmp,
        check=True,
    )
    raw = live_x86.runtime([*build.linker(), "/merge:.rdata=.text"], tmp, generation)
    return raw, lines


def package(tmp, key, generation=12):
    trial, expected = INVENTORY[generation]
    raw, lines = compile_trial(
        tmp, Path(__file__).with_suffix(".c"), trial, dashboard_generation=generation
    )
    h = raw[: live_x86.HEADER.size]
    check(
        sha256(h).hexdigest() == expected,
        "Unexpected inventory build " + sha256(h).hexdigest(),
    )
    return h + live_x86.sign(key, h) + raw[len(h) :], {
        "receiver": touch_observer.SOURCE,
        "dashboard_sha256": touch_observer.BACKLIGHT_BUILDS[generation],
        "trial": trial,
        "header_sha256": expected,
        "body_sha256": h[-32:].hex(),
        "signed_bytes": len(raw) + live_x86.SIGNATURE,
        "handoff_lines": lines,
    }


def identity(v):
    return f"{v & 65535:04X}:{v >> 16:04X}"


def decode(summary, records):
    check(len(summary) == 32, "Short inventory")
    count, buses, clipped, size, tables, markers, dsdt, ssdt = struct.unpack(
        "<8I", summary
    )
    check(
        0 < count <= 96 and len(records) == count * FUNCTION.size and 1 <= buses <= 32,
        "Invalid snapshot size",
    )
    check(
        clipped < 8
        and size <= 8 << 20
        and not tables >> len(TABLES)
        and not markers >> len(HINTS),
        "Unknown flags",
    )
    devices = {}
    for bdf, cmd, child, dev, cls, sub in FUNCTION.iter_unpack(records):
        key = f"{bdf >> 8:02x}:{(bdf >> 3) & 31:02x}.{bdf & 7}"
        check(
            key not in devices and cmd < 8 and dev & 65535 not in (0, 65535),
            "Invalid PCI record",
        )
        devices[key] = {
            "id": identity(dev),
            "class": f"{cls >> 8:06X}",
            "revision": f"{cls & 255:02X}",
            "command_low3": cmd,
        }
        if sub and sub != 0xFFFFFFFF:
            devices[key]["subsystem"] = identity(sub)
        if child:
            devices[key]["secondary"] = f"{child:02x}"
    return {
        "buses": buses,
        "clipped": clipped,
        "functions": devices,
        "acpi": {
            "reclaim_bytes": size,
            "dsdt": dsdt,
            "ssdt": ssdt,
            "tables": [x for i, x in enumerate(TABLES) if tables >> i & 1],
            "literal_hints": [x for i, x in enumerate(HINTS) if markers >> i & 1],
        },
    }


COUNTERS = ("frames", "edits")
FOREGROUND = ("performance", "pin", "held", "mouse_phase")


def dashboard_report(before, after, *, applied_edits=0):
    """Compare two public samples. Frames and edits are separate from focus."""
    names = COUNTERS + FOREGROUND
    first = dict(zip(names, before, strict=True))
    last = dict(zip(names, after, strict=True))
    expected = first | {"edits": first["edits"] + applied_edits}
    changes = [name for name in names if last[name] != expected[name]]
    return {
        "dashboard_samples": {
            "before": first,
            "after": last,
            "applied_edits": applied_edits,
        },
        "dashboard_changes": changes,
        "dashboard_counters_match": not any(k in changes for k in COUNTERS),
        "view_selection_and_mouse_preserved": not any(k in changes for k in FOREGROUND),
    }


async def state(op):
    metrics = await render.status(op)
    focus = await render.focus(op)
    return (
        metrics["frames"],
        metrics["edits"],
        metrics["performance"],
        focus["pin"],
        focus["held"],
        (await mouse(op))["phase"],
    )


async def observe(op, release):
    check(await touch.identify(op) == touch_observer.SOURCE, "Wrong receiver")
    prior = await touch.revision(op)
    check(
        prior["generation"] in INVENTORY
        and prior["digest"] == touch_observer.BACKLIGHT_BUILDS[prior["generation"]]
        and prior["enabled"]
        and not (prior["trial"] or prior["staged"]),
        "Need confirmed generation 12 or 13",
    )
    before = await state(op)
    check(
        before[0] and await render.keyboard(op) == "dashboard", "Dashboard not in focus"
    )
    check(before[-1] in (0, 1, 2), "Unexpected mouse state")
    try:
        await touch.stage(op, release)
        check(await render.keyboard(op) == "dashboard", "Local typing in progress")
        start = time.monotonic()
        await op.request(13, 65535)
        candidate = await touch.revision(op)
        check(
            candidate["generation"] == INVENTORY[prior["generation"]][0]
            and candidate["trial"]
            and candidate["digest"] == release[24:56].hex(),
            "Unexpected trial",
        )
        summary = (await op.request(offset=24)).data
        count = int.from_bytes(summary[:4], "little")
        check(0 < count <= 96, "Invalid function count")
        data = bytearray()
        for i in range(0, count, 8):
            data.extend((await op.request(offset=25 + i // 8)).data)
        inventory = decode(summary, data)
    finally:
        # No confirm operation. Always cancel this staged upload or trial.
        if op.state is None:
            await op.request()
        await op.request(13, 65533)
    elapsed = round(time.monotonic() - start, 3)
    check(await touch.revision(op) == prior, "Unexpected receiver after rollback")
    return {
        "inventory": inventory,
        "trial_s": elapsed,
        "restored": True,
        **dashboard_report(before, await state(op)),
        "retries": op.retries,
    }


async def guest(tmp, accel, generation=12):
    async with dashboard(tmp, accel, generation) as (_, op, capture, press, _, _, _):
        press("2")
        press("tab")
        release, meta = package(tmp, tmp / "test.pem", generation)
        result = await observe(op, release)
        view = inspect(capture())
        check(
            view["view"] == "performance" and view["pin"] == "2",
            "Lost foreground state",
        )
        press("tab")
        check(inspect(capture())["outlines"] == [2], "Lost map")
        check(
            result["inventory"]["functions"]["00:14.0"]["id"] == "1B36:000D",
            "Expected QEMU USB controller",
        )
        return {"platform": accel, "build": meta, **result, "screen_checked": True}


async def physical(tmp, session):
    with ble.key_session(session) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            op = ble.Operator(link, key)
            generation = (await touch.revision(op))["generation"]
            check(generation in INVENTORY, "Unknown dashboard generation")
            release, meta = package(tmp, touch.key_path(), generation)
            result = await observe(op, release)
            return {
                "platform": "physical",
                "build": meta,
                **result,
                "screen_checked": False,
            }
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    group.add_argument("--session", type=Path)
    parser.add_argument(
        "--dashboard",
        type=int,
        choices=(12, 13),
        default=13,
        help="guest dashboard generation",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        print(
            json.dumps(
                asyncio.run(
                    physical(work, args.session)
                    if args.session
                    else guest(work, args.accel, args.dashboard)
                ),
                indent=2,
            )
        )
