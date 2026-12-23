"""Observe the same tablet gestures in the stock kit and a Bochs-only fixture."""

import argparse
import ctypes
import json
import os
import select
import shutil
import struct
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path

from bench.portable_boot import bochs, pointers
from bench.portable_boot.observe import GREEN, WHITE, Screen, wait
from tools import portable

# Bochs X plugin with a four-pixel window border and a 32-pixel toolbar.
LEFT, TOP = 4, 36
TARGETS = {"PROCESSOR": (310, 110), "BLUETOOTH": (90, 110)}


@contextmanager
def display():
    # Never use the operator's display, keyboard or pointer.
    with ExitStack() as stack:
        reader, writer = os.pipe()
        for fd in (reader, writer):
            stack.callback(os.close, fd)
        command = [
            "Xvfb",
            "-displayfd",
            str(writer),
            "-screen",
            "0",
            "1024x768x24",
            "-nolisten",
            "tcp",
        ]
        with subprocess.Popen(command, pass_fds=(writer,)) as server:
            try:
                if not select.select([reader], [], [], 6)[0]:
                    raise ValueError("Virtual display did not start")
                name = ":" + str(int(os.read(reader, 32)))
                x = ctypes.CDLL("libX11.so.6")
                test = ctypes.CDLL("libXtst.so.6")
                x.XOpenDisplay.restype = ctypes.c_void_p
                connection = ctypes.c_void_p(x.XOpenDisplay(name.encode()))
                if not connection:
                    raise ValueError("Cannot open virtual display")

                def point(px, py, down=None):
                    if not test.XTestFakeMotionEvent(
                        connection, 0, px + LEFT, py + TOP, 0
                    ):
                        raise ValueError("Motion failed")
                    x.XSync(connection, 0)
                    time.sleep(0.20)
                    if down is not None:
                        if not test.XTestFakeButtonEvent(connection, 1, int(down), 0):
                            raise ValueError("Button failed")
                        x.XSync(connection, 0)

                try:
                    yield name, point
                finally:
                    x.XCloseDisplay(connection)
            finally:
                server.terminate()


def reports(data, width):
    """Read only the tablet endpoint in Bochs 2.8's synthetic USB log."""
    if (
        len(data) < 24
        or data[:4] != b"\xd4\xc3\xb2\xa1"
        or int.from_bytes(data[20:24], "little") != 189
    ):
        raise ValueError("Expected USB log")
    offset = 24
    packets = []
    while offset < len(data):
        if offset + 16 > len(data):
            raise ValueError("Short record")
        length, original = struct.unpack_from("<II", data, offset + 8)
        offset += 16
        if length != original or length < 48 or offset + length > len(data):
            raise ValueError("Invalid record length")
        record = data[offset : offset + length]
        offset += length
        if record[10] == 1:
            # The emulator coalesces consecutive reports into one record.
            if (length - 48) % width:
                raise ValueError("Partial tablet report")
            packets.extend(record[i : i + width] for i in range(48, length, width))
    return packets


def check_gestures(packets, absolute):
    # Bochs X scales by the full width and height. POSITRON maps the
    # endpoints to 0..799 and 0..599, hence the one-pixel rounding below.
    def sample(x, y, down):
        x = x * 32767 // 800
        y = y * 32767 // 600
        if absolute:
            return struct.pack("<BHHB", down, x, y, 0)
        return bytes((down, x & 255, y & 255))

    expected = [
        sample(x, y, button) for x, y in TARGETS.values() for button in (0, 1, 0)
    ]
    if absolute:
        expected.extend(
            [sample(310, 110, 0), sample(310, 110, 1), sample(0, 0, 1), sample(0, 0, 0)]
        )
    if packets != expected:
        raise ValueError("Tablet reports differ from the requested gestures")


