"""Observe block I/O during a standalone boot with two disposable writable disks."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from bench.x86_link import read_display
from harness.rig.qmp import QmpClient
from harness.x86_boot import OVMF, _argv
from harness.x86_operator import code
from tools import build_x86, x86_media, x86_radio


def add_radio(work, directory, lba):
    # Only mtools sees this partition offset. Its destination is a fresh local file.
    image = f"usb.img@@{lba*512}"
    subprocess.run(["mmd", "-i", image, "::/EFI/POSITRON"], cwd=work, check=True)
    for name, (_, digest) in x86_radio.FILES.items():
        with (directory/name).open("rb") as source:
            data = source.read(2*1024*1024)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected {name}")
        (work/name).write_bytes(data)
        subprocess.run(["mcopy", "-i", image, name, "::/EFI/POSITRON/"], cwd=work, check=True)


def snapshot(work, monitor):
    fields = ("wr_operations", "wr_bytes", "failed_wr_operations", "invalid_wr_operations",
              "unmap_operations", "failed_unmap_operations", "invalid_unmap_operations")
    devices = {row["device"]: row["stats"] for row in monitor.execute("query-blockstats")}
    names = ("stick", "internal")
    return dict(writes={d: {k: devices[d][k] for k in fields} for d in names},
                reads={d: devices[d]["rd_bytes"] for d in names},
                vars_sha256=sha256((work/"vars.fd").read_bytes()).hexdigest())


def commands(work, monitor):
    def screen(index):
        end = time.monotonic() + (20 if index == 1 else 4)
        while time.monotonic() < end:
            monitor.execute("screendump", filename="screen.ppm")
            try:
                session, number, value = read_display((work/"screen.ppm").read_bytes())
                if number == index:
                    return session, value
            except ValueError:
                pass
            time.sleep(.1)
        raise TimeoutError(f"Missing screen for NEXT {index}")

    session, value = screen(1)
    if value != 43:
        raise ValueError("Unexpected initial value")
    history = [("ready", value)]
    initial = snapshot(work, monitor)
    actions = [("load x dup mul 3 add", 43), ("set 99", 99), ("fault", 99), ("spin", 99),
               ("add 1", 100), ("xor 1", 101), ("run", 10204),
               ("load x 8 lt x 1 add x if", 10204), ("set 5", 5), ("run", 6),
               ("set 13", 13), ("run", 13), ("park", 13)]
    for index, (text, expected) in enumerate(actions, 1):
        for key in [*code(session, index, text), "ret"]:
            monitor.execute("send-key", keys=[dict(type="qcode", data=key)], **{"hold-time": 25})
            time.sleep(.075)
        if screen(index + 1) != (session, expected):
            raise ValueError(f"Unexpected result after {text}")
        history.append((text, expected))
    monitor.execute("stop")
    return history, initial, snapshot(work, monitor)


def trial(accel, radio=None):
    with tempfile.TemporaryDirectory() as path:
        work = Path(path)
        usb = build_x86.verified_image(link=True)
        media = x86_media.verify(usb)
        (work/"usb.img").write_bytes(usb)
        if radio:
            add_radio(work, radio, media["esp_first_lba"])
        # Use another valid EFI filesystem as the simulated internal disk.
        (work/"internal.img").write_bytes(build_x86.verified_image())
        for name in ("code", "vars"):
            shutil.copyfile(OVMF/f"OVMF_{name.upper()}_4M.fd", work/f"{name}.fd")

        def digests():
            return {name: sha256((work/name).read_bytes()).hexdigest()
                    for name in ("usb.img", "internal.img")}

        before = digests()
        args = _argv(accel, standalone=True)
        usb_index = args.index("if=none,id=stick,format=raw,readonly=on,file=usb.img")
        args[usb_index] = "if=none,id=stick,format=raw,readonly=off,file=usb.img"
        args += ["-drive", "if=none,id=internal,format=raw,readonly=off,file=internal.img",
                 "-device", "nvme,drive=internal,serial=TEST0001,bootindex=2"]
        with subprocess.Popen(args, cwd=work, stdin=subprocess.DEVNULL) as process:
            try:
                sock = str(work/"qmp.sock")
                QmpClient.wait_for_socket(sock, time.monotonic()+8)
                with QmpClient(sock, timeout=5) as monitor:
                    blocks = {b["device"]: b["inserted"] for b in monitor.execute("query-block")
                              if b["device"] in ("stick", "internal")}
                    if any(blocks[d]["ro"] for d in ("stick", "internal")):
                        raise RuntimeError("Test requires both disks to be writable")
                    history, initial, final = commands(work, monitor)
                    monitor.execute("quit")
                    if process.wait(timeout=5):
                        raise RuntimeError("Unexpected emulator exit")
            finally:
                if process.poll() is None:
                    process.kill()
        after = digests()
        report = dict(accel=accel, efi_sha256=media["efi_sha256"], radio_files=bool(radio),
                      history=history, ready=initial, parked=final, before=before, after=after)
        if not initial["reads"]["stick"] or not initial["reads"]["internal"]:
            raise RuntimeError("Expected both disks to be visible to firmware")
        if initial["vars_sha256"] != final["vars_sha256"]:
            raise RuntimeError(f"Firmware variable file changed during operator actions {report}")
        if before != after or any(any(stats.values()) for point in (initial, final)
                                  for stats in point["writes"].values()):
            raise RuntimeError(f"Unexpected disk activity {report}")
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["tcg", "kvm"], default="tcg")
    parser.add_argument("--radio", type=Path, help="copy verified radio inputs with mtools")
    options = parser.parse_args()
    print(json.dumps(trial(options.accel, options.radio), indent=2))
