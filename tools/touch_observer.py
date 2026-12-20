"""Build a signed dedicated display for the first live receiver."""

import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

from tools import build_x86 as build
from tools import kloc, live_x86, mouse_bytes

SOURCE = "972b8c7e5cd34114"
BOOT_SOURCE = "5a7f0298b0a05c99"
PAIRED_SOURCE = "4d7a70558da4c8e2"
FIRST_PRELOAD_SOURCE = "8907c3e8ad5fe200"
FIRST_SERVICE_SOURCE = "7e2b1c8d6f59557d"
PRELOAD_SOURCE = "9cdcf5a976972603"
FIRST_DESKTOP_SOURCE = "48ea6955d938761f"
DESKTOP_SOURCE = "cf3a065ffea101b1"
DESKTOP_SHA = "1af7c4bc33c0b3063c3a1f1405582996ee54802b64e66e6cc66e9d43d8f15747"
DIRECT_BUILDS = {
    FIRST_DESKTOP_SOURCE: (
        "v0.13.1",
        "e023556356520dde7fca7e25ffea1a114f8f17daa2f6dcf4d395bdd4242a1e3d",
    ),
    DESKTOP_SOURCE: ("v0.13.2", DESKTOP_SHA),
}
# A release identifies the USB image. Generation 13 identifies its protocol.
RESCUE_SOURCE = "632dfacf4b6ffea4"
PREVIEW_SOURCE = "73a917944334767b"
MANAGED_SOURCE = "d6a85b17e624fa29"
MANAGED_BUILDS = {
    RESCUE_SOURCE: ("v0.13.3", DESKTOP_SHA),
    PREVIEW_SOURCE: ("v0.13.4-rc.1", DESKTOP_SHA),
    MANAGED_SOURCE: ("v0.13.4", DESKTOP_SHA),
}
DESKTOP_BUILDS = DIRECT_BUILDS | MANAGED_BUILDS
SERVICE_RECEIVERS = (FIRST_SERVICE_SOURCE, PRELOAD_SOURCE, *DESKTOP_BUILDS)
BOOT_RECEIVERS = (BOOT_SOURCE, PAIRED_SOURCE, FIRST_PRELOAD_SOURCE, *SERVICE_RECEIVERS)
DASHBOARD_RECEIVERS = (SOURCE, *BOOT_RECEIVERS)
MANIFEST = build.ROOT / "bench/results/x86-touch/manifest.json"
GEN10_REV = "780f17f1217c3a57f43a11db6628c0c12e99d5a2"
GEN10_SHA = "e781ec3d909dcd9773afe59281b2050ddce3d76592561e37cc923f42903dc9b1"
GEN11_SHA = "0388a84361cd598aac0775fdbc6f748db6a541bc1f7f50d154a12cb327f50d2d"
GEN12_SHA = "b0b272688f0306fd7f803c47059e95a06e2b97e1646f7f27a96c4e26ce3081bb"
GEN13_SHA = "263b3ab8f80ae070aa3978e2a45031b19130814a7c10c28bc1a75b2658638468"
BACKLIGHT_BUILDS = {11: GEN11_SHA, 12: GEN12_SHA, 13: GEN13_SHA}
GEN13_REV = "7d0bbc68bfdcefb52f35531695eff7dce232f6ea"
GEN12_REV = "e05c8709f6ecee4b6f71286eb4b802fe4c82b95d"
CURRENT = 13


def dashboard_digest(receiver, generation):
    """The USB-only desktop builds share a protocol with the original station.
    Match the receiver and runtime together, even for a read-only check.
    """
    if receiver in DESKTOP_BUILDS:
        return DESKTOP_BUILDS[receiver][1] if generation == 13 else None
    return BACKLIGHT_BUILDS.get(generation)


def observer_sources(generation=CURRENT):
    files = (
        "touch/observer.c",
        "touch/ports.S",
        "touch/pad.h",
        "boot.h",
        "ble/seed.h",
        "touch/fields.h",
        "touch/performance.h",
        "touch/panels.h",
        "touch/precision.h",
    )
    if generation >= 11:
        files += ("touch/focus.h", "touch/backlight.h")
    if generation >= 12:
        files += ("touch/workspace.c",)
    return files


