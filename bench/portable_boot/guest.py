"""A PC with a stock USB controller, no radio model and two temporary disks."""

import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from harness import x86_boot
from harness.rig.qmp import QmpClient
from harness.worlds.portable import firmware

INTERNAL = b"\x5a" * (4 << 20)
WRITES = (
    "wr_operations",
    "wr_bytes",
    "failed_wr_operations",
    "invalid_wr_operations",
    "unmap_operations",
    "failed_unmap_operations",
    "invalid_unmap_operations",
)
BOARDS = {
    "q35": ("q35", "qemu-xhci", "VGA"),
    "i440fx-uhci": ("pc", "piix3-usb-uhci", "bochs-display"),
    "i440fx-ehci": ("pc", "usb-ehci", "virtio-vga"),
}


class Guest:
    def __init__(self, qmp, work, internal=INTERNAL, *, stick=None, process=None):
        self.qmp = qmp
        self.work = work
        self.internal = internal
        self.stick = work / "stick.img" if stick is None else stick
        self.process = process

    def wait_for_exit(self, timeout=None):
        if not self.process or self.process.wait(timeout=timeout):
            raise RuntimeError("The disposable guest did not exit cleanly")

    def capture(self):
        self.qmp.execute("screendump", filename="screen.ppm")
        return (self.work / "screen.ppm").read_bytes()

    def save(self, path):
        self.qmp.execute("screendump", filename="screen.png", format="png")
        path.write_bytes((self.work / "screen.png").read_bytes())

    def press(self, *keys):
        for key in keys:
            self.qmp.execute(
                "send-key", keys=[{"type": "qcode", "data": key}], **{"hold-time": 35}
            )
            time.sleep(0.085)

    def mouse(self, dx, dy, down=None):
        events = [
            {"type": "rel", "data": {"axis": axis, "value": delta}}
            for axis, delta in (("x", dx), ("y", dy))
            if delta
        ]
        if down is not None:
            events.append({"type": "btn", "data": {"button": "left", "down": down}})
        self.qmp.execute("input-send-event", events=events)
        time.sleep(0.12)

    def click(self, x, y):
        """Find the top-left edge, then move in boot-protocol sized steps."""
        for _ in range(6):
            self.mouse(-120, -120)
        while x or y:
            self.mouse(min(110, x), min(110, y))
            x, y = max(0, x - 110), max(0, y - 110)
        self.mouse(0, 0, True)
        self.mouse(0, 0, False)

    def drive_stats(self):
        drives = {
            row["device"]: row["inserted"]["ro"]
            for row in self.qmp.execute("query-block")
            if row["device"] in ("stick", "internal")
        }
        if drives != {"stick": False, "internal": False}:
            raise ValueError("Expected writable USB and NVMe test drives")
        rows = {r["device"]: r["stats"] for r in self.qmp.execute("query-blockstats")}
        return {
            name: {key: rows[name][key] for key in ("rd_bytes", *WRITES)}
            for name in drives
        }

    def no_writes(self, image):
        rows = self.drive_stats()
        for drive in ("stick", "internal"):
            stats = rows[drive]
            if any(stats[key] for key in WRITES):
                raise ValueError(f"{drive} received a write or discard")
            expected = image if drive == "stick" else self.internal
            actual = self.stick if drive == "stick" else self.work / "internal.img"
            if actual.read_bytes() != expected:
                raise ValueError(f"Unexpected changes to {drive}")
        if not rows["stick"]["rd_bytes"]:
            raise ValueError("No observed boot medium reads")


