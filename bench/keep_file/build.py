"""Build a one-use keyboard editor for one preallocated notebook."""

from hashlib import sha256

from bench.keep_media import build as media
from tools import build_x86, kloc, portable

SIZE = 128 * 1024
VERSION = "POSNOTE.BIN"


def empty(identity, binding):
    if (
        len(identity) != 16
        or not any(identity)
        or len(binding) != 32
        or not any(binding)
    ):
        raise ValueError("Expected a notebook identity and a selector binding")
    head = (b"POSNOTE1" + identity + binding).ljust(512, b"\0")
    return head.ljust(SIZE - 512, b"\0") + b"POSEND01" + head[8:]


def format_helpers():
    """Share the selector's byte operations without importing its radio and timer ABI."""
    seed = (build_x86.SOURCE / "ble/seed.h").read_bytes()
    start = seed.index(b"static inline u32 word(")
    stop = seed.index(b"static inline u64 ticks(", start)
    return b'#include "../../../gate/x86/boot.h"\n' + seed[start:stop]


def sources(identity):
    units = media.common(
        identity,
        ("bench/keep_file/session.c",),
        transport=(
            "bench/keep_file/file.c",
            "bench/keep_file/source.h",
            "tools/boot_cycle/format.h",
            "tools/boot_cycle/path.h",
        ),
    )
    units["tools/boot_cycle/ble/seed.h"] = format_helpers()
    return units


def bundle(identity):
    units = sources(identity)
    lines = sum(kloc.native_lines(units.items()).values())
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"Notebook trial exceeds budget at {lines} lines")
    app = portable._compile(units, version=VERSION, entry="file_main")
    if len(app) % 512:
        raise ValueError("Misaligned notebook trial")
    return app, {
        "lines": lines,
        "bytes": len(app),
        "sha256": sha256(app).hexdigest(),
        "volume_id": identity.hex(),
        "sources": {name: sha256(data).hexdigest() for name, data in units.items()},
    }
