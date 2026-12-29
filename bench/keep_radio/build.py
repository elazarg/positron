"""Build an independent signed-slot candidate. No portable release files."""

from bench.dev_cycle import build as cycle
from tools import build_x86

VERSION = "v0.13.17-link"
CHILD = (
    "gate/x86/draw.h",
    "worlds/portable/desktop.c",
    "worlds/portable/keep.h",
    "worlds/portable/keep.c",
    "gate/x86/portable/graphics.c",
    "bench/keep_radio/mailbox.h",
    "bench/keep_radio/mailbox.c",
    "bench/keep_radio/session.c",
)
PARENT = (*cycle.PARENT, "bench/keep_radio/transport.c")


def bundle(root=build_x86.ROOT):
    app, child = cycle.image(
        CHILD,
        {},
        root,
        "keep_main",
        VERSION,
        included=("gate/x86/portable/graphics.c",),
    )
    payload, parent = cycle.wrap(
        app, root, VERSION, sources=PARENT, included=("bench/input_radio/link.c",)
    )
    return payload, {"version": VERSION, "workspace": child, "trial": parent}
