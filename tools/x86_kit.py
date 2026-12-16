"""Prepare a portable operator, a Windows companion or a local Linux relay kit."""
from __future__ import annotations

import argparse
from hashlib import sha256
from ipaddress import IPv4Address
from pathlib import Path
import shutil
import subprocess
import zipfile

from tools import build_x86, x86_media

ROOT = build_x86.ROOT


def client(destination):
    """No account configuration or host state goes in the controller."""
    with zipfile.ZipFile(destination, "x") as out:
        def write(path, contents):
            out.writestr(zipfile.ZipInfo(path), contents, compress_type=zipfile.ZIP_DEFLATED)
        write("__main__.py", "from harness.x86_operator import main\nmain()\n")
        write("harness/__init__.py", "")
        for name in ("x86_lan", "x86_operator", "x86_program"):
            source = f"harness/{name}.py"
            write(source, (ROOT/source).read_bytes())
        write("LICENSE", (ROOT/"LICENSE").read_bytes())


def runtime(out):
    """Local use only. Copy the installed Ubuntu QEMU and its runtime dependencies."""
    emulator = Path("/usr/bin/qemu-system-x86_64")
    out.mkdir()
    shutil.copyfile(emulator, out/emulator.name)
    (out/"lib").mkdir()
    for line in subprocess.check_output(["ldd", str(emulator)], text=True).splitlines():
        if "not found" in line:
            raise ValueError(line)
        path = Path(line.split("=>")[-1].split()[0])
        if path.is_absolute():
            shutil.copyfile(path, out/"lib"/path.name)
    (out/"firmware").mkdir()
    for name in ("OVMF/OVMF_CODE_4M.fd", "OVMF/OVMF_VARS_4M.fd", "seabios/vgabios-stdvga.bin",
                 "qemu/kvmvapic.bin", "qemu/linuxboot_dma.bin"):
        source = Path("/usr/share")/name
        shutil.copyfile(source, out/"firmware"/source.name)
    for module in ("tools", "harness", "harness/rig"):
        (out/module).mkdir()
        (out/module/"__init__.py").touch()
    for name in ("tools/build_x86", "tools/kloc", "tools/x86_media", "harness/rig/with_parent",
                 "harness/rig/qmp", "harness/x86_lan", "harness/x86_operator", "harness/x86_program", "harness/x86_boot",
                 "harness/x86_relay"):
        shutil.copyfile(ROOT/(name+".py"), out/(name+".py"))
    image = build_x86.verified_image(link=True)
    shutil.copyfile(build_x86.OUTPUT/"link"/x86_media.PATH, out/"operator.efi")
    (out/"image.sha256").write_text(sha256(image).hexdigest()+"\n")
    (out/"lib/ld-linux-x86-64.so.2").chmod(0o700)
    (out/"qemu-system-x86_64").chmod(0o700)


def kit(directory, include_runtime=False, *, windows=False, relay=None):
    if windows and include_runtime:
        raise ValueError("Select either the Windows companion or the Linux relay")
    if relay is not None:
        if not windows:
            raise ValueError("The optional relay address is for the Windows companion")
        relay = IPv4Address(relay)
    directory.mkdir(parents=True, exist_ok=False)
    client(directory/"operator.pyz")
    shutil.copyfile(ROOT/"gate/x86/operator.html", directory/"operator.html")
    if windows:
        if relay is not None:
            (directory/"relay.txt").write_bytes(f"{relay}\r\n".encode("ascii"))
        shutil.copyfile(ROOT/"bench/x86_peer.py", directory/"companion.py")
        for name in ("Start.cmd", "Continue.cmd", "START-HERE.txt"):
            data = (ROOT/"gate/x86/windows"/name).read_text(encoding="ascii")
            (directory/name).write_bytes(data.replace("\n", "\r\n").encode("ascii"))
    if include_runtime:
        runtime(directory/"runtime")
        shutil.copyfile(ROOT/"gate/x86/START-HERE.txt", directory/"START-HERE.txt")
        shutil.copyfile(ROOT/"tools/x86_launch.py",directory/"relay.py")
    checksums = []
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            checksums.append(f"{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(directory)}\n")
    (directory/"SHA256SUMS").write_text("".join(checksums))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--runtime", action="store_true")
    profile.add_argument("--windows", action="store_true")
    parser.add_argument("--relay", type=IPv4Address, help="default IPv4 address in a private Windows kit")
    args = parser.parse_args()
    if args.relay and not args.windows:
        parser.error("--relay requires --windows")
    kit(args.directory, args.runtime, windows=args.windows, relay=args.relay)
