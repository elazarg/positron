"""Build a cold-boot notebook in a temporary guest tree. No device access."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path
from textwrap import dedent, indent

from harness.cockpit.revisions import ReportPages
from tools import build_x86 as build
from tools import kloc, live_x86, mouse_bytes, touch_observer, touch_startup

ROOT = Path(__file__).parent
GENERATION = 16
SHARED = 17


def reports(generation):
    if generation == GENERATION:
        return ReportPages.ORIGINAL
    if generation == SHARED:
        return ReportPages.FOREGROUND
    raise ValueError("Unknown notebook generation")


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected one measured source fragment: {old!r}")
    return text.replace(old, new)


def display(text):
    """Share the dashboard meter without painting stats over the editor."""
    text = once(text, "static u8 scene[CAPACITY];", "static u8 *scene;")
    start = text.index("        u32 windows=perf.windows;")
    end = text.index("        if (tap_until", start)
    sample = text[start:end]
    body = indent(dedent(sample), "    ").replace("api->clock", "clock")
    body = once(body, "if (perf.page)", "if (shown && perf.page)")
    text = once(text, sample, "        sample_display(now,api->clock);\n")
    return once(
        text,
        "int positron(",
        "static void sample_display(u64 now,u64 clock) {\n"
        + body
        + "    if (!shown) connection();\n}\n\nint positron(",
    )


def focus(text):
    """The map shortcuts are ordinary characters in a note."""
    for title, hint in (
        ("SELECT", "INPUT"),
        ("CLICK A DEVICE OR", "TYPING IN NOTE"),
        ("PRESS 1-8 TO PIN", "ESC FOR DASHBOARD"),
    ):
        text = once(text, f'"{title}"', f'shown ? "{title}" : "{hint}"')
    text = once(text, "SUB,id==6 ?", 'SUB,!shown ? "ESC FOR MAP CONTROLS" : id==6 ?')
    text = once(text, "label(555,477,", "if (shown) label(555,477,")
    return once(text, '"INVENTORY ONLY"', 'shown ? "DASHBOARD KEYS" : "TYPING IN NOTE"')


def startup(text, generation=GENERATION):
    """Drop the intermediate live release. Keep all normal activation checks."""
    start = text.index("static int prepare(")
    end = text.index("/* Use the measured boot_info", start)
    text = text[:start] + text[end:]
    text = once(text, "driver[], workspace", "workspace")
    text = once(
        text,
        "static u8 descriptor[30];",
        "extern u8 descriptor[30];\nextern int prepare(struct service *);",
    )
    text = once(text, "prepare();", "prepare(&services);")
    text = once(text, "WORKSPACE_SIZE,13", f"WORKSPACE_SIZE,{generation}")
    return once(text, "live.generation==13", f"live.generation=={generation}")


def sources(tmp, generation=GENERATION):
    # assemble() first reproduced both the original receiver and the
    # measured USB preload. Take the exact configured inputs from that build.
    manifest = json.loads(touch_observer.MANIFEST.read_bytes())
    units = set(manifest["sources"]) | set(touch_startup.STARTUP)
    units.remove("touch/control.c")
    boot = {name: (tmp / "source" / name).read_bytes() for name in units}
    console = once(boot["ble/console.c"].decode(), '"LOCAL PAD"', '"KEYBOARD"')
    boot["ble/console.c"] = once(
        console, "ESC PAD   F2 KEY", "ESC BACK  F2 KEY"
    ).encode()
    boot["touch/startup.c"] = startup(
        boot["touch/startup.c"].decode(), generation
    ).encode()
    for name in ("initial.c", "input.S", "bundle.S"):
        boot["touch/" + name] = (ROOT / "boot" / name).read_bytes()
    driver = (build.SOURCE / "touch/control.c").read_bytes()
    a = driver.index(b"static int transfer(")
    b = driver.index(b"static void poll(", a)
    boot["touch/probe.h"] = driver[a:b]
    app = {
        name: (build.SOURCE / name).read_bytes()
        for name in touch_observer.observer_sources(13)
    }
    for name in ("route.h", "revision.h", "note.c"):
        app[name] = (ROOT / name).read_bytes()
    pages = reports(generation)
    if generation == SHARED:
        # A separate guest receiver admits a companion on exactly its own
        # foreground generation. The measured USB receiver stays unchanged.
        boot["touch/transition.h"] = once(
            boot["touch/transition.h"].decode(),
            "live.generation == 13",
            f"live.generation == {generation}",
        ).encode()
        # session.c reserves reports 24 and up for the active service.
        text = once(app["note.c"].decode(), "Generation 16", f"Generation {generation}")
        text = once(text, "i==24 &&", f"i=={pages.request} &&")
        app["note.c"] = once(text, "i==25 &&", f"i=={pages.payload} &&").encode()
    app["touch/focus.h"] = focus(app["touch/focus.h"].decode()).encode()
    app["touch/observer.c"] = display(app["touch/observer.c"].decode()).encode()
    return boot, app


def line_count(boot, app):
    """Charge different versions separately, including the full mouse generator."""

    def count(units):
        return sum(
            len(
                kloc.strip_asm(data.decode(), True)
                if name.endswith(".S")
                else kloc.strip_c(data.decode())
            )
            for name, data in units
        )

    receiver = count(boot.items())
    shared = count(boot.items() & app.items())
    runtime = count(app.items())
    mouse = len(Path(mouse_bytes.__file__).read_text().splitlines())
    total = receiver + runtime - shared + mouse
    if total > kloc.BUDGETS["stage2"]:
        raise ValueError(f"Notebook boot exceeds 4,000 lines ({total})")
    return {
        "receiver": receiver,
        "runtime": runtime,
        "shared": shared,
        "mouse": mouse,
        "total": total,
    }


def assemble(tmp, key, generation=GENERATION):
    _, base = touch_startup.assemble(tmp, key, preload=True)
    boot, app = sources(tmp, generation)
    lines = line_count(boot, app)
    mouse = mouse_bytes.mouse_bytes()
    layout = {}
    raw = touch_observer.link_dashboard(
        app, "note.c", generation, mouse, entry="note_entry", layout=layout
    )
    header = raw[: live_x86.HEADER.size]
    body = raw[len(header) :]
    parts = {
        "workspace": header + live_x86.sign(key, header) + body,
        "layout": touch_startup.scene(False, preload=True, generation=generation),
        "with_pad": touch_startup.scene(True, preload=True, generation=generation),
        "thinkpad": touch_startup.scene(
            False, preload=True, thinkpad=True, generation=generation
        ),
        "catalog": (tmp / "catalog").read_bytes(),
        "firmware": (tmp / "firmware").read_bytes(),
    }
    # Hash the signed program's unsigned content. Guest keys are disposable.
    inputs = {
        name: sha256(data).hexdigest()
        for name, data in (boot | (parts | {"workspace": raw})).items()
    }
    receiver = build.source_id(inputs)
    for name, data in boot.items():
        (tmp / "source" / name).write_bytes(data)
    subprocess.run(
        [
            build.compiler(),
            *build.FLAGS,
            "-DTOUCH_BOOT",
            "-DPOS_VERSION=1",
            "-DBLE_BOOT",
            "-Oz",
            "-S",
            "source/touch/initial.c",
            "-o",
            "initial.s",
        ],
        cwd=tmp,
        check=True,
    )
    loader = touch_startup.link(
        tmp, receiver, parts, base["programs"], control="touch/input.S"
    )
    if loader.count(mouse) != 1:
        raise ValueError("Expected one copy of the measured mouse in the EFI")
    return loader, {
        "base": base["receiver"],
        "receiver": receiver,
        "generation": generation,
        "lines": lines,
        "runtime_sha256": sha256(body).hexdigest(),
        "mouse_sha256": sha256(mouse).hexdigest(),
        "layout": layout,
        "bank_bytes": live_x86.BANK,
        "efi_bytes": len(loader),
        "inputs": dict(sorted(inputs.items())),
        "runtime_sources": {
            name: sha256(data).hexdigest() for name, data in app.items()
        },
    }
