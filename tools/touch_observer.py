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
    return ("touch/observer.c", "touch/ports.S", "touch/pad.h", "boot.h", "ble/seed.h")


def package(key, generation=7):
    if generation not in (6, 7):
        raise ValueError("The paired display uses driver 6 and observer 7")
    unit = "touch/observer.c" if generation == 7 else "touch/control.c"

    sources = {
        f: sha256((build.SOURCE / f).read_bytes()).hexdigest()
        for f in (unit, *observer_sources()[1:])
    }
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
    header, body = raw[:56], raw[56:]
    signed = header + live_x86.sign(key, header) + body
    return signed, {
        "generation": generation,
        "source": SOURCE,
        "sha256": sha256(body).hexdigest(),
        "signed_bytes": len(signed),
        "sources": sources,
        "lines_with_headers": live,
    }
