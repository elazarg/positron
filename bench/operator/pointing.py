"""Reproduce synthetic pointing windows with the production dashboard in host RAM."""

import argparse
import json
import re
import shlex
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

from harness.live.font import FONT
from tools import touch_desktop

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "bench/results/ganglion/pointing-v1/trace.json"
SOURCE = "bench/operator/pointing.c"
VERSION = "v0.13.4"
ORIGIN = {
    "profile": f"generation 13 {VERSION} synthetic desktop in host RAM",
    "time": "ordered windows on a simulated clock, no latency measurements",
    "attempt": "synthetic request before transfer, independent of acceptance",
    "link": "dashboard reports 2, 17, 18, 20 plus the local armed bit",
    "routes": "[adapter attachment epoch, dashboard report count]",
    "offset": "logical pixels relative to the starting tip",
    "selection": "[card, hold, page]",
    "view": "cursor shape, ink and selected panel fingerprint read from framebuffer pixels",
    "shared": "both witnesses depend on one dashboard, process and synthetic adapters",
}


def measure():
    glyphs = bytes(32 * 7) + b"".join(FONT[i : i + 7] for i in range(0, 96 * 8, 8))
    scene = touch_desktop.scene(True, version=VERSION)
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "dashboard"
        deps = Path(tmp) / "sources.d"
        subprocess.run(
            [
                "cc",
                "-O2",
                "-std=gnu11",
                "-Wall",
                "-Werror",
                "-Igate/x86",
                "-MMD",
                "-MT",
                "dashboard",
                "-MF",
                deps,
                SOURCE,
                "-o",
                exe,
            ],
            cwd=ROOT,
            check=True,
        )
        inputs = deps.read_text().replace("\\\n", " ").split(":", 1)[1]
        paths = {
            (ROOT / name).resolve().relative_to(ROOT) for name in shlex.split(inputs)
        }
        hashes = {
            name.as_posix(): sha256((ROOT / name).read_bytes()).hexdigest()
            for name in sorted(paths)
        }
        run = subprocess.run(
            [exe],
            input=glyphs + scene,
            stdout=subprocess.PIPE,
            cwd=tmp,
            check=True,
            timeout=10,
        )
    record = {
        "format": "pointing-v1",
        "provenance": ORIGIN
        | {
            "font_sha256": sha256(glyphs).hexdigest(),
            "scene_sha256": sha256(scene).hexdigest(),
            "sources_sha256": hashes,
        },
        "windows": [json.loads(line) for line in run.stdout.splitlines()],
    }
    replay(record)
    return record


def _require(condition, what):
    if not condition:
        raise ValueError(f"Unexpected {what}")


def _expect(actual, expected, what):
    _require(
        json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), what
    )


def replay(record):
    """Audit this fixed experiment. Only the windows go to a learner."""
    _require(isinstance(record, dict), "trace type")
    _expect(sorted(record), ["format", "provenance", "windows"], "trace fields")
    _expect(record["format"], "pointing-v1", "format")
    info = record["provenance"]
    _require(isinstance(info, dict), "provenance type")
    _expect(
        sorted(info),
        sorted([*ORIGIN, "font_sha256", "scene_sha256", "sources_sha256"]),
        "sources",
    )
    _expect({k: info[k] for k in ORIGIN}, ORIGIN, "witness definitions")
    sources = info["sources_sha256"]
    required = {SOURCE, "gate/x86/boot.h", "gate/x86/ble/seed.h"}
    required.update(
        f"gate/x86/touch/{name}"
        for name in (
            "backlight.h",
            "devices.h",
            "fields.h",
            "focus.h",
            "observer.c",
            "pad.h",
            "panels.h",
            "performance.h",
            "pointers.h",
            "precision.h",
            "workspace.c",
        )
    )
    if (
        not isinstance(sources, dict)
        or required != sources.keys()
        or any(
            not isinstance(h, str) or not re.fullmatch("[0-9a-f]{64}", h)
            for h in [info["font_sha256"], info["scene_sha256"], *sources.values()]
        )
    ):
        raise ValueError("Incomplete provenance")

    # Reconstruct the intended test sequence separately from C. A late
    # mouse release after reconnection supplies a report but commits nothing.
    mouse, pad = ["mouse", "move"], ["touchpad", "move"]
    down, up = ["mouse", "press"], ["mouse", "release"]
    press, release = ["touchpad", "press"], ["touchpad", "release"]
    # fmt: off
    attempts = [
        None, mouse, mouse, pad, pad, None, down, up, press, release,
        down, None, up, pad, mouse, pad, None, up, mouse,
        None, pad, mouse, None, pad, mouse, None, pad, None,
        mouse, mouse, press, release,
    ]
    # fmt: on
    windows = record["windows"]
    _require(isinstance(windows, list), "windows type")
    _expect(len(windows), len(attempts), "window count")
    routes = {"mouse": [1, 0], "touchpad": [1, 1]}
    x, commits, cancellations, armed = 0, 1, 0, False
    for n, attempt in enumerate(attempts):
        if n == 11:
            cancellations += 1
            armed = False
        if n == 16:
            routes["mouse"] = [2, 0]
        if n == 22:
            routes["touchpad"] = [2, 0]
        if n == 28:
            routes["mouse"][1] = 0
        if attempt and n not in (12, 14, 20):
            route, gesture = attempt
            routes[route][1] += 1
            if gesture == "move":
                x += 9
            elif gesture == "press":
                armed = True
            elif armed:
                commits += 1
                armed = False
        link = routes | {
            "offset": [x, 0],
            "commits": commits,
            "cancellations": cancellations,
            "armed": armed,
            "selection": [2, 0, 0],
        }
        hidden = n in (11, 12)
        view = {
            "offset": None if hidden else [x, 0],
            "ink": "absent" if hidden else "green" if armed else "white",
            "panel": "814474c0",
        }
        expected = {
            "seq": n,
            "attempt": attempt,
            "link": None if n == 26 else link,
            "view": None if n == 24 else view,
        }
        _expect(windows[n], expected, f"pointing window {n}")
    return len(windows)


def encode(record):
    """One observation per line so changes to order or coverage are visible."""
    prefix = json.dumps({k: record[k] for k in ("format", "provenance")}, indent=2)
    rows = ",\n".join(
        "    " + json.dumps(row, separators=(",", ":")) for row in record["windows"]
    )
    return prefix[:-2] + ',\n  "windows": [\n' + rows + "\n  ]\n}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record", type=Path, help="write a new trace to an unused path")
    mode.add_argument(
        "--replay", type=Path, help="check the recorded sequence without a compiler"
    )
    mode.add_argument(
        "--check", type=Path, default=ARCHIVE, help="compare with a fresh native run"
    )
    args = parser.parse_args()
    if args.record:
        result = measure()
        args.record.parent.mkdir(parents=True, exist_ok=True)
        with args.record.open("x", encoding="utf-8") as stream:
            stream.write(encode(result))
    else:
        result = json.loads((args.replay or args.check).read_bytes())
        replay(result)
        if not args.replay:
            _expect(measure(), result, "native reproduction")
    print(f"{len(result['windows'])} pointing windows verified")


if __name__ == "__main__":
    main()
