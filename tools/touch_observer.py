"""Build a signed dedicated display for the first live receiver."""

import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

from tools import build_x86 as build
from tools import kloc, live_x86

SOURCE = "972b8c7e5cd34114"
MANIFEST = build.ROOT / "bench/results/x86-touch/manifest.json"


def observer_sources():
    return (
        "touch/observer.c",
        "touch/ports.S",
        "touch/pad.h",
        "boot.h",
        "ble/seed.h",
        "touch/fields.h",
        "touch/performance.h",
    )


def unsigned(generation=8):
    if generation not in (6, 8):
        raise ValueError("The paired display uses driver 6 and observer 8")
    unit = "touch/observer.c" if generation == 8 else "touch/control.c"

    files = (
        observer_sources()
        if generation == 8
        else (unit, "touch/ports.S", "touch/pad.h", "boot.h", "ble/seed.h")
    )
    sources = {f: sha256((build.SOURCE / f).read_bytes()).hexdigest() for f in files}
    counts = kloc.count_tree(str(build.SOURCE))
    record = json.loads(MANIFEST.read_text())
    # Both the installed driver and an earlier live runtime can still be
    # resident during a trial. Count both, even when headers are shared.
    live = sum(counts["gate/x86/" + f] for f in sources)
    previous = counts["gate/x86/touch/control.c"] + counts["gate/x86/touch/ports.S"]
    if record["lines"] + live + previous > kloc.BUDGETS["stage2"]:
        raise ValueError("Transition and live runtime exceed 4,000 lines")
    with tempfile.TemporaryDirectory() as d:
        for source, obj in (
            (unit, "control.c.obj"),
            ("touch/ports.S", "ports.S.obj"),
        ):
            subprocess.run(
                [
                    build.compiler(),
                    *build.FLAGS,
                    "-Oz",
                    "-DBLE_BOOT",
                    "-DTOUCH_BOOT",
                    f"-DPOS_VERSION={generation}",
                    "-c",
                    str(build.SOURCE / source),
                    "-o",
                    obj,
                ],
                check=True,
                cwd=d,
            )
        raw = live_x86.runtime(build.linker(), Path(d), generation)
    body = raw[live_x86.HEADER.size :]
    return raw, {
        "generation": generation,
        "source": SOURCE,
        "sha256": sha256(body).hexdigest(),
        "signed_bytes": len(raw) + live_x86.SIGNATURE,
        "sources": sources,
        "lines_with_headers": live,
    }


def package(key, generation=8):
    raw, metadata = unsigned(generation)
    header = raw[: live_x86.HEADER.size]
    return header + live_x86.sign(key, header) + raw[len(header) :], metadata


if __name__ == "__main__":
    output = build.ROOT / "build/touch/observer8.live"
    output.parent.mkdir(parents=True, exist_ok=True)
    raw, metadata = unsigned()
    output.write_bytes(raw)
    print(json.dumps(metadata, indent=2))