def measured_sources(generation):
    """Reproduce an earlier signed dashboard even when the working sources move."""
    revisions = {10: GEN10_REV, 11: GEN12_REV, 12: GEN12_REV, 13: GEN13_REV}
    revision = revisions[generation]
    record = MANIFEST.with_name(f"physical{generation}.json")
    archive = json.loads(record.read_bytes())["build"]
    if archive["sha256"] != BACKLIGHT_BUILDS.get(generation, GEN10_SHA):
        raise ValueError("Unexpected measured dashboard")
    inputs = {}
    for name in observer_sources(generation):
        data = (build.SOURCE / name).read_bytes()
        expected = archive["sources"][name]
        if sha256(data).hexdigest() != expected:
            data = subprocess.check_output(
                ["git", "show", f"{revision}:gate/x86/{name}"], cwd=build.ROOT
            )
            if sha256(data).hexdigest() != expected:
                raise ValueError("Archived dashboard inputs changed")
        inputs[name] = data
    return inputs


def unsigned(generation=CURRENT):
    if generation not in (6, 10, 11, 12, CURRENT):
        raise ValueError("Unsupported dashboard generation")
    unit = "touch/observer.c" if generation >= 10 else "touch/control.c"

    if generation >= 12:
        unit = "touch/workspace.c"
    files = (
        observer_sources(generation)
        if generation >= 10
        else (unit, "touch/ports.S", "touch/pad.h", "boot.h", "ble/seed.h")
    )
    old = json.loads((MANIFEST.parent / "physical10.json").read_text())["build"]
    prior = json.loads((MANIFEST.parent / "physical12.json").read_text())["build"]
    if prior["sha256"] != GEN12_SHA:
        raise ValueError("Unexpected generation 12 baseline")
    inputs = (
        measured_sources(generation)
        if generation >= 10
        else {name: (build.SOURCE / name).read_bytes() for name in files}
    )
    sources = {name: sha256(data).hexdigest() for name, data in inputs.items()}
    counts = kloc.count_tree(str(build.SOURCE))
    for name, data in inputs.items():
        if name.endswith((".h", ".c")):
            counts["gate/x86/" + name] = len(kloc.strip_c(data.decode()))
    record = json.loads(MANIFEST.read_text())
    # Both the installed driver and an earlier live runtime can still be
    # resident during a trial. Count both, even when headers are shared.
    live = sum(
        len(
            kloc.strip_asm(data.decode(), True)
            if name.endswith(".S")
            else kloc.strip_c(data.decode())
        )
        for name, data in inputs.items()
    )
    previous = counts["gate/x86/touch/control.c"] + counts["gate/x86/touch/ports.S"]
    mouse = mouse_bytes.mouse_bytes() if generation >= 10 else None
    if mouse:
        if (
            sha256(mouse).hexdigest()
            != "b5bd6a9398f5e4cf4ae32f495f08941bf8623044b623c5df6a0b86537c4f69bf"
        ):
            raise ValueError("Expected the measured wired mouse binary")
        live += len(Path(mouse_bytes.__file__).read_text().splitlines())
    charge = record["lines"] + live + previous
    overlap = {}
    if generation == 13:
        # Only a confirmed 12 may upgrade to 13. Count both versions of
        # each changed file and the shared mouse generator exactly once.
        if (
            prior["mouse_sha256"] != sha256(mouse).hexdigest()
            or sources.keys() != prior["sources"].keys()
        ):
            raise ValueError("Recount the generation 12 handoff")
        shared = sum(
            counts["gate/x86/" + name]
            for name, digest in sources.items()
            if record["sources"].get(name) == digest == prior["sources"][name]
        )
        base = record["lines"] + prior["lines_with_headers"] - shared
        charge = base + sum(
            counts["gate/x86/" + name]
            for name, digest in sources.items()
            if prior["sources"][name] != digest
        )
        overlap = {
            "dashboard_handoff_lines": charge,
            "resident_lines": record["lines"] + live - shared,
        }
    elif generation >= 11:
        # Count distinct file versions across the receiver and both banks.
        # Only the same measured mouse generator is shared by both dashboards.
        if (
            old["sha256"] != GEN10_SHA
            or old["mouse_sha256"] != sha256(mouse).hexdigest()
        ):
            raise ValueError("Unexpected generation 10 baseline")
        union = record["lines"] + old["lines_with_headers"]
        for name, digest in old["sources"].items():
            if record["sources"].get(name) == digest:
                if sources[name] != digest:
                    raise ValueError("Recount the shared receiver headers")
                union -= counts["gate/x86/" + name]
        union += sum(
            counts["gate/x86/" + name]
            for name, digest in sources.items()
            if digest not in (record["sources"].get(name), old["sources"].get(name))
        )
        overlap = {"driver_handoff_lines": charge, "dashboard_handoff_lines": union}
        if generation == 12:
            # Generation 11 is a strict subset of the new sources. No
            # additional version of any file is resident on that route.
            prior = json.loads((MANIFEST.parent / "physical11.json").read_text())[
                "build"
            ]
            if (
                prior["sha256"] != GEN11_SHA
                or prior["mouse_sha256"] != sha256(mouse).hexdigest()
                or not prior["sources"].items() <= sources.items()
            ):
                raise ValueError("Recount the generation 11 handoff")
        charge = max(charge, union)
    if charge > kloc.BUDGETS["stage2"]:
        raise ValueError(f"Transition and live runtime exceed 4,000 lines ({charge})")
    raw = link_dashboard(inputs, unit, generation, mouse)
    body = raw[live_x86.HEADER.size :]
    if generation == 10 and sha256(body).hexdigest() != GEN10_SHA:
        raise ValueError("Use the original compiler and linker for generation 10")
    return raw, {
        **overlap,
        **({"mouse_sha256": sha256(mouse).hexdigest()} if mouse else {}),
        "generation": generation,
        "source": SOURCE,
        "header_sha256": sha256(raw[: live_x86.HEADER.size]).hexdigest(),
        "entry_offset": live_x86.HEADER.unpack_from(raw)[3],
        "body_bytes": len(body),
        "bank_bytes": live_x86.BANK,
        "sha256": sha256(body).hexdigest(),
        "signed_bytes": len(raw) + live_x86.SIGNATURE,
        "sources": sources,
        "lines_with_headers": live,
    }


