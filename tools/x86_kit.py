"""Prepare a portable operator and optionally a local Linux relay runtime."""
from __future__ import annotations

import argparse
from hashlib import sha256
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
        for name in ("x86_lan", "x86_operator"):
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
                 "harness/rig/qmp", "harness/x86_lan", "harness/x86_operator", "harness/x86_boot",
                 "harness/x86_relay"):
        shutil.copyfile(ROOT/(name+".py"), out/(name+".py"))
    image = build_x86.verified_image(link=True)
    shutil.copyfile(build_x86.OUTPUT/"link"/x86_media.PATH, out/"operator.efi")
    (out/"image.sha256").write_text(sha256(image).hexdigest()+"\n")
    (out/"lib/ld-linux-x86-64.so.2").chmod(0o700)
    (out/"qemu-system-x86_64").chmod(0o700)


def kit(directory, include_runtime=False):
    directory.mkdir(parents=True, exist_ok=False)
    client(directory/"operator.pyz")
    shutil.copyfile(ROOT/"gate/x86/operator.html", directory/"operator.html")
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
    parser.add_argument("--runtime", action="store_true")
    args = parser.parse_args()
    kit(args.directory, args.runtime)
