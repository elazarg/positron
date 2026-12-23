"""Build a development entry for an existing paired v0.13.6 installation."""

from pathlib import Path

from bench.input_lab import volume
from bench.input_lab.wire import check
from tools import build_x86, kloc, portable, touch_media
from tools.boot_cycle import build, drivers

HERE = Path(__file__).parent
SOURCE = HERE / "startup.c"
INCLUDED = ("gate/x86/portable/main.c", "gate/x86/portable/graphics.c")


TRACE = (
    HERE / "input_view.h",
    HERE / "i2c_view.h",
    *(build_x86.SOURCE / "i2c_pad" / name for name in ("route.h", "pad.h")),
)


def entry(files):
    """Pin the two existing drivers. Do not rebuild either dashboard slot."""
    inputs = portable.workspace_units(portable.inputs())
    inputs["pins.c"] = portable._pins(files[portable.MOUSE], files[portable.NATIVE])
    for path in (SOURCE, *TRACE):
        inputs[path.relative_to(build_x86.ROOT).as_posix()] = path.read_bytes()
    lines = sum(kloc.native_lines(inputs.items()).values())
    check(lines <= kloc.BUDGETS["stage1"], "Oversized startup")
    data = portable._compile(
        inputs,
        entry="development",
        included=INCLUDED,
    )
    return data, {
        "sha256": build.digest(data).hex(),
        "bytes": len(data),
        "lines": lines,
        "inputs": {k: build.digest(v).hex() for k, v in inputs.items()},
    }


def profile(original):
    """Only static public files go into the checksum list or guest builder."""
    files = dict(original)
    allowed = volume.PAIR - {build.UPDATE, touch_media.PRIVATE}
    check(
        len({k.upper() for k in files}) == len(files)
        and all(k.upper() in allowed for k in files),
        "Expected only public files",
    )
    files.pop(drivers.SUMS, None)
    files[touch_media.BOOT], info = entry(files)
    files[drivers.GUIDE] = b"""POSITRON   /   DEVELOPMENT USB

Keep this paired stick private. Boot one computer at a time. Leave it
inserted and unplug unrelated USB devices before starting a trial.

On the Predator, the signed selector starts automatically. It runs a
pending trial once or opens the confirmed dashboard. A restart after a
consumed trial returns to that dashboard. Never remove the stick during
an update or change the firmware boot order to run a trial.

To open the portable map, press P during the two-second startup prompt.
Other machines start on the map. Use 1-8 or arrows to inspect cards,
0 to clear, Tab for devices, R to refresh and D to see available drivers.
T on the portable map opens Pointer Trace. Move, click near each corner,
then press Space to hold the result. I toggles the I2C inventory.
R clears the trace or rescans the inventory. Esc returns to the map.
Esc opens a RAM-only scratchpad. Esc again returns to the map. Copy
anything you need before switching sessions or powering off.

Keep AUDIO.KEY and TRACE.KEY private. These files and the changing
POSBOOT.UPD slot data are excluded from SHA256SUMS.
"""
    files[drivers.SUMS] = "".join(
        f"{build.digest(data).hex()}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    return files, info