@contextmanager
def guest(
    image,
    accel,
    width,
    height,
    *,
    keyboard="i8042",
    mouse=False,
    rdrand=True,
    extra=0,
    board="q35",
    internal=INTERNAL,
    rom=None,
    copy_port=False,
    pointing=(),
    backend=None,
    no_shutdown=False,
    allow_reset=False,
    window=False,
    usb_once=False,
):
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        if backend is None:
            (work / "stick.img").write_bytes(image)
        elif Path(backend.disk.path).read_bytes() != image:
            raise ValueError("Expected the same disposable boot disk")
        (work / "internal.img").write_bytes(internal)
        args = x86_boot._argv(accel, standalone=True)
        if allow_reset:
            args.remove("-no-reboot")
        if window:
            args[args.index("-display") + 1] = "gtk,zoom-to-fit=off,show-menubar=off"
            args += ["-name", "POSITRON disposable notebook", "-monitor", "none"]
        if no_shutdown:
            args.append("-no-shutdown")
        if rom is None:
            firmware(work)
        else:
            if usb_once:
                raise ValueError("The one-time USB fixture needs OVMF")
            (work / "firmware.rom").write_bytes(rom)
            for item in (
                "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
                "if=pflash,unit=1,format=raw,file=vars.fd",
            ):
                i = args.index(item)
                del args[i - 1 : i + 1]
            args += ["-bios", "firmware.rom"]
            if width and height:
                args += ["-serial", "file:console.log"]
        chipset, controller, display = (
            BOARDS[board] if isinstance(board, str) else board
        )
        idx = args.index("-machine") + 1
        args[idx] = args[idx].replace("q35", chipset)
        args[args.index("qemu-xhci,id=xhci")] = f"{controller},id=usb"
        idx = args.index("usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=1")
        args[idx] = args[idx].replace("bus=xhci.0", "bus=usb.0")
        if usb_once:
            # A single USB selection in scratch firmware. On reset the
            # first option is the inert marker on the simulated NVMe.
            from bench.dev_cycle.guest import variables

            (work / "vars.fd").write_bytes(variables(image))
            args[idx] = args[idx].replace("bootindex=1", "bootindex=2")
            args += [
                "-chardev",
                "file,id=marker,path=internal-entry",
                "-device",
                "isa-debugcon,iobase=0xe9,chardev=marker",
            ]
        if width and height:
            args[args.index("VGA")] = f"{display},xres={width},yres={height}"
        else:
            i = args.index("VGA")
            args[i - 1 : i + 1] = ["-serial", "file:console.log"]
        idx = args.index("if=none,id=stick,format=raw,readonly=on,file=usb.img")
        args[idx] = (
            "if=none,id=stick,format=raw,file=stick.img"
            if backend is None
            else backend.qemu_drive("stick")[1]
        )
        args += [
            "-drive",
            "if=none,id=internal,format=raw,file=internal.img",
            "-device",
            f"nvme,drive=internal,serial=LOCALTEST,bootindex={1 if usb_once else 2}",
        ]
        if keyboard != "i8042":
            args[args.index("-machine") + 1] += ",i8042=off"
        if keyboard == "usb":
            args += ["-device", "usb-kbd,bus=usb.0"]
        if mouse:
            args += ["-device", "usb-mouse,bus=usb.0"]
        for device in pointing:
            args += ["-device", device]
        for i in range(extra):
            args += ["-device", f"pcie-root-port,id=extra{i},chassis={i + 1}"]
        if not rdrand:
            args[args.index("-cpu") + 1] += ",rdrand=off"
        if copy_port:
            args += [
                "-chardev",
                "socket,id=copy,path=copy.sock,server=on,wait=off",
                "-device",
                "isa-serial,index=3,chardev=copy",
            ]
        with subprocess.Popen(args, cwd=work) as proc:
            try:
                path = str(work / "qmp.sock")
                QmpClient.wait_for_socket(path, time.monotonic() + 8)
                with QmpClient(path) as qmp:
                    stick = None if backend is None else Path(backend.disk.path)
                    yield Guest(qmp, work, internal, stick=stick, process=proc)
            finally:
                # The fault disk intentionally never replies to a held request.
                # A clean QEMU exit could wait forever trying to drain it.
                if backend is not None and backend.disk.held is not None:
                    proc.kill()
                else:
                    proc.terminate()
                proc.wait(timeout=6)