def interact(capture, point, serial, absolute, snapshot):
    first = wait(capture, Screen.home, "graphical map", 45)
    initial = pointers.card(first)
    if initial != ("INPUT SERVICE" if absolute else "USB BOOT MOUSE"):
        raise ValueError("Unexpected pointer source")

    def key(k, check):
        os.write(serial, k)
        wait(capture, check, "keyboard response", 7)

    key(b"\x1b", lambda s: s.note(" "))
    for i, k in enumerate(b"sun", 1):
        key(bytes([k]), lambda s, value="sun"[:i]: s.note(value + " "))
    key(b"\x1b", Screen.home)
    clicks = []
    for label, (x, y) in TARGETS.items():
        point(x, y, True)
        if absolute:
            wait(
                capture,
                lambda s, x=x, y=y: (
                    pointers.ink(s, x - 1, y - 1, GREEN) and s.card(2, "INPUT RECEIVED")
                ),
                "press",
            )
        else:
            time.sleep(0.6)
        point(x, y, False)
        if absolute:
            screen = wait(
                capture,
                lambda s, x=x, y=y, label=label: (
                    s.selected(label) and pointers.ink(s, x - 1, y - 1, WHITE)
                ),
                "release",
            )
        else:
            time.sleep(0.6)
            screen = Screen(capture())
            if not screen.home():
                raise ValueError("Lost map")
        clicks.append(screen.selected(label))
    picture = "absolute.png" if absolute else "stock.png"
    saved = snapshot(picture)
    if not saved.selected("BLUETOOTH" if absolute else "Ready offline"):
        raise ValueError("Selection changed before snapshot")
    result = {
        "initial": initial,
        "after": pointers.card(screen),
        "clicks": clicks,
        "picture": picture,
    }
    if absolute:
        key(b"0", lambda s: s.selected("Ready offline"))
        point(310, 110, True)
        wait(capture, lambda s: pointers.ink(s, 309, 109, GREEN), "new contact")
        point(0, 0)
        wait(capture, lambda s: pointers.ink(s, 0, 0, GREEN), "drag to origin")
        point(0, 0, False)
        wait(
            capture,
            lambda s: pointers.ink(s, 0, 0, WHITE) and s.selected("Ready offline"),
            "release at origin",
        )
        result["drag_to_origin"] = "no click"
    key(
        b"r",
        lambda s: s.home() and s.card(2, initial) and not pointers.ink(s, 0, 0, WHITE),
    )
    key(b"2", lambda s: s.selected("PROCESSOR"))
    key(b"\x1b", lambda s: s.note("sun "))
    for i, k in enumerate(b"rise", 4):
        key(bytes([k]), lambda s, value="sunrise"[:i]: s.note(value + " "))
    return dict(result, draft="sunrise")


def exercise(binary, rom, image, absolute, out):
    import tty

    from PIL import ImageGrab

    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        work = Path(directory)
        serial, console = os.openpty()
        for fd in (serial, console):
            stack.callback(os.close, fd)
        tty.setraw(console)
        name, point = stack.enter_context(display())

        def capture(picture=None):
            frame = ImageGrab.grab(
                bbox=(LEFT, TOP, LEFT + 800, TOP + 600), xdisplay=name
            )
            if picture:
                frame.save(out / picture)
            return b"P6\n800 600\n255\n" + frame.tobytes()

        (work / "boot.fd").write_bytes(rom)
        (work / "kit.img").write_bytes(image)
        (work / "start.rc").write_text("c\n")
        config = bochs.CONFIG.format(display="x", vga="cirrus", slot=", slot1=cirrus")
        (work / "bochsrc").write_text(
            config
            + "vga: extension=cirrus\n"
            + bochs.MEDIA["usb"][0]
            + ', port2=tablet, options2="pcap:tablet.pcap"\n'
            + f"com1: enabled=1, mode=term, dev={os.ttyname(console)}\nmouse: enabled=0\n"
        )
        with subprocess.Popen(
            [binary, "-qf", "bochsrc", "-rc", "start.rc"],
            cwd=work,
            env={**os.environ, "DISPLAY": name},
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                # Enable mouse capture via Bochs' toolbar before enumeration.
                time.sleep(1)
                point(110, -14, True)
                point(110, -14, False)
                result = interact(
                    capture,
                    point,
                    serial,
                    absolute,
                    lambda picture: Screen(capture(picture)),
                )
            finally:
                proc.kill()
        if (work / "kit.img").read_bytes() != image:
            raise ValueError("USB image changed")
        packets = reports((work / "tablet.pcap").read_bytes(), 6 if absolute else 3)
        check_gestures(packets, absolute)
        result["picture_sha256"] = sha256(
            (out / result["picture"]).read_bytes()
        ).hexdigest()
        return dict(result, reports=[p.hex() for p in packets], usb_unchanged=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--ovmf2", type=Path, required=True)
    args = parser.parse_args()
    binary = shutil.which("bochs-bin")
    rom = args.ovmf2.read_bytes()
    if not binary or sha256(rom).hexdigest() != bochs.ROM:
        parser.error("Expected Bochs and the recorded 2 MiB OVMF build")
    args.out.mkdir()
    _, kit, _, meta = portable.distribution()
    pad, info = pointers.fixture("tablet.c")
    result = {
        "bochs": sha256(Path(binary).read_bytes()).hexdigest(),
        "ovmf": bochs.ROM,
        "screen": [800, 600],
        "targets": TARGETS,
        "portable": meta["efi_sha256"],
        "fixture": info,
    }
    for name, image in (("stock", kit), ("absolute", pad)):
        row = exercise(binary, rom, image, name == "absolute", args.out)
        result[name] = row
        print(name, row, flush=True)
    (args.out / "runs.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
