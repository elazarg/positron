"""Switch from an installed pointer lab to the separately provisioned observer."""

import argparse
import json
import os
import secrets
import stat
from pathlib import Path

from bench.input_lab import volume
from bench.input_lab.wire import check
from tools import build_x86

from . import build


def default_key():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "positron" / "input-observer.key"


def controller_key(path, *, create=False):
    if path.is_symlink():
        raise ValueError("Use a private regular file")
    path = path.resolve()
    check(
        not path.is_relative_to(build_x86.ROOT),
        "Keep controller keys outside the checkout",
    )
    if create and not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(16))
            f.flush()
            os.fsync(f.fileno())
        volume.sync(path.parent)
    info = path.stat()
    check(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
        and info.st_size == 16,
        "Expected a private 16-byte observer key",
    )
    key = path.read_bytes()
    check(len(key) == 16 and any(key), "Invalid observer key")
    return key


def verified(root, backup, expected):
    seal = json.loads((backup / volume.SEAL).read_text())
    check(
        volume.volume_id(root) == seal["volume"] and "pending" not in seal,
        "Incomplete update or wrong volume",
    )
    old = volume.paths(backup, private=True)
    check(
        set(old) == volume.PAIR
        and volume.summary({k: p.read_bytes() for k, p in old.items()})
        == seal["original"],
        "Backup changed",
    )
    paths = volume.paths(root)
    check(set(paths) == set(expected) == volume.ASSISTED, "Unexpected files")
    actual = {k: volume.media.readback(p) for k, p in paths.items()}
    check(
        actual == expected and seal["study"] == volume.summary(actual),
        "Readback or record differs",
    )
    del actual[volume.TRACE_KEY]
    return actual


def deploy(root, backup, key_file, public, *, update):
    root = root.resolve(strict=True)
    backup = backup.resolve(strict=True)
    check(
        not key_file.resolve().is_relative_to(root)
        and not key_file.resolve().is_relative_to(backup),
        "Keep controller keys outside the volume and backup",
    )
    check(set(public) == volume.STUDY, "Unexpected public files")
    if backup.stat().st_mode & 0o077:
        raise ValueError("Backup directory is not private")
    key = controller_key(key_file, create=update)
    expected = {**public, volume.TRACE_KEY: key}
    if update:
        volume.switch(root, backup, expected, update=True)
    return verified(root, backup, expected)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("operation", choices=("update", "check"))
    ap.add_argument("mount", type=Path)
    ap.add_argument("backup", type=Path)
    ap.add_argument("--key-file", type=Path, default=default_key())
    ap.add_argument("--firmware", type=Path, default=build.FIRMWARE)
    args = ap.parse_args()
    os.umask(0o077)
    files, manifest = build.bundle(args.firmware)
    deploy(
        args.mount, args.backup, args.key_file, files, update=args.operation == "update"
    )
    print("Read back both public files and the separate observer key.")
    print("Observer SHA-256", manifest["observer"]["sha256"])


if __name__ == "__main__":
    main()