def link_dashboard(inputs, unit, generation, mouse, *, entry="positron", layout=None):
    """Link one complete dashboard source set, including its mouse extension."""
    with tempfile.TemporaryDirectory() as d:
        for name, data in inputs.items():
            src = Path(d) / name
            src.parent.mkdir(exist_ok=True, parents=True)
            src.write_bytes(data)
        for source, obj in (
            (unit, "control.c.obj"),
            ("touch/ports.S", "ports.S.obj"),
        ):
            path = Path(d) / source
            if mouse and source == "touch/ports.S":
                (Path(d) / "mouse.bin").write_bytes(mouse)
                combined = Path(d) / "inputs.S"
                combined.write_text(
                    path.read_text()
                    + '\n.text\n.incbin "mouse.bin",0,4\n.globl wired\nwired:\n.incbin "mouse.bin",4\n'
                )
                path = combined
            subprocess.run(
                [
                    build.compiler(),
                    *build.FLAGS,
                    "-Oz",
                    "-DBLE_BOOT",
                    "-DTOUCH_BOOT",
                    f"-DPOS_VERSION={generation}",
                    "-c",
                    str(path),
                    "-o",
                    obj,
                ],
                check=True,
                cwd=d,
            )
        linker = build.linker()
        if generation >= 10:
            linker = [*linker, "/merge:.rdata=.text"]
        raw = live_x86.runtime(linker, Path(d), generation, entry=entry, layout=layout)
        if mouse and raw.count(mouse) != 1:
            raise ValueError("Linked input extension mismatch")
    return raw


def package(key, generation=CURRENT):
    raw, metadata = unsigned(generation)
    header = raw[: live_x86.HEADER.size]
    return header + live_x86.sign(key, header) + raw[len(header) :], metadata


if __name__ == "__main__":
    output = build.ROOT / f"build/touch/observer{CURRENT}.live"
    output.parent.mkdir(parents=True, exist_ok=True)
    raw, metadata = unsigned()
    output.write_bytes(raw)
    print(json.dumps(metadata, indent=2))
