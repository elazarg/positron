"""Rehearse the existing INIT sequencer in the signed bank using the cached firmware."""

import asyncio
import json
import struct
from hashlib import sha256
from pathlib import Path

from bench import wifi_alive, wifi_probe
from bench import wifi_board as board
from bench import wifi_cache as cache
from bench.x86_ble import check
from tools import x86_radio

HEADER_SHA = "52d4660ef749342deabbdd5422fafeca9b4ab4324e85b24e9ff1444022aea96c"


def expected(image):
    """Independent trace from TLVs. Include the zero-padded tail of every page."""
    trace = sha256()
    for section, (dst, data) in enumerate(wifi_alive.expected(image)):
        for offset in range(0, len(data), 4096):
            payload = data[offset : offset + 4096]
            trace.update(
                struct.pack(
                    "<12I",
                    0x1E20,
                    0,
                    0x19C8,
                    dst + offset,
                    0x1948,
                    0x1000,
                    0x194C,
                    0xA0000000 | len(payload),
                    0x1E28,
                    0x101003,
                    0x1E20,
                    0x80100000,
                )
            )
            trace.update(sha256(payload.ljust(4096, b"\0")).digest())
        trace.update(struct.pack("<II72x", 0x1AF0, (2 << section) - 1))
    for mask in (0xFFFF, 0xFFFFFFFF):
        trace.update(struct.pack("<II72x", 0x1AF0, mask))
    return trace.digest()


async def observe(tmp, op, key, platform, firmware=Path("/lib/firmware")):
    image = x86_radio.checked_input(firmware, *wifi_probe.PREDATOR)
    if platform != "physical":
        fill = await cache.transfer(tmp, op, key, platform, firmware)
        check(fill["whole_verified"], "Guest cache incomplete")
    code = Path(__file__).with_suffix(".c")
    prior = await board.ready(op)
    raw, meta = board.template(
        tmp,
        code,
        17,
        HEADER_SHA,
        prior=prior,
        includes=(code.with_name("wifi_9560.c"),),
    )
    before = await board.state(op)
    report, times = await board.trial(op, board.signed(key, raw), prior)
    fake, pages, size, status, digest = struct.unpack("<4I32s", report)
    check(
        fake == (platform != "physical")
        and (pages, size, status) == (138, 548520, 11)
        and digest == expected(image),
        "Unexpected startup trace",
    )
    check(await board.touch.revision(op) == prior, "Unexpected revision")
    return {
        "platform": platform,
        "build": meta,
        **times,
        "simulated_pci": bool(fake),
        "transfers": pages,
        "payload_bytes": size,
        "status": status,
        "trace_sha256": digest.hex(),
        "synthetic_completions": True,
        "nic_writes": False,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await board.state(op),
        "retries": op.retries,
    }


if __name__ == "__main__":
    p = board.parser(__doc__)
    p.add_argument("--firmware", type=Path, default=Path("/lib/firmware"))
    args = p.parse_args()

    async def exercise(tmp, op, key, platform):
        return await observe(tmp, op, key, platform, args.firmware)

    print(json.dumps(asyncio.run(board.run(args, exercise)), indent=2))
