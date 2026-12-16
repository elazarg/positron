"""Host one x86 gate in QEMU so that it outlives whatever operates it.

`harness.x86_relay.machine` starts QEMU as a child of the relay, so the
virtual machine ends with the relay. Here a small keeper process owns QEMU
and nothing else. Relays, workers and observers are separate processes that
attach to sockets in the machine's directory and can be killed and replaced
while the gate keeps running.

    start(image, directory)   boot verified media, return once the sockets exist
    monitor(directory, name)  a QMP connection: `relay`, `client` or `control`
    serial(directory)         the gate's UART, for a machine started without `keyboard`
    stop(directory)           end the machine

Each socket serves one connection at a time. A second process that connects
while the first is alive waits, which is the only arbitration between two
relays: the one QEMU is talking to holds the keyboard.

The keeper ends QEMU after `lifetime` seconds whatever else happens, so an
abandoned rehearsal cannot poll a host CPU forever. It attaches no network
and no host drive: the boot media is a read-only copy inside the directory.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from harness import x86_boot
from harness.rig.qmp import QmpClient

ROOT = Path(__file__).resolve().parents[1]
MONITORS = ("control", "relay", "client")
RECORD = "vm.json"


def _argv(accel, keyboard):
    args = x86_boot._argv(accel, standalone=keyboard)
    at = args.index("unix:qmp.sock,server=on,wait=off")
    args[at] = "unix:control.sock,server=on,wait=off"
    for name in MONITORS[1:]:
        args += ["-qmp", f"unix:{name}.sock,server=on,wait=off"]
    if not keyboard:
        # QEMU listens, so a relay can connect, die and be followed by another.
        at = args.index("socket,id=port,path=port.sock")
        args[at] = "socket,id=port,path=port.sock,server=on,wait=off"
    return args


def _keep(directory, accel, keyboard, lifetime):
    """The keeper: start QEMU, write the record, end QEMU on a signal or at the deadline."""
    work = Path(directory)
    args = _argv(accel, keyboard)
    if sys.platform == "linux":
        helper = Path(__file__).resolve().parent / "rig/with_parent.py"
        args = [sys.executable, str(helper), str(os.getpid()), *args]
    with (work / "qemu.stderr").open("wb") as errors:
        proc = subprocess.Popen(args, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors)

        def leave(*_):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, leave)
        signal.signal(signal.SIGINT, leave)
        record = dict(keeper=os.getpid(), qemu=proc.pid, accel=accel, keyboard=keyboard, lifetime=lifetime,
                      started=time.time(), started_monotonic=time.monotonic(),
                      image_sha256=sha256((work / "usb.img").read_bytes()).hexdigest())
        (work / "vm.tmp").write_text(json.dumps(record))
        (work / "vm.tmp").replace(work / RECORD)
        try:
            proc.wait(timeout=lifetime)
        except subprocess.TimeoutExpired:
            pass
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            (work / "vm.exit").write_text(json.dumps(dict(returncode=proc.returncode, ended=time.time())))


def start(image, directory, accel="tcg", *, keyboard=True, lifetime=900, wait=15):
    """Boot the image in a new machine directory and return its record.

    The directory must not already hold a machine. `keyboard` selects the
    port-free profile the physical boot uses: input on the i8042 keyboard,
    output on the display only. Without it the gate talks on its UART.
    """
    from tools import x86_media
    x86_media.verify(image)
    work = Path(directory)
    work.mkdir(parents=True, exist_ok=True)
    if (work / RECORD).exists() or (work / "usb.img").exists():
        raise ValueError("This directory already holds a machine. Choose a new one")
    if type(lifetime) not in (int, float) or not 0 < lifetime <= 24 * 3600:
        raise ValueError("Give the machine a lifetime of at most a day, in seconds")
    (work / "usb.img").write_bytes(image)
    for name in ("code", "vars"):
        (work / f"{name}.fd").write_bytes((x86_boot.OVMF / f"OVMF_{name.upper()}_4M.fd").read_bytes())
    command = [sys.executable, "-m", "harness.x86_host", "keep", str(work.resolve()), accel,
               "keyboard" if keyboard else "uart", str(lifetime)]
    # The keeper must not be a child of this process: it has to outlive it, and nobody here
    # will wait for it. A short-lived launcher starts it in its own session and exits.
    launcher = ("import subprocess, sys; subprocess.Popen(sys.argv[2:], cwd=sys.argv[1], start_new_session=True, "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=open('keeper.stderr', 'wb'))")
    subprocess.run([sys.executable, "-c", launcher, str(ROOT), *command], cwd=work, check=True)
    deadline = time.monotonic() + wait
    names = [f"{name}.sock" for name in MONITORS] + ([] if keyboard else ["port.sock"])
    while not ((work / RECORD).exists() and all((work / name).exists() for name in names)):
        if (work / "vm.exit").exists() or time.monotonic() > deadline:
            stop(work)
            problem = (work / "keeper.stderr").read_text(errors="replace")[-500:]
            raise RuntimeError(f"The machine did not start. {problem}")
        time.sleep(.02)
    return status(work)


def _running(pid, directory):
    """Is this pid still the keeper of this directory? Guards against a reused pid."""
    try:
        words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return b"harness.x86_host" in words and str(Path(directory).resolve()).encode() in words


def status(directory):
    work = Path(directory)
    record = json.loads((work / RECORD).read_text())
    record["alive"] = _running(record["keeper"], work) and not (work / "vm.exit").exists()
    return record


def stop(directory, wait=5):
    """End the machine in this directory. Safe to call twice."""
    work = Path(directory)
    try:
        record = json.loads((work / RECORD).read_text())
    except (OSError, ValueError):
        return False
    pid = record["keeper"]
    if not _running(pid, work):
        return False
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while _running(pid, work):
        if time.monotonic() > deadline:
            os.kill(pid, signal.SIGKILL)   # QEMU follows through its parent-death signal
            break
        time.sleep(.02)
    return True


def _short(directory, name):
    """A path to a socket in the directory that fits in `sun_path` however deep the directory is."""
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    return fd, f"/proc/self/fd/{fd}/{name}"


def monitor(directory, name, timeout=4):
    """Connect to one of the machine's QMP sockets. QEMU answers one connection per socket."""
    if name not in MONITORS:
        raise ValueError(f"Choose one of {MONITORS}")
    fd, path = _short(directory, f"{name}.sock")
    try:
        client = QmpClient(path, timeout=timeout)
        client.connect()
        return client
    finally:
        os.close(fd)


