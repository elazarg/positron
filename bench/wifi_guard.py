"""Turn DMA translation on for the unit the radio shares. Confine only the radio."""

import asyncio
import json
import struct
from pathlib import Path
from unittest.mock import patch

from bench import wifi_board as board
from bench.x86_ble import check
from harness import x86_boot

HEADER_SHA = "c3647c85cf8fd7623131ad2317410c7ccfadcd0201a9df3a40cc28e4160e3c48"
REPORT = struct.Struct("<10I2Q")
FIELDS = [
    "stage",
    "board",
    "version",
    "status",
    "fault",
    "control",
    "protect",
    "enabled",
    "faults",
    "off",
    "cap",
    "ecap",
]
# Reads of the live report while Bluetooth runs through the translating unit.
WATCH, PAUSE = 6, 0.5


def decode(raw):
    seen = dict(zip(FIELDS, REPORT.unpack(raw), strict=True))
    for name in ("status", "control", "protect"):
        seen[name] = f"{seen[name]:08x}"
    for name in ("cap", "ecap"):
        seen[name] = f"{seen[name]:016x}"
    return seen


def on(seen):
    return seen["stage"] == 5 and seen["enabled"] == 1 and not seen["faults"]


async def watch(op, keep):
    """Every read crosses the USB controller that shares the unit."""
    first = decode((await op.request(offset=24)).data)
    check(on(first) and not first["off"], f"Translation did not start {first}")
    for _ in range(WATCH):
        await asyncio.sleep(PAUSE)
        seen = decode((await op.request(offset=24)).data)
        check(seen == first, f"Unit changed while translating {seen}")
    if keep:
        return first
    last = decode((await op.request(offset=25)).data)
    expected = first | {"stage": 6, "enabled": 0, "off": 1}
    check(last == expected, f"Translation did not stop {last}")
    return last


def program(tmp, prior):
    source = Path(__file__)
    return board.template(
        tmp,
        source.with_suffix(".c"),
        20,
        HEADER_SHA,
        prior=prior,
        includes=(source.with_name("wifi_live.h"),),
    )


async def observe(tmp, op, key, platform, keep=False):
    prior = await board.ready(op)
    raw, meta = program(tmp, prior)
    before = await board.state(op)
    seen, times = await board.trial(
        op, board.signed(key, raw), prior, collect=lambda op: watch(op, keep)
    )
    check(seen["board"] == (1 if platform == "physical" else 2), "Unexpected platform")
    check(await board.ready(op) == prior, "Unexpected live state")
    result = {
        "platform": platform,
        "build": meta,
        "unit": seen,
        "reads_while_translating": WATCH + 1,
        "left_enabled": keep,
        **times,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await board.state(op),
        "retries": op.retries,
    }
    if platform != "physical":
        # Witness the unit's own status register through QMP after a
        # fresh USB connection.
        await op.transport.reconnect()
        check(await board.ready(op) == prior, "Lost dashboard after reconnect")
        line = op.transport.radio.monitor.execute(
            "human-monitor-command", **{"command-line": "xp /1wx 0xfed9001c"}
        )
        check(int(line.split()[-1], 16) >> 31 == keep, "Unexpected unit status")
        result["usb_reconnected"] = True
    return result


async def run(args):
    def experiment(*a):
        return observe(*a, keep=args.keep)

    if args.session:
        return await board.run(args, experiment)
    base = x86_boot._argv

    def devices(*a, **kw):
        return base(*a, **kw) + ["-device", "intel-iommu,aw-bits=48,pt=on"]

    with patch.object(x86_boot, "_argv", devices):
        return await board.run(args, experiment)


if __name__ == "__main__":
    p = board.parser(__doc__)
    p.add_argument("--keep", action="store_true", help="leave translation on")
    print(json.dumps(asyncio.run(run(p.parse_args())), indent=2))
