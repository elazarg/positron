"""Build in memory. The portable ZIP and the lab never enable this adapter."""

from hashlib import sha256

from tools import build_x86, kloc, portable, x86_media

VERSION = "v0.13.16-vm"
EXTRA = (
    "worlds/portable/keep.c",
    "worlds/portable/keep.h",
    "bench/portable_keep/preview.h",
    "bench/portable_keep/peer.c",
    "bench/portable_keep/session.c",
)


def sources():
    files = portable.inputs()
    del files["gate/x86/portable/mouse.c"]
    for name in EXTRA:
        files[name] = (build_x86.ROOT / name).read_bytes()
    files["pins.c"] = portable._pins(b"", b"")
    return files


def build():
    files = sources()
    lines = sum(kloc.native_lines(files.items()).values())
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"VM workspace exceeds budget at {lines} lines")
    app = portable._compile(
        files,
        version=VERSION,
        entry="keep_main",
        included=tuple(
            "gate/x86/portable/" + f for f in ("main.c", "graphics.c", "text.c")
        ),
    )
    return x86_media.build(app), {
        "version": VERSION,
        "inputs": {n: sha256(b).hexdigest() for n, b in files.items()},
        "lines": lines,
        "efi_sha256": sha256(app).hexdigest(),
        "efi_bytes": len(app),
    }
