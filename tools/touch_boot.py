"""Share the small cold-boot touchpad probe and measured USB layout."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path

from tools import build_x86 as build
from tools import kloc, live_x86, mouse_bytes, touch_observer, touch_startup

ROOT = build.SOURCE / "touch/boot"
STUBS = ("initial.c", "input.S", "bundle.S")


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected one measured source fragment: {old!r}")
    return text.replace(old, new)


def startup(text, generation):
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


def sources(tmp, generation, *, desktop=False):
    # Start from the configured receiver with the measured USB layout.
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
    for name in STUBS:
        boot["touch/" + name] = (ROOT / name).read_bytes()
    driver = (build.SOURCE / "touch/control.c").read_bytes()
    a = driver.index(b"static int transfer(")
    b = driver.index(b"static void poll(", a)
    boot["touch/probe.h"] = driver[a:b]
    if desktop:
        boot["touch/console.S"] = (ROOT / "console.S").read_bytes()
        boot["ble/console.c"] = once(
            boot["ble/console.c"].decode(),
            "if (!last_phase || detail != last_detail) hex_word(&surface, 102, 4, detail);",
            "(void)detail;",
        ).encode()
        # The mouse is independent of the I2C pad. Only the Predator
        # profile can request discovery. The driver also checks the host.
        boot["touch/startup.c"] = once(
            boot["touch/startup.c"].decode(),
            "if (pad) action(12,0,0);",
            "if (health.product==0xaaa) action(12,0,0);",
        ).encode()
    return boot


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
        raise ValueError(f"Dashboard boot exceeds 4,000 lines ({total})")
    return {
        "receiver": receiver,
        "runtime": runtime,
        "shared": shared,
        "mouse": mouse,
        "total": total,
    }


def link(tmp, key, base, boot, app, generation, *, scene, unit, entry, mouse):
    lines = line_count(boot, app)
    layout = {}
    raw = touch_observer.link_dashboard(
        app, unit, generation, mouse, entry=entry, layout=layout
    )
    header = raw[: live_x86.HEADER.size]
    body = raw[len(header) :]
    parts = {
        "workspace": header + live_x86.sign(key, header) + body,
        "layout": scene(False),
        "with_pad": scene(True),
        "thinkpad": scene(False, thinkpad=True),
        "catalog": (tmp / "catalog").read_bytes(),
        "firmware": (tmp / "firmware").read_bytes(),
    }
    # Identify the unsigned content independently of the signing key.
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
    console = "touch/pairing.c"
    if "touch/console.S" in boot:
        subprocess.run(
            [
                build.compiler(),
                *build.FLAGS,
                "-DTOUCH_BOOT",
                "-DPOS_VERSION=1",
                "-DBLE_BOOT",
                f'-DBLE_SOURCE_ID="{receiver}"',
                "-S",
                "source/touch/pairing.c",
                "-o",
                "console.s",
            ],
            cwd=tmp,
            check=True,
        )
        prefix, plot, rest = (tmp / "console.s").read_text().partition("\nplot:")
        if not plot:
            raise ValueError("No plot service in the boot console")
        (tmp / "console-prefix.s").write_text(prefix + "\n")
        (tmp / "console-rest.s").write_text(plot + rest)
        console = "touch/console.S"
    loader = touch_startup.link(
        tmp, receiver, parts, base["programs"], control="touch/input.S", console=console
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
