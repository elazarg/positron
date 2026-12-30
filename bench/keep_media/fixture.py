"""Disposable x86 guest with a read-only boot stick and an optional fault disk."""

import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from bench.portable_boot.guest import Guest
from harness import x86_boot
from harness.devices.faultdisk import FaultDisk
from harness.devices.nbd_backend import NbdBackend
from harness.rig.qmp import QmpClient
from harness.worlds.portable import firmware


class MediaGuest(Guest):
    def __init__(self, qmp, work, process):
        super().__init__(qmp, work)
        self.process = process

    def wait_for_exit(self, timeout=None):
        if self.process.wait(timeout=timeout):
            raise RuntimeError("The disposable guest exited with an error")


@contextmanager
def fixture(initial):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "volume.img"
        path.write_bytes(initial)
        disk = FaultDisk(path)
        backend = NbdBackend(disk)
        try:
            yield backend
        finally:
            backend.close()
            disk.close()
        if backend.errors:
            raise ValueError(f"USB fault backend failed: {backend.errors}")


@contextmanager
def guest(
    image,
    accel,
    backend=None,
    *,
    volatile=True,
    port=2,
    removable=True,
    window=False,
    allow_reset=False,
    wired=False,
    resolution=(1280, 800),
):
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        firmware(work)
        (work / "usb.img").write_bytes(image)
        args = x86_boot._argv(accel, standalone=True)
        if window or allow_reset:
            args.remove("-no-reboot")
        if wired:
            args[args.index("-machine") + 1] += ",i8042=off"
            args += [
                "-device",
                "usb-kbd,bus=xhci.0,id=keyboard,port=3",
                "-device",
                "usb-mouse,bus=xhci.0,id=mouse,port=4",
            ]
        args[args.index("qemu-xhci,id=xhci")] += ",addr=6,p2=4,p3=4"
        width, height = resolution
        args[args.index("VGA")] = f"VGA,xres={width},yres={height}"
        if window:
            args[args.index("-display") + 1] = "gtk,zoom-to-fit=on"
            args += ["-name", "POSITRON disposable USB trial", "-monitor", "none"]
        args[
            args.index("usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=1")
        ] += ",port=1"
        if backend:
            backend.disk.restore_power()
            args += backend.qemu_drive("trial")
            if not volatile:
                args[-1] = args[-1].replace("cache=writeback", "cache=writethrough")
            args += [
                "-device",
                f"usb-storage,bus=xhci.0,port={port},drive=trial,removable={'on' if removable else 'off'}",
            ]
            if wired:
                args[-1] += ",id=workspace"
        with subprocess.Popen(args, cwd=work) as proc:
            try:
                path = str(work / "qmp.sock")
                QmpClient.wait_for_socket(path, time.monotonic() + 8)
                with QmpClient(path) as qmp:
                    if qmp.execute("query-kvm")["enabled"] != (accel == "kvm"):
                        raise ValueError("Unexpected accelerator")
                    yield MediaGuest(qmp, work, proc)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=8)
                if backend:
                    if not backend.wait_disconnected(8):
                        raise TimeoutError("USB server still connected")
                    backend.disk.lose_cache()
