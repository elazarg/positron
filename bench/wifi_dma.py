"""Use QEMU EDU to confine DMA to one page, then retire and reuse that page."""

import argparse
import asyncio
import json
import struct
from pathlib import Path
from unittest.mock import patch

from bench import wifi_board as board
from bench.x86_ble import check
from harness import x86_boot

HEADER_SHA = "d47a327ad4291324f2f8f92579dd2e2177979d5649d112f8c260501e3752421d"
RETIRE_SHA = "433e7bf310204a03997b833765c5edb7da7c857c1e4f8126d6ddc4f2c6d3e7a7"
FIELDS = [
    "stage",
    "allowed",
    "guard",
    "fault",
    "source",
    "reason",
    "write",
    "page",
    "enabled",
    "far",
]


STEPS = [
    "stage",
    "timeout",
    "busy",
    "refused",
    "landed",
    "drained",
    "stale",
    "revoked",
    "source",
    "reason",
    "claimed",
    "late",
    "kept",
    "enabled",
]
VALUE = 0xA37012345A5A1234
MASK = 0xFFFFFFFFFFFFFFFF
# Each step's complete report. Anything else fails the run.
RESERVED = dict.fromkeys(STEPS, 0) | {
    "stage": 2,
    "timeout": 1,
    "busy": 1,
    "refused": 1,
    "enabled": 1,
}
REUSED = RESERVED | {
    "stage": 3,
    "landed": 1,
    "drained": 1,
    "stale": 1,
    "revoked": 2,
    "source": 0xA3,
    "reason": 5,
    "claimed": 1,
}
KEPT = REUSED | {"stage": 4, "late": 2, "kept": 1}


def owner(i):
    return (VALUE ^ MASK) ^ i


async def until(read, address, expected, message):
    for _ in range(100):
        if read(address) == expected:
            return
        await asyncio.sleep(0.01)
    raise ValueError(message)


async def retire(op, read, page):
    """Drive the replacement and witness each step through QMP."""

    async def step(n, expected):
        raw = (await op.request(offset=n)).data
        seen = dict(zip(STEPS, struct.unpack("<14I", raw), strict=True))
        check(seen == expected, f"Unexpected retirement step {n}: {seen}")

    def words(expected):
        return all(read(page + 8 * i) == v for i, v in expected.items())

    old = {0: VALUE, 1: VALUE, 2: VALUE}
    check(words(old | {3: 0, 5: 0, 6: 0, 7: 0}), "Unexpected page before retirement")
    await step(25, RESERVED)
    await until(read, page + 24, VALUE, "No write into the reserved page")
    check(words(old | {5: 0, 6: 0, 7: 0}), "Reserved page was reused")
    await step(26, REUSED)
    check(
        words({i: owner(i) for i in (0, 3, 5, 6, 7, 511)}), "New owner's data missing"
    )
    await step(27, KEPT)
    check(words({i: owner(i) for i in (0, 1, 511)}), "Late write reached the new owner")
    record = read(0xFED90228)
    check(
        read(0xFED90220) == page and record >> 62 == 2 and record & 0xFFFF == 0xA3,
        "No fault recorded for the late write",
    )
    return KEPT


async def observe(tmp, op, key, platform):
    check(platform in ("kvm", "tcg") and key == tmp / "test.pem", "QEMU only")
    source = Path(__file__)
    shared = (source.with_name("wifi_edu.h"),)
    prior = await board.ready(op)
    raw, meta = board.template(
        tmp, source.with_suffix(".c"), 16, HEADER_SHA, prior=prior, includes=shared
    )
    before = await board.state(op)
    report, times = await board.trial(op, board.signed(key, raw), prior)
    data = dict(zip(FIELDS, struct.unpack("<10I", report), strict=True))
    check(
        list(data.values()) == [7, 1, 1, 2, 0xA3, 5, 1, 1, 1, 1],
        f"Unexpected VT-d result {data}",
    )
    # The dashboard is back. Witness the deferred DMA independently
    # through QMP, using the failed write's address in the VT-d register.
    monitor = op.transport.radio.monitor

    def read(address, unit="g"):
        line = monitor.execute(
            "human-monitor-command", **{"command-line": f"xp /1{unit}x {address:#x}"}
        )
        return int(line.split()[-1], 16)

    guard = read(0xFED90220)
    check(4096 <= guard < 0x10000000 and guard % 4096 == 0, "Unexpected fault page")
    page = guard - 4096
    check(read(page + 16) == 0, "Missed late-write window")
    check(read(guard) == VALUE ^ MASK, "Guard changed")
    check(read(guard + 8) == VALUE, "No write from the device behind the bridge")
    await until(read, page + 16, VALUE, "No late write observed")
    check(read(guard) == VALUE ^ MASK, "Guard changed after rollback")
    await op.transport.reconnect()
    check(await board.ready(op) == prior, "Lost dashboard after reconnect")
    first = board.dashboard_report(before, await board.state(op))
    check(
        first["view_selection_and_mouse_preserved"],
        f"Changed foreground state ({first['dashboard_changes']})",
    )

    # A second bank now takes over the page the first one left mapped.
    raw, successor = board.template(
        tmp,
        source.with_name("wifi_retire.c"),
        18,
        RETIRE_SHA,
        prior=prior,
        includes=shared,
    )
    steps, retire_times = await board.trial(
        op, board.signed(key, raw), prior, collect=lambda op: retire(op, read, page)
    )
    check(
        read(page) == owner(0) and read(guard) == VALUE ^ MASK,
        "Page changed after rollback",
    )
    await op.transport.reconnect()
    check(await board.ready(op) == prior, "Lost dashboard after retirement")
    final = board.dashboard_report(before, await board.state(op))
    check(
        final["view_selection_and_mouse_preserved"],
        f"Changed foreground state ({final['dashboard_changes']})",
    )
    check(read(0xFED9001C, "w") >> 31 == 1, "Translation off after reconnect")
    return {
        "platform": platform,
        "build": meta,
        "edu": data,
        **times,
        **first,
        "restored": True,
        "usb_reconnected": True,
        "write_after_rollback": True,
        "retire": {
            "build": successor,
            "steps": steps,
            **retire_times,
            **final,
            "write_into_reserved_page": True,
            "new_owner_data_kept": True,
            "usb_reconnected": True,
            "translation_after_reconnect": True,
        },
        "retries": op.retries,
    }


async def run(accel):
    base = x86_boot._argv

    def devices(*a, **kw):
        args = base(*a, **kw)
        # ble_usb appends the slot and port counts after constructing this list.
        return args + [
            "-global",
            "qemu-xhci.multifunction=on",
            "-device",
            "intel-iommu,aw-bits=48,pt=on",
            "-device",
            "edu,addr=14.3",
            # A second requester on another bus, left in pass-through.
            "-device",
            "pcie-root-port,id=root1,chassis=1,addr=1c.0",
            "-device",
            "edu,bus=root1",
        ]

    with patch.object(x86_boot, "_argv", devices):
        return await board.run(argparse.Namespace(accel=accel, session=None), observe)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    print(json.dumps(asyncio.run(run(p.parse_args().accel)), indent=2))
