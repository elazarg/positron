"""Keep the sync service in the boot image while the editor owns the file."""

from bench.keep_file import build as base
from bench.keep_file.local import build as local
from bench.keep_file.power import build as power

PREFIX = "bench/keep_file/active/"


def editor(identity):
    units = base.sources(identity) | power.files(
        (
            power.PREFIX + "keys.h",
            power.PREFIX + "protocol.h",
            PREFIX + "link.h",
            PREFIX + "editor.c",
            PREFIX + "option.h",
            PREFIX + "storage.c",
        )
    )
    return power.compile_app(units, "file_main", power.INCLUDED)


def bundle(identity, startup, bank_hash, *, large=False):
    notebook, meta = editor(identity)
    meta["volume_id"] = identity.hex()
    inputs = local.sources(startup, notebook, bank_hash)
    inputs.update(
        power.files(
            (
                "bench/boot_cycle/volume.h",
                power.PREFIX + "protocol.h",
                power.PREFIX + "handoff.h",
                power.PREFIX + "usb.h",
                power.PREFIX + "verify.h",
                PREFIX + "chooser.c",
                PREFIX + "route.h",
                PREFIX + "link.h",
                PREFIX + "remount.c",
            )
        )
    )
    included = (local.PREFIX + "chooser.c",)
    if large:
        # Select one fixed QEMU geometry at build time, never from disk input.
        names = ("chooser.c", "remount.c")
        included += tuple(PREFIX + name for name in names)
        inputs.update(power.files("bench/keep_file/geometry/" + name for name in names))
    return local.assemble(
        inputs,
        startup,
        notebook,
        meta,
        bank_hash,
        included=included,
    )
