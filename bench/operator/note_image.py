"""Build a cold-boot notebook in a temporary guest tree. No device access."""

from functools import partial
from pathlib import Path
from textwrap import dedent, indent

from harness.cockpit.revisions import ReportPages
from tools import mouse_bytes, touch_boot, touch_observer, touch_startup
from tools.touch_boot import once

ROOT = Path(__file__).parent
GENERATION = 16
SHARED = 17


def reports(generation):
    if generation == GENERATION:
        return ReportPages.ORIGINAL
    if generation == SHARED:
        return ReportPages.FOREGROUND
    raise ValueError("Unknown notebook generation")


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
    return touch_boot.startup(text, generation)


def sources(tmp, generation=GENERATION):
    boot = touch_boot.sources(tmp, generation)
    app = touch_observer.measured_sources(13)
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


def assemble(tmp, key, generation=GENERATION):
    _, base = touch_startup.assemble(tmp, key, preload=True)
    boot, app = sources(tmp, generation)
    return touch_boot.link(
        tmp,
        key,
        base,
        boot,
        app,
        generation,
        scene=partial(touch_startup.scene, preload=True, generation=generation),
        unit="note.c",
        entry="note_entry",
        mouse=mouse_bytes.mouse_bytes(),
    )
