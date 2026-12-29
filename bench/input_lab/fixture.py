"""Only the QEMU host may introduce this artificial HID producer."""

from tools import build_x86, portable, x86_media

from . import build


def image(files, *, restartable=False, trace_key=None, auxiliary="clock"):
    field = ("clock", "distance-x", "distance-y", "mirror-x").index(auxiliary)
    workspace = files[x86_media.PATH]
    root = build_x86.ROOT
    inputs = {
        p: (root / p).read_bytes()
        for p in (
            *build.SHARED,
            "bench/input_lab/fixture_mouse.c"
            if restartable
            else "gate/x86/portable/mouse.c",
            "bench/input_lab/fixture.c",
        )
    }
    if not restartable:
        header = "gate/x86/portable/hid.h"
        inputs[header] = (root / header).read_bytes()
    inputs["workspace"] = workspace
    inputs["payload.c"] = (
        f"const unsigned auxiliary = {field};\n"
        f"const unsigned length = {len(workspace)};\n"
        '__asm__(".section .rdata,\\"dr\\"\\n.globl workspace\\nworkspace:\\n.incbin \\"workspace\\"\\n.text");'
    ).encode()
    loader = portable._compile(inputs)
    if loader.count(workspace) != 1:
        raise ValueError("Fixture must embed one intact control or assisted image")
    return x86_media.build(
        loader,
        drivers=[(portable.MOUSE_FILE, files[portable.MOUSE])],
        trace_key=trace_key,
    )
