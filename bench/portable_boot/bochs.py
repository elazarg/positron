"""Run the kit through Bochs' text console on disposable USB and ATA media."""

import os
import select
import signal
import subprocess
import tempfile
import time
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

from bench.portable_boot import kit
from tools import portable, x86_media

# Ubuntu jammy ovmf 2022.02-3, a 2 MiB image that fits Bochs 2.8.
ROM = "6e934ef1ecbed63a2060fcef3117528f6148ce92a054c17bd8ebac1619731346"
CONFIG = """display_library: {display}
megs: 256
romimage: file=boot.fd
vgaromimage: file=/usr/share/seabios/vgabios-{vga}.bin
cpu: model=corei7_haswell_4770, ips=50000000
pci: enabled=1, chipset=i440fx{slot}
boot: disk
log: emulator.log
panic: action=fatal
clock: sync=none
"""
MEDIA = {
    "usb": ('usb_uhci: enabled=1, port1=disk:kit.img, options1="speed:full"', b"/USB("),
    "ata": ('ata0-master: type=disk, path="kit.img", mode=flat', b"/Ata("),
}


def interact(proc, serial, terminal, path, control):
    """Only accept a response from a fresh POSITRON screen for each key."""
    banner = b"POSITRON   /   PORTABLE   " + portable.VERSION.upper().encode()
    transcript = bytearray()

    def expect(key, marker):
        if key:
            os.write(serial, key)
        start = len(transcript)
        deadline = time.monotonic() + (6 if key else 40)
        while proc.poll() is None and time.monotonic() < deadline:
            for fd in select.select([serial, terminal], [], [], 0.2)[0]:
                data = os.read(fd, 16384)
                if fd == serial:
                    transcript.extend(data)
            frame = transcript[start:]
            if not control:
                frame = frame.rsplit(b"\x1b[2J", 1)[-1]
            if banner in frame and marker in frame:
                return
        raise ValueError(f"Bochs did not display {marker!r}")

    if control:
        banner = b"BdsDxe: failed to load"
        expect(b"", b'BdsDxe: starting Boot0002 "EFI Internal Shell"')
        if path not in transcript or b"POSITRON" in transcript:
            raise ValueError("Unexpected control boot")
        return bytes(transcript)

    expect(b"", b"TEXT CONSOLE")
    if not any(
        b"BdsDxe: starting" in line and path in line for line in transcript.splitlines()
    ):
        raise ValueError("Unconfirmed firmware boot path")
    expect(b"d", b"Needs graphics")
    expect(b"\x1b", b"TEXT CONSOLE")
    expect(b"2", b"PROCESSOR   x86-64")
    expect(b"\x1b", b"SCRATCHPAD")
    for i, key in enumerate(b"sunrise", 1):
        if i == 4:
            expect(b"\x1b", b"PROCESSOR   x86-64")
            expect(b"\t", b"DEVICE LIST")
            expect(b"r", b"DEVICE LIST")
            expect(b"\x1b", b"\r\nsun\r\n")
        expect(bytes([key]), b"\r\n" + b"sunrise"[:i] + b"\r\n")
    return bytes(transcript)


def exercise(image, rom, binary, medium, files, *, control=False):
    import tty

    if sha256(rom).hexdigest() != ROM:
        raise ValueError("Expected the recorded 2 MiB OVMF ROM")
    adapter, path = MEDIA[medium]
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        work = Path(directory)
        (work / "boot.fd").write_bytes(rom)
        (work / "kit.img").write_bytes(image)
        target = ["-i", f"{work / 'kit.img'}@@{kit.LAYOUTS['mbr'] * 512}"]
        if control:
            subprocess.run(
                ["mren", *target, "::/" + x86_media.PATH, "::/EFI/BOOT/UNUSED.EFI"],
                check=True,
            )
        before = (work / "kit.img").read_bytes()
        (work / "start.rc").write_text("c\n")
        terminal, screen = os.openpty()
        serial, console = os.openpty()
        for fd in (terminal, screen, serial, console):
            stack.callback(os.close, fd)
        tty.setraw(console)
        (work / "bochsrc").write_text(
            CONFIG.format(display="term", vga="stdvga", slot="")
            + adapter
            + f"\ncom1: enabled=1, mode=term, dev={os.ttyname(console)}\n"
        )
        with subprocess.Popen(
            [binary, "-qf", "bochsrc", "-rc", "start.rc"],
            cwd=work,
            env={**os.environ, "TERM": "xterm"},
            stdin=screen,
            stdout=screen,
            stderr=screen,
        ) as proc:
            try:
                trace = interact(proc, serial, terminal, path, control)
                visible = (work / "kit.img").read_bytes()
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
                    os.write(terminal, b"q\n")
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        after = (work / "kit.img").read_bytes()
        if visible != after:
            raise ValueError("Disk changed during shutdown")
        for name, data in files.items():
            if control and name == x86_media.PATH:
                name = "EFI/BOOT/UNUSED.EFI"
            if subprocess.check_output(["mtype", *target, "::/" + name]) != data:
                raise ValueError("Kit file changed")
        if (after == before) != (medium == "usb"):
            raise ValueError("Unexpected firmware disk result")
        size = 0
        if after != before:
            size = len(subprocess.check_output(["mtype", *target, "::/NvVars"]))
            if not size:
                raise ValueError("Expected firmware variable file")
        return {
            "medium": medium,
            "control": control,
            "start": "EFI shell" if control else "text console",
            "draft": None if control else "sunrise",
            "boot_disk_unchanged": before == after,
            "kit_contents_unchanged": True,
            "NvVars_bytes": size,
            "console": trace.decode("ascii").splitlines(),
        }
