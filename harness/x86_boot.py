"""Exercise a trusted removable x64 gate image in a disposable QEMU PC."""

from __future__ import annotations

from contextlib import ExitStack
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time

from harness.rig.qmp import QmpClient, QmpError
from tools import x86_media

OVMF = Path("/usr/share/OVMF")


def _argv(accel, standalone=False):
    if accel not in ("kvm", "tcg"):
        raise ValueError("Select kvm or tcg")
    # OVMF occasionally stopped before loading the USB image with the
    # default KVM irqchip on the test host. Use one fixed profile per mode.
    args = [
        "qemu-system-x86_64", "-no-user-config", "-nodefaults", "-no-reboot",
        "-machine", "q35,kernel-irqchip=split" if accel == "kvm" else "q35",
        "-m", "256M", "-smp", "1",
        "-accel", accel, "-cpu", "host" if accel == "kvm" else "max",
        "-nic", "none", "-display", "none", "-device", "VGA",
        "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
        "-drive", "if=pflash,unit=1,format=raw,file=vars.fd",
        "-device", "qemu-xhci,id=xhci",
        "-drive", "if=none,id=stick,format=raw,readonly=on,file=usb.img",
        "-device", "usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=1",
        "-qmp", "unix:qmp.sock,server=on,wait=off",
    ]
    if standalone:
        args[args.index("-cpu")+1] += ",hypervisor=off"
        return args
    return args + [
        "-chardev", "file,id=log,path=debug.log",
        "-device", "isa-debugcon,iobase=0xe9,chardev=log",
        "-chardev", "socket,id=port,path=port.sock",
        "-device", "isa-serial,index=0,chardev=port",
    ]


# A screen-side witness independent of debugcon. Each number encodes a
# row of five pixels, with the most significant column on the left.
GLYPHS = {
    (14, 17, 19, 21, 25, 17, 14): "0", (4, 12, 4, 4, 4, 4, 14): "1",
    (14, 17, 1, 2, 4, 8, 31): "2", (30, 1, 1, 14, 1, 1, 30): "3",
    (2, 6, 10, 18, 31, 2, 2): "4", (31, 16, 16, 30, 1, 1, 30): "5",
    (14, 16, 16, 30, 17, 17, 14): "6", (31, 1, 2, 4, 8, 8, 8): "7",
    (14, 17, 17, 14, 17, 17, 14): "8", (14, 17, 17, 15, 1, 1, 14): "9",
    (14, 17, 17, 31, 17, 17, 17): "A", (30, 17, 17, 30, 17, 17, 30): "B",
    (15, 16, 16, 16, 16, 16, 15): "C", (30, 17, 17, 17, 17, 17, 30): "D",
    (31, 16, 16, 30, 16, 16, 31): "E", (31, 16, 16, 30, 16, 16, 16): "F",
    (30, 17, 17, 30, 16, 16, 16): "P", (15, 16, 16, 14, 1, 1, 30): "S",
    # The rest of the gate's font, for reading what the operator screen says it did.
    (15, 16, 16, 23, 17, 17, 15): "G", (17, 17, 17, 31, 17, 17, 17): "H",
    (14, 4, 4, 4, 4, 4, 14): "I", (7, 2, 2, 2, 2, 18, 12): "J",
    (17, 18, 20, 24, 20, 18, 17): "K", (16, 16, 16, 16, 16, 16, 31): "L",
    (17, 27, 21, 21, 17, 17, 17): "M", (17, 25, 25, 21, 19, 19, 17): "N",
    (14, 17, 17, 17, 17, 17, 14): "O", (14, 17, 17, 17, 21, 18, 13): "Q",
    (30, 17, 17, 30, 20, 18, 17): "R", (31, 4, 4, 4, 4, 4, 4): "T",
    (17, 17, 17, 17, 17, 17, 14): "U", (17, 17, 17, 17, 17, 10, 4): "V",
    (17, 17, 17, 21, 21, 27, 17): "W", (17, 17, 10, 4, 10, 17, 17): "X",
    (17, 17, 10, 4, 4, 4, 4): "Y", (31, 1, 2, 4, 8, 16, 31): "Z",
    (0, 0, 0, 31, 0, 0, 0): "-", (1, 1, 2, 4, 8, 16, 16): "/",
}


