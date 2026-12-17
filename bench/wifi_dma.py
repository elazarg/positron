"""Use QEMU EDU to test one-page DMA and a protected neighbour with live xHCI."""

import argparse
import asyncio
import json
import struct
from pathlib import Path
from unittest.mock import patch

from bench import wifi_board as board
from bench.x86_ble import check
from harness import x86_boot

HEADER_SHA = "92bbc2b13d1ef7c59b44bf61ba51fe00ec531b3eb41cca924278d814a9590c2a"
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
]


async def observe(tmp, op, key, platform):
    check(platform in ("kvm", "tcg") and key == tmp / "test.pem", "QEMU only")
    raw, meta = board.template(tmp, Path(__file__).with_suffix(".c"), 16, HEADER_SHA)
    prior = await board.ready(op)
    before = await board.state(op)
    report, times = await board.trial(op, board.signed(key, raw), prior)
    data = dict(zip(FIELDS, struct.unpack("<9I", report), strict=True))
    check(
        list(data.values()) == [7, 1, 1, 2, 0xA3, 5, 1, 1, 1],
        f"Unexpected VT-d result {data}",
    )
    # The dashboard is back. Witness the deferred DMA independently
    # through QMP, using the failed write's address in the VT-d register.
    monitor = op.transport.radio.monitor

    def read(address):
        line = monitor.execute(
            "human-monitor-command", **{"command-line": f"xp /1gx {address:#x}"}
        )
        return int(line.split()[-1], 16)

    guard = read(0xFED90220)
    check(4096 <= guard < 0x10000000 and guard % 4096 == 0, "Unexpected fault page")
    value = 0xA37012345A5A1234
    late = guard - 4096 + 16
    check(read(late) == 0, "Missed late-write window")
    check(read(guard) == value ^ 0xFFFFFFFFFFFFFFFF, "Guard changed")
    for _ in range(100):
        await asyncio.sleep(0.01)
        if read(late) == value:
            break
    else:
        raise ValueError("No late write observed")
    check(read(guard) == value ^ 0xFFFFFFFFFFFFFFFF, "Guard changed after rollback")
    await op.transport.reconnect()
    check(await board.ready(op) == prior, "Lost dashboard after reconnect")
    check(await board.state(op) == before, "Changed foreground state")
    return {
        "platform": platform,
        "build": meta,
        "edu": data,
        **times,
        "restored": True,
        "usb_reconnected": True,
        "write_after_rollback": True,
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
        ]

    with patch.object(x86_boot, "_argv", devices):
        return await board.run(argparse.Namespace(accel=accel, session=None), observe)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    print(json.dumps(asyncio.run(run(p.parse_args().accel)), indent=2))
