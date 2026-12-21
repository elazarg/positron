"""Summarize only BootCurrent and its path on the confirmed dashboard."""

import struct
import tempfile
from pathlib import Path

from bench import wifi_board
from bench.input_lab.wire import check
from harness import x86_touch
from tools.boot_cycle import build, release

HEADER = "52a9cdbf026e9b9995d6585901f2370dc22a563c4e16249c9800991205674388"
FIELDS = (
    "loaded_port",
    "option_port",
    "exact",
    "active",
    "parent_matches",
    "only_port_differs",
    "loaded_bytes",
    "option_bytes",
    "first_node",
    "after_usb",
    "same_partition",
    "default_loader",
    "extra_bytes",
    "short_match",
)


def template(prior):
    check(
        prior["receiver"] == release.TARGET and prior["generation"] == 13,
        "Expected v0.13.4",
    )
    with tempfile.TemporaryDirectory() as tmp:
        return wifi_board.template(
            Path(tmp),
            Path(__file__).with_suffix(".c"),
            88,
            HEADER,
            prior=prior,
            includes=[build.ROOT / f"{name}.h" for name in ("format", "efi", "path")]
            + [Path(__file__).with_name("partition.h")],
        )


async def inspect(op, key=None):
    prior = await wifi_board.ready(op)
    raw, meta = template(prior)
    program = wifi_board.signed(key or x86_touch.key_path(), raw)
    data, stamp = await wifi_board.trial(op, program, prior, companion=True)
    report = dict(zip(FIELDS, struct.unpack("<14I", data), strict=True))
    check(await wifi_board.ready(op) == prior, "Dashboard changed")
    return {"route": report, "service": meta, "elapsed": stamp, "retries": op.retries}
