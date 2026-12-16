#!/usr/bin/env python3
"""Build the pinned, minimal Linux side of the M2 comparison."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import lzma
import os
import shutil
import stat
import subprocess
import tempfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).resolve().parent
OUT = REPO / "build" / "bench" / "linux"

# Debian 13 (trixie) stable installer kernel as archived on 2026-07-07.
# The snapshot timestamp makes the URL immutable; the digest makes corruption or
# an archive error loud.
KERNEL_URL = (
    "https://snapshot.debian.org/archive/debian/20260707T000000Z/"
    "dists/trixie/main/installer-riscv64/current/images/netboot/"
    "debian-installer/riscv64/linux"
)
KERNEL_SHA256 = "6ee827a27e45cc4a359b63d32a20a5e09b724f2ca2736447673988c756b4e304"
OPENSBI_URL = (
    "https://snapshot.debian.org/archive/debian/20260707T000000Z/"
    "pool/main/o/opensbi/opensbi_1.6-1_all.deb"
)
OPENSBI_DEB_SHA256 = (
    "dc4a43bd21a0ca11771ed8b19ee6fa8476d1d0f4976bd0b27c0357c699d27e1e"
)
OPENSBI_SHA256 = "8f34d231fde9554e1a3c511bb1efac489da310ab0462504c512994601e12d213"
DEBIAN_INITRD_URL = (
    "https://snapshot.debian.org/archive/debian/20260707T000000Z/"
    "dists/trixie/main/installer-riscv64/current/images/netboot/"
    "debian-installer/riscv64/initrd.gz"
)
DEBIAN_INITRD_SHA256 = (
    "10e24d55db91b7d6afa4979d735866d63f031557b9b48d55846500d3b725379a"
)

KERNEL = OUT / f"linux-{KERNEL_SHA256[:16]}"
OPENSBI = OUT / f"opensbi-{OPENSBI_SHA256[:16]}.bin"
DEBIAN_INITRD = OUT / f"debian-initrd-{DEBIAN_INITRD_SHA256[:16]}.gz"
SERVER = OUT / "server"
INITRAMFS = OUT / "initramfs.cpio.gz"
# The tuned arm of bench/specialization: the same kernel, firmware and modules
# with a second PID 1. The files above are built exactly as before.
TUNED_SERVER = OUT / "server-tuned"
TUNED_INITRAMFS = OUT / "initramfs-tuned.cpio.gz"
MODULE_PATHS = {
    "failover.ko": (
        "usr/lib/modules/6.12.86+deb13-riscv64/kernel/net/core/failover.ko.xz"
    ),
    "net_failover.ko": (
        "usr/lib/modules/6.12.86+deb13-riscv64/kernel/drivers/net/"
        "net_failover.ko.xz"
    ),
    "virtio_net.ko": (
        "usr/lib/modules/6.12.86+deb13-riscv64/kernel/drivers/net/"
        "virtio_net.ko.xz"
    ),
    "virtio_mmio.ko": (
        "usr/lib/modules/6.12.86+deb13-riscv64/kernel/drivers/virtio/"
        "virtio_mmio.ko.xz"
    ),
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch_kernel() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    if KERNEL.exists():
        actual = sha256(KERNEL)
        if actual != KERNEL_SHA256:
            raise RuntimeError(
                f"{KERNEL} has sha256 {actual}, expected {KERNEL_SHA256}"
            )
        return KERNEL

    temporary = KERNEL.with_suffix(".download")
    try:
        with urllib.request.urlopen(KERNEL_URL) as response:
            with temporary.open("wb") as handle:
                shutil.copyfileobj(response, handle)
        actual = sha256(temporary)
        if actual != KERNEL_SHA256:
            raise RuntimeError(
                f"downloaded kernel has sha256 {actual}, expected {KERNEL_SHA256}"
            )
        os.replace(temporary, KERNEL)
    finally:
        temporary.unlink(missing_ok=True)
    return KERNEL


def fetch_opensbi() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    if OPENSBI.exists():
        actual = sha256(OPENSBI)
        if actual != OPENSBI_SHA256:
            raise RuntimeError(
                f"{OPENSBI} has sha256 {actual}, expected {OPENSBI_SHA256}"
            )
        return OPENSBI

    package = OUT / "opensbi.deb.download"
    try:
        with urllib.request.urlopen(OPENSBI_URL) as response:
            with package.open("wb") as handle:
                shutil.copyfileobj(response, handle)
        actual = sha256(package)
        if actual != OPENSBI_DEB_SHA256:
            raise RuntimeError(
                f"downloaded OpenSBI package has sha256 {actual}, "
                f"expected {OPENSBI_DEB_SHA256}"
            )
        with tempfile.TemporaryDirectory(prefix="opensbi-", dir=OUT) as extracted:
            subprocess.run(
                [_tool("dpkg-deb"), "-x", str(package), extracted],
                check=True,
            )
            firmware = (
                Path(extracted)
                / "usr/lib/riscv64-linux-gnu/opensbi/generic/fw_dynamic.bin"
            )
            actual = sha256(firmware)
            if actual != OPENSBI_SHA256:
                raise RuntimeError(
                    f"extracted OpenSBI has sha256 {actual}, expected {OPENSBI_SHA256}"
                )
            shutil.copyfile(firmware, OPENSBI)
    finally:
        package.unlink(missing_ok=True)
    return OPENSBI


def _fetch(url: str, expected: str, destination: Path) -> Path:
    if destination.exists():
        actual = sha256(destination)
        if actual != expected:
            raise RuntimeError(
                f"{destination} has sha256 {actual}, expected {expected}"
            )
        return destination
    temporary = destination.with_suffix(".download")
    try:
        with urllib.request.urlopen(url) as response:
            with temporary.open("wb") as handle:
                shutil.copyfileobj(response, handle)
        actual = sha256(temporary)
        if actual != expected:
            raise RuntimeError(
                f"downloaded {destination.name} has sha256 {actual}, expected {expected}"
            )
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def fetch_debian_initrd() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    return _fetch(DEBIAN_INITRD_URL, DEBIAN_INITRD_SHA256, DEBIAN_INITRD)


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None and name == "clang":
        # Same optional rootless toolchain as the EFI builder.
        cached = REPO / "build/tools/baseline-clang/root/usr/lib/llvm-21/bin/clang"
        path = shutil.which("clang-21") or shutil.which(str(cached))
    if path is None and name == "rust-lld" and shutil.which("rustc"):
        root = subprocess.check_output(["rustc", "--print", "sysroot"], cwd=REPO, text=True).strip()
        version = subprocess.check_output(["rustc", "-vV"], cwd=REPO, text=True)
        host = next(line[6:] for line in version.splitlines() if line.startswith("host: "))
        path = shutil.which(str(Path(root) / "lib/rustlib" / host / "bin/rust-lld"))
    if path is None:
        raise RuntimeError(f"{name} is required to build the Linux baseline")
    return path


def build_server(source: str = "server.c", output: Path = SERVER) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    clang = _tool("clang")
    linker = _tool("rust-lld")
    object_path = output.with_name(output.name + ".o")
    subprocess.run(
        [
            clang,
            "--target=riscv64-linux-gnu",
            "-march=rv64gc",
            "-mabi=lp64d",
            "-mno-relax",
            "-O2",
            "-ffreestanding",
            "-fno-builtin",
            "-fno-pic",
            "-fno-pie",
            "-fno-stack-protector",
            "-fno-unwind-tables",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-nostdlib",
            "-c",
            str(SOURCE / source),
            "-o",
            str(object_path),
        ],
        check=True,
    )
    subprocess.run(
        [
            linker,
            "-flavor",
            "gnu",
            "-m",
            "elf64lriscv",
            "-static",
            "-nostdlib",
            "--build-id=none",
            "-T",
            str(SOURCE / "server.ld"),
            "-o",
            str(output),
            str(object_path),
        ],
        check=True,
    )
    output.chmod(0o755)
    return output


def _newc_entry(
    name: str,
    mode: int,
    data: bytes = b"",
    *,
    inode: int,
    rdevmajor: int = 0,
    rdevminor: int = 0,
) -> bytes:
    encoded_name = name.encode("ascii") + b"\0"
    fields = (
        inode,
        mode,
        0,
        0,
        1,
        0,
        len(data),
        0,
        0,
        rdevmajor,
        rdevminor,
        len(encoded_name),
        0,
    )
    header = b"070701" + b"".join(f"{field:08x}".encode("ascii") for field in fields)
    record = header + encoded_name
    record += bytes((-len(record)) % 4)
    record += data
    record += bytes((-len(record)) % 4)
    return record


def initramfs_bytes(server: bytes) -> bytes:
    return initramfs_with_modules(server, {})


def initramfs_with_modules(server: bytes, modules: dict[str, bytes]) -> bytes:
    """Return a deterministic `newc` archive containing PID 1 and its modules."""
    archive = bytearray()
    archive += _newc_entry(
        ".",
        stat.S_IFDIR | 0o755,
        inode=1,
    )
    archive += _newc_entry(
        "dev",
        stat.S_IFDIR | 0o755,
        inode=2,
    )
    archive += _newc_entry(
        "dev/console",
        stat.S_IFCHR | 0o600,
        inode=3,
        rdevmajor=5,
        rdevminor=1,
    )
    archive += _newc_entry(
        "modules",
        stat.S_IFDIR | 0o755,
        inode=4,
    )
    inode = 5
    for name, data in sorted(modules.items()):
        archive += _newc_entry(
            f"modules/{name}",
            stat.S_IFREG | 0o644,
            data,
            inode=inode,
        )
        inode += 1
    archive += _newc_entry(
        "server",
        stat.S_IFREG | 0o755,
        server,
        inode=inode,
    )
    archive += _newc_entry(
        "TRAILER!!!",
        0,
        inode=0,
    )
    archive += bytes((-len(archive)) % 512)
    return bytes(archive)


def _newc_files(archive: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    offset = 0
    while offset + 110 <= len(archive):
        if archive[offset : offset + 6] != b"070701":
            raise RuntimeError(f"bad newc magic at offset {offset}")
        fields = [
            int(archive[offset + 6 + index * 8 : offset + 14 + index * 8], 16)
            for index in range(13)
        ]
        size = fields[6]
        name_size = fields[11]
        name_start = offset + 110
        name_end = name_start + name_size
        if name_size == 0 or archive[name_end - 1] != 0:
            raise RuntimeError(f"bad newc name at offset {offset}")
        name = archive[name_start : name_end - 1].decode("utf-8")
        data_start = (name_end + 3) & ~3
        data_end = data_start + size
        if data_end > len(archive):
            raise RuntimeError(f"truncated newc entry {name}")
        if name == "TRAILER!!!":
            return files
        files[name] = archive[data_start:data_end]
        offset = (data_end + 3) & ~3
    raise RuntimeError("newc archive has no trailer")


def extract_modules(installer_initrd: Path) -> dict[str, bytes]:
    files = _newc_files(gzip.decompress(installer_initrd.read_bytes()))
    modules = {}
    for output_name, source_name in MODULE_PATHS.items():
        try:
            compressed = files[source_name]
        except KeyError as exc:
            raise RuntimeError(
                f"matching Debian initrd has no {source_name}"
            ) from exc
        modules[output_name] = lzma.decompress(compressed)
    return modules


def build_initramfs(
    server_path: Path = SERVER,
    modules: dict[str, bytes] | None = None,
    output: Path = INITRAMFS,
) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    archive = initramfs_with_modules(server_path.read_bytes(), modules or {})
    temporary = output.with_suffix(".tmp")
    try:
        with temporary.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
                compressed.write(archive)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def build(*, download: bool = True) -> dict[str, Path]:
    server = build_server()
    if download:
        kernel = fetch_kernel()
        opensbi = fetch_opensbi()
        debian_initrd = fetch_debian_initrd()
    else:
        kernel = KERNEL
        opensbi = OPENSBI
        debian_initrd = DEBIAN_INITRD
    for path in (kernel, opensbi, debian_initrd):
        if not path.exists():
            raise FileNotFoundError(f"pinned baseline input is not cached at {path}")
    initramfs = build_initramfs(server, extract_modules(debian_initrd))
    return {
        "kernel": kernel,
        "opensbi": opensbi,
        "debian_initrd": debian_initrd,
        "server": server,
        "initramfs": initramfs,
    }


def build_tuned() -> dict[str, Path]:
    """Build the tuned arm's PID 1 and initramfs from cached pinned inputs.

    Nothing is downloaded and none of the M2 baseline's outputs is touched.
    The archive holds the tuned server at the same `/server` path, so the
    kernel command line's `rdinit=` is the same for both arms.
    """
    for path in (KERNEL, OPENSBI, DEBIAN_INITRD):
        if not path.exists():
            raise FileNotFoundError(f"pinned baseline input is not cached at {path}")
    server = build_server("server_tuned.c", TUNED_SERVER)
    initramfs = build_initramfs(
        server, extract_modules(DEBIAN_INITRD), TUNED_INITRAMFS
    )
    return {
        "kernel": KERNEL,
        "opensbi": OPENSBI,
        "debian_initrd": DEBIAN_INITRD,
        "server": server,
        "initramfs": initramfs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="refuse to download the pinned kernel",
    )
    parser.add_argument(
        "--tuned",
        action="store_true",
        help="also build the tuned arm's server and initramfs",
    )
    args = parser.parse_args(argv)
    paths = build(download=not args.offline)
    for name, path in paths.items():
        print(f"{name:9} {path.relative_to(REPO)} sha256:{sha256(path)}")
    if args.tuned:
        for name, path in build_tuned().items():
            if name in ("server", "initramfs"):
                print(
                    f"tuned {name:9} {path.relative_to(REPO)} sha256:{sha256(path)}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
