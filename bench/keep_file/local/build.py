"""Build a separate boot entry with an embedded editor and ordinary startup."""

from hashlib import sha256
from struct import unpack_from

from bench.input_lab.build import embedded
from bench.keep_file.power import build as power
from tools import kloc, portable
from tools.boot_cycle import build as slots

PREFIX = "bench/keep_file/local/"
GRAPHICS = "gate/x86/portable/graphics.c"


def bank(arena):
    """Prepare a synthetic kit with no trial pending, without touching either payload."""
    if (
        len(arena) != slots.FILE_SIZE
        or arena[:8] != b"POSBANK1"
        or arena[:512] != arena[-512:]
        or unpack_from("<8sI", arena, 512) != (b"POSBOOT1", 1)
        or unpack_from("<II", arena, 528) != (0, slots.KEEP)
        or unpack_from("<8sI", arena, 1024) != (b"POSBOOT1", 2)
        or unpack_from("<II", arena, 1040) != (1, slots.KEEP)
    ):
        raise ValueError("Expected the synthetic two-slot guest")
    return arena[:512] + bytes(512) + arena[1024:]


def editor(identity):
    sync = power.owner() | power.files((PREFIX + "sync.c",))
    child, owner = power.compile_app(sync, "sync_main", (power.PREFIX + "owner.c",))
    units = power.editor(identity, child) | power.files(
        (PREFIX + "storage.c", PREFIX + "notebook.c")
    )
    image, manifest = power.compile_app(
        units,
        "file_main",
        power.INCLUDED + (power.PREFIX + "bound.c", power.PREFIX + "editor.c"),
    )
    if image.count(child) != 1:
        raise ValueError("Missing local sync helper")
    return image, dict(manifest, owner=owner, volume_id=identity.hex())


def sources(startup, notebook, bank_hash):
    if len(bank_hash) != 32 or not any(bank_hash):
        raise ValueError("Expected an exact update file digest")
    names = tuple(name for name in power.OWNER if name != "bench/boot_cycle/volume.h")
    units = power.files(
        names
        + (
            "gate/x86/draw.h",
            GRAPHICS,
            "worlds/portable/desktop.c",
            "worlds/portable/keep.c",
            PREFIX + "chooser.c",
        )
    )
    units["tools/boot_cycle/ble/seed.h"] = b'#include "../../../gate/x86/ble/seed.h"\n'
    pin = ",".join(str(n) for n in bank_hash)
    units["expected.c"] = (
        f"const unsigned char expected_bank[32] = {{{pin}}};\n".encode()
    )
    return (
        units
        | embedded("startup_image", startup)
        | embedded("notebook_image", notebook)
    )


def bundle(identity, startup, bank_hash):
    notebook, meta = editor(identity)
    inputs = sources(startup, notebook, bank_hash)
    return assemble(inputs, startup, notebook, meta, bank_hash)


def assemble(inputs, startup, notebook, meta, bank_hash, *, included=()):
    lines = sum(
        kloc.native_lines(
            (k, v)
            for k, v in inputs.items()
            if k not in ("startup_image", "notebook_image")
        ).values()
    )
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"Chooser exceeds budget at {lines} lines")
    chooser = portable._compile(
        inputs, entry="local_main", included=(GRAPHICS, *included)
    )
    if chooser.count(notebook) != 1 or chooser.count(startup) != 1:
        raise ValueError("Unrecognized boot entry")
    return chooser, {
        "lines": lines,
        "bytes": len(chooser),
        "sha256": sha256(chooser).hexdigest(),
        "sources": {name: sha256(data).hexdigest() for name, data in inputs.items()},
        "bank": bank_hash.hex(),
        "editor": meta,
    }
