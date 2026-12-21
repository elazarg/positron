"""Only the QEMU host may introduce this artificial HID producer."""

from tools import build_x86, portable, x86_media

from . import build


def image(files):
    workspace = files[x86_media.PATH]
    root = build_x86.ROOT
    inputs = {
        p: (root / p).read_bytes()
        for p in (
            *build.SHARED,
            "gate/x86/portable/mouse.c",
            "bench/input_lab/fixture.c",
        )
    }
    data = ",".join(map(str, workspace))
    inputs["payload.c"] = (
        f"const unsigned char workspace[] = {{{data}}};\n"
        "const unsigned length = sizeof(workspace);\n"
    ).encode()
    loader = portable._compile(inputs)
    return x86_media.build(
        loader, drivers=[(portable.MOUSE_FILE, files[portable.MOUSE])]
    )