def serial(directory, timeout=5):
    """Connect to the UART of a machine started without `keyboard`."""
    fd, path = _short(directory, "port.sock")
    port = socket.socket(socket.AF_UNIX)
    try:
        port.settimeout(timeout)
        port.connect(path)
        return port
    except BaseException:
        port.close()
        raise
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    begin = modes.add_parser("start", help="boot the operator image in a new directory and return")
    begin.add_argument("directory", type=Path)
    begin.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    begin.add_argument("--uart", action="store_true", help="use the UART profile instead of keyboard and display")
    begin.add_argument("--lifetime", type=float, default=900, help="seconds until the keeper ends the machine")
    for name in ("status", "stop"):
        modes.add_parser(name).add_argument("directory", type=Path)
    keep = modes.add_parser("keep")   # internal: the detached keeper
    keep.add_argument("directory")
    keep.add_argument("accel")
    keep.add_argument("profile")
    keep.add_argument("lifetime", type=float)
    args = parser.parse_args(argv)
    try:
        if args.mode == "keep":
            return _keep(args.directory, args.accel, args.profile == "keyboard", args.lifetime)
        if args.mode == "start":
            from tools import build_x86
            record = start(build_x86.verified_image(link=True), args.directory, args.accel,
                           keyboard=not args.uart, lifetime=args.lifetime)
        elif args.mode == "stop":
            record = dict(stopped=stop(args.directory))
        else:
            record = status(args.directory)
        print(json.dumps(record))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Host failed. {exc}\n")


if __name__ == "__main__":
    main()
