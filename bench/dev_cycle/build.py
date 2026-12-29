"""Bundle a portable input trial for one signed boot on the paired selector."""

import json
from pathlib import Path

from bench.input_lab import build as lab
from bench.input_lab.wire import check
from bench.input_radio import build as radio
from tools import build_x86, kloc, portable

PARENT = radio.RADIO + ("tools/boot_cycle/format.h", "bench/dev_cycle/receipt.c")


def image(paths, generated, root, entry, version, *, included=()):
    sources = {path: (root / path).read_bytes() for path in lab.SHARED + paths}
    code = {k: v for k, v in (sources | generated).items() if k.endswith((".c", ".h"))}
    count = sum(kloc.native_lines(code.items()).values())
    check(count <= kloc.BUDGETS["stage1"], "Development image over budget")
    data = portable._compile(
        sources | generated, version=version, entry=entry, included=included
    )
    return data, {
        "lines": count,
        "bytes": len(data),
        "sha256": lab.digest(data),
        "inputs": {k: lab.digest(v) for k, v in code.items()},
    }


def wrap(app, root, version, *, sources=PARENT, included=()):
    """Embed one exact child in the radio parent for the one-use slot."""
    embedded = lab.embedded("workspace", app)
    embedded["workspace_data.c"] += f"const unsigned length={len(app)};\n".encode()
    embedded["tools/boot_cycle/ble/seed.h"] = (
        b'#include "../../../gate/x86/ble/seed.h"\n'
    )
    payload, parent = image(
        sources, embedded, root, "efi_main", version, included=included
    )
    check(payload.count(app) == 1, "Embedded workspace differs")
    check(len(payload) % 512 == 0, "Update alignment")
    return payload, parent


def bundle(root=build_x86.ROOT, *, version=lab.VERSION):
    files, manifest = lab.assemble(lab.snapshot(root), version=version)
    module = files[portable.MOUSE]
    workspace, _ = lab.image_sources(version)
    host_sources = tuple(
        path
        for path in workspace
        if Path(path).name not in {"media.c", "checksum.c", "main.c", "text.c"}
    ) + ("bench/dev_cycle/host.c",)
    app, host = image(
        host_sources, lab.embedded("module", module), root, "lab_main", version
    )
    payload, parent = wrap(app, root, version)
    check(app.count(module) == 1, "Embedded trial differs")
    return payload, {
        "version": version,
        "control": manifest,
        "host": host,
        "trial": parent,
    }


if __name__ == "__main__":
    print(json.dumps(bundle()[1], indent=2))