def _screen(ppm: bytes, challenge: int) -> dict:
    header = re.match(rb"P6\n(\d{1,5}) (\d{1,5})\n255\n", ppm)
    if not header:
        raise ValueError("Expected a binary PPM from QMP")
    width, height = map(int, header.groups())
    pixels = ppm[header.end():]
    if width < 640 or height < 480 or len(pixels) != width * height * 3:
        raise ValueError("Invalid screen extent")
    scale = min(width // 512, height // 360)
    panel = min(width // scale - 32, 656)
    left = (width - scale * panel) // 2
    top = (height - scale * min(height // scale - 32, 416)) // 2
    mint, dim = bytes.fromhex("60e6ad"), bytes.fromhex("91aabf")

    def pixel(x, y):
        offset = 3 * ((top + y * scale) * width + left + x * scale)
        return pixels[offset:offset+3]

    def read(x, y, size, count, color):
        result = ""
        for i in range(count):
            rows = tuple(sum(16 >> c for c in range(5)
                             if pixel(x + size*(6*i+c), y + size*r) == color)
                         for r in range(7))
            result += GLYPHS.get(rows, "?")
        return result

    title = read(0, 47, 6, 4, mint)
    strips = sum(pixel(panel-200+37*i, 79) == mint for i in range(6))
    displayed = read(panel-190, 101, 2, 16, dim).lower()
    if title != "PASS" or strips != 6 or displayed != f"{challenge:016x}":
        raise ValueError(f"Unexpected gate screen {title!r}, {strips} strips, value {displayed!r}")
    return dict(width=width, height=height, sha256=sha256(ppm).hexdigest(),
                title=title, strips=strips, displayed=displayed)


def _capture(work, accel, deadline, standalone):
    # There is only one accelerator argument, so older QEMU can use query-kvm
    # to distinguish between the two possible backends.
    path = str(work / "qmp.sock")
    QmpClient.wait_for_socket(path, deadline)
    with QmpClient(path, timeout=max(.01, min(3, deadline-time.monotonic()))) as monitor:
        try:
            active = monitor.execute("query-accelerators")["enabled"]
        except QmpError as exc:
            if exc.error_class != "CommandNotFound":
                raise
            active = "kvm" if monitor.execute("query-kvm")["enabled"] else "tcg"
        if active != accel:
            raise RuntimeError("QEMU started the wrong accelerator")
        devices = monitor.execute("query-block")
        sticks = [dev for dev in devices if dev["device"] == "stick"]
        if len(sticks) != 1 or not sticks[0]["inserted"]["ro"]:
            raise RuntimeError("Expected one read-only boot drive")
        if standalone:
            # No COM1 or debug console. Observe the same completion mark
            # a person at the laptop will see. Confirm it again after stop.
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for the standalone display")
                monitor.execute("screendump", filename="screen.ppm")
                try:
                    _screen((work / "screen.ppm").read_bytes(), 43)
                    break
                except ValueError:
                    time.sleep(.1)
        monitor.execute("stop")
        monitor.execute("screendump", filename="screen.ppm")
        version = monitor.greeting["QMP"]["version"]["qemu"]
        return version, (work / "screen.ppm").read_bytes()


def _trace(raw: bytes, challenge: int | None) -> list[str]:
    """Check the prefix on every read. Count only newline-terminated records."""
    lines = raw.decode("ascii").split("\n")
    tail = lines.pop()
    expected = [
        "POSITRON X64 1", r"EXIT ([a-f0-9]{16}) ([a-f0-9]{16})", r"GATE ([a-f0-9]{13}000)",
        "USER 000000000000002a", r"FAULT 0000000000000005 ([a-f0-9]{16})",
        "TIMER 000000000000001b", "RESUME 000000000000002b",
    ]
    if challenge is not None:
        expected.extend([f"CONTROL {challenge:016x}", "HALT PASS"])
    if len(lines) > len(expected) or (len(lines) == len(expected) and tail):
        raise ValueError(f"Unsolicited gate output {raw[-256:]!r}")
    for line, pattern in zip(lines, expected):
        match = re.fullmatch(pattern, line)
        if match is None or not all(int(n, 16) for n in match.groups()):
            raise ValueError(f"Invalid gate response {line!r}")
    if len(lines) >= 5 and lines[2].split()[1] != lines[4].split()[2]:
        raise ValueError("The fault address differs from the gate page table root")
    return lines


def _observe(work, proc, serial, deadline, stack):
    log = work / "debug.log"
    challenge = None
    raw = b""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            problem = (work / "stderr").read_text(errors="replace")
            raise RuntimeError(f"QEMU exited with status {proc.returncode}. {problem[-1024:]}")
        if log.exists():
            with log.open("rb") as stream:
                raw = stream.read(1024)
            if len(raw) == 1024:
                raise ValueError("Gate output exceeded the record limit")
            lines = _trace(raw, challenge)
            if len(lines) == 7 and challenge is None:
                # The UART challenge is unknowable while the guest runs the
                # recovery checks. A static success transcript cannot pass.
                challenge = secrets.randbelow((1 << 64) - 1) + 1
                serial.settimeout(max(0.001, deadline - time.monotonic()))
                port, _ = serial.accept()
                # Keep the socket open until halt. An early hangup may drop
                # bytes before QEMU forwards them to the emulated UART.
                stack.enter_context(port)
                port.sendall(challenge.to_bytes(8, "little"))
            if len(lines) == 9:
                return lines, challenge
        time.sleep(0.01)
    raise TimeoutError(f"Boot deadline expired. Guest output {raw[-512:]!r}")


def run(image: bytes, *, accel: str = "tcg", timeout: float = 30,
        screenshot: Path | None = None, standalone: bool = False) -> dict:
    """Verify image bytes and cold-boot them. Save the PPM only to a new file."""
    argv = _argv(accel, standalone)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("A positive finite boot timeout is required")
    media = x86_media.verify(image)
    firmware = {}
    if sys.platform == "linux":
        helper = Path(__file__).resolve().parent / "rig/with_parent.py"
        argv = [sys.executable, str(helper), str(os.getpid()), *argv]
    with tempfile.TemporaryDirectory() as path, socket.socket(socket.AF_UNIX) as serial:
        work = Path(path)
        for kind in ("code", "vars"):
            data = (OVMF / f"OVMF_{kind.upper()}_4M.fd").read_bytes()
            firmware[f"{kind}_sha256"] = sha256(data).hexdigest()
            (work / f"{kind}.fd").write_bytes(data)
        (work / "usb.img").write_bytes(image)
        if not standalone:
            serial.bind(str(work / "port.sock"))
            serial.listen(1)
        with (work / "stderr").open("wb") as errors, ExitStack() as stack:
            start = time.monotonic()
            deadline = start + timeout
            proc = subprocess.Popen(argv, cwd=work, stdin=subprocess.DEVNULL,
                                    stderr=errors, stdout=subprocess.DEVNULL)
            try:
                lines, challenge = [], None
                if not standalone:
                    lines, challenge = _observe(work, proc, serial, deadline, stack)
                version, ppm = _capture(work, accel, deadline, standalone)
                elapsed = time.monotonic() - start
                if not standalone and _trace((work / "debug.log").read_bytes(), challenge) != lines:
                    raise ValueError("Gate output changed after halt")
            except QmpError as exc:
                raise RuntimeError(f"QEMU capture failed. {exc}") from exc
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
    screen = _screen(ppm, 43 if standalone else challenge)
    if screenshot is not None:
        with screenshot.open("xb") as dest:
            dest.write(ppm)
    return dict(accel=accel, qemu=version, ovmf=firmware, screen=screen, standalone=standalone,
                machine=dict(type="q35", memory_mib=256, vcpus=1, media="usb-storage",
                             cpu="host" if accel == "kvm" else "max",
                             irqchip="split" if accel == "kvm" else "default",
                             controller="qemu-xhci", readonly=True, network=False),
                image_sha256=media["image_sha256"], efi_sha256=media["efi_sha256"],
                challenge=None if standalone else f"{challenge:016x}", lines=lines,
                boot_ms=round(elapsed * 1000, 3))


def main():
    from tools.build_x86 import verified_image
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["tcg", "kvm"], default="tcg")
    parser.add_argument("--standalone", action="store_true",
                        help="omit both test ports and read the result from the screen")
    parser.add_argument("--screenshot", type=Path, help="save a new binary PPM screenshot")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    try:
        print(json.dumps(run(verified_image(), **vars(args)), indent=2))
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
