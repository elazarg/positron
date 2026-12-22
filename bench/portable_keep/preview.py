"""Run the opt-in copy preview. Only one dedicated host folder is attached."""

import os
import socket
import subprocess
from contextlib import closing

from bench.portable_keep import build
from bench.portable_keep.service import Service
from harness.worlds.native.linux import Folder
from harness.worlds.portable import command


def run(work, accel, console, path):
    if not path.is_dir():
        raise ValueError("Choose an existing empty folder for this session")
    with closing(Folder(path, create=False)) as folder:
        if os.listdir(folder.fd):
            raise ValueError(
                "Choose an empty folder. Existing revisions stay in place."
            )
        service = Service(folder)
        image, _ = build.build()
        (work / "usb.img").write_bytes(image)
        args = command(accel, console)
        args[args.index("-name") + 1] = f"POSITRON {build.VERSION}   /   VM store"
        # Pass an already connected pair. No listening port or host path in the guest.
        host, guest = socket.socketpair()
        with host, guest:
            args += [
                "-chardev",
                f"socket,id=copy,fd={guest.fileno()}",
                "-device",
                "isa-serial,index=3,chardev=copy",
            ]
            print(
                f"VM store    {folder.path}",
                "Esc opens the note. F2 selects the folder. F3 confirms one revision.",
                "Only that revision can survive closing the VM.",
                sep="\n",
                flush=True,
            )
            with subprocess.Popen(args, cwd=work, pass_fds=(guest.fileno(),)) as proc:
                guest.close()
                try:
                    while True:
                        service.exchange(host)
                except (EOFError, ConnectionError):
                    return proc.wait(timeout=5)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
