"""Ask the confirmed dashboard for one bounded cache synchronization."""

import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from bench import wifi_board
from bench.keep_media.witness import check
from tools.boot_cycle import build, release

SOURCE = Path(__file__).with_suffix(".c")
INCLUDES = [
    SOURCE.parents[1] / "boot_cycle" / name for name in ("usb.h", "volume.h")
] + [build.ROOT / name for name in ("format.h", "path.h")]
HEADER = "2e4aea3a2c07db4e2570b5f8a648103eb45720e37351b3e8121251c76f572bee"
VERSION = 90
FIELDS = ("fault", "checked", "synchronized", "rechecked", "released")


def template(prior):
    check(
        prior["receiver"] == release.TARGET and prior["generation"] == 13,
        "Expected v0.13.4",
    )
    with TemporaryDirectory() as tmp:
        return wifi_board.template(
            Path(tmp), SOURCE, VERSION, HEADER, prior=prior, includes=INCLUDES
        )


async def finish(op, key):
    prior = await wifi_board.ready(op)
    raw, meta = template(prior)
    signed = wifi_board.signed(key, raw)
    data, _ = await wifi_board.trial(op, signed, prior, companion=True)
    check(await wifi_board.ready(op) == prior, "Dashboard changed")
    result = dict(zip(FIELDS, struct.unpack("<5I", data), strict=True))
    return result, meta
