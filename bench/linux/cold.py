"""Start a fresh Linux guest on a disposable disk. No host mount or network."""

import json
import os
import re
import selectors
import signal
import stat
import subprocess
import time
from pathlib import Path

from bench.linux.build import REPO, _newc_entry

INIT = b"""#!/bin/busybox sh
set -eu
/bin/busybox mount -t devtmpfs devtmpfs /dev
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t ext4 "/dev/$1" /state
if [ "$2" = substitute ]; then
    /bin/busybox mount -t ext4 /dev/vdb /original
fi
shift
exec /usr/bin/python3 -BS /guest.py "$@"
"""

# Ask the same system interpreter which stdlib files it loaded, with no
# site packages, bytecode caches or user startup files in the guest.
MODULES = """
import sys, json, os, signal, traceback, locale, sqlite3, encodings.ascii, encodings.latin_1
sys.path.insert(0, sys.argv[1])
from bench.linux import keep_guest
print(json.dumps([m.__file__ for m in sys.modules.values() if getattr(m, "__file__", None)]))
"""


def userspace(baseline):
    python = Path("/usr/bin/python3")
    files = {python, Path("/bin/busybox")}
    modules = subprocess.check_output([python, "-IBS", "-c", MODULES, REPO], text=True)
    inputs = {Path(item) for item in json.loads(modules)}
    for path in inputs:
        if path.is_relative_to(REPO):
            if path.is_relative_to(REPO / "harness"):
                name = str(path.relative_to(REPO))
                data = (
                    subprocess.check_output(
                        ["git", "show", f"{baseline}:{name}"], cwd=REPO
                    )
                    if baseline
                    else path.read_bytes()
                )
                yield name, data
        elif path.is_relative_to("/usr/lib"):
            files.add(path)
        else:
            raise ValueError(f"Unexpected interpreter input {path}")
    for path in sorted(files):
        if path == python or path.suffix == ".so":
            names = subprocess.check_output(
                ["ldd", path], text=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
            )
            files.update(Path(p) for p in re.findall(r"(/[^\s]+) \(0x", names))
    for path in sorted(files):
        yield str(path.relative_to("/")), path.read_bytes()


def initramfs(baseline=None):
    # Only the selected interpreter modules and the synthetic workload.
    files = dict(userspace(baseline))
    files["guest.py"] = Path(__file__).with_name("keep_guest.py").read_bytes()
    files["init"] = INIT
    dirs = {"dev", "proc", "state", "tmp", "original"}
    for name in files:
        dirs.update(str(parent) for parent in Path(name).parents if str(parent) != ".")
    archive = bytearray()
    inode = 0

    def append(name, mode, data=b"", **extra):
        nonlocal inode
        inode += 1
        archive.extend(_newc_entry(name, mode, data, inode=inode, **extra))

    append(".", stat.S_IFDIR | 0o755)
    for directory in sorted(dirs):
        append(directory, stat.S_IFDIR | 0o755)
    append("dev/console", stat.S_IFCHR | 0o600, rdevmajor=5, rdevminor=1)
    for name, data in sorted(files.items()):
        append(name, stat.S_IFREG | 0o755, data)
    append("TRAILER!!!", 0)
    return bytes(archive)


def mkdisk(path):
    with path.open("xb") as out:
        out.truncate(64 * 1024**2)
    subprocess.run(
        [
            "mkfs.ext4",
            "-q",
            "-b",
            "4096",
            "-E",
            "lazy_itable_init=0,lazy_journal_init=0",
            path,
        ],
        check=True,
    )


def receive(proc, prefix, timeout=45):
    log = bytearray()
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as ready:
        ready.register(proc.stdout, selectors.EVENT_READ)
        while time.monotonic() < deadline and ready.select(deadline - time.monotonic()):
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            log.extend(chunk)
            if prefix in log:
                rest = log.partition(prefix)[2]
                if b"\n" in rest:
                    return json.loads(rest.partition(b"\n")[0])
    raise RuntimeError("No guest checkpoint\n" + log.decode(errors="replace")[-1800:])


def boot(work, kernel, initrd, accel, phase, cut, prefix):
    moved = phase == "moved"
    disk = "vdb" if moved else "vda"
    args = [
        "qemu-system-x86_64",
        "-nodefaults",
        "-display",
        "none",
        "-serial",
        "stdio",
        "-no-reboot",
        "-nic",
        "none",
        "-machine",
        f"pc,accel={accel}",
        "-cpu",
        "host" if accel == "kvm" else "max",
        "-m",
        "384M",
        "-kernel",
        kernel,
        "-initrd",
        initrd,
        "-append",
        f"console=ttyS0 panic=1 quiet rdinit=/init -- {disk} {phase} {cut}",
    ]
    drives = ["state.raw"]
    if phase in ("moved", "substitute"):
        drives.insert(0, "empty.raw")
    for name in drives:
        args.extend(["-drive", f"if=virtio,file={name},format=raw,cache=writeback"])
    with subprocess.Popen(
        args,
        cwd=work,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as proc:
        try:
            observation = receive(proc, prefix)
        finally:
            # Drop all guest RAM. No guest shutdown, unmount or cleanup.
            proc.kill()
            proc.wait()
    if proc.returncode != -signal.SIGKILL:
        raise RuntimeError("Guest exited without a host power cut")
    return observation
