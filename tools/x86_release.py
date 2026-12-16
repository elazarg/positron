"""Create a local release key, export its public modulus, or sign the verified touch build."""

import argparse
import os
import tempfile
from pathlib import Path

from harness.x86_touch import key_path, release
from tools import live_x86


def publish(path, data):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Unsafe destination")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new = Path(tmp) / path.name
        with new.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if new.read_bytes() != data:
            raise OSError("Release readback differs")
        os.replace(new, path)
    if path.read_bytes() != data:
        raise OSError("Release destination differs")


def export(root, *, provision=False):
    """Only an explicitly mounted, already prepared POSITRON volume."""
    if not root.is_mount() or not (root / "EFI/POSITRON/AUDIO.KEY").is_file():
        raise ValueError("Expected a mounted, paired POSITRON stick")
    key = key_path()
    target = root / "EFI/POSITRON/UPDATE.PUB"
    if provision:
        if target.exists():
            raise ValueError("An update key is already present")
        if not key.exists():
            live_x86.generate(key)
        publish(target, live_x86.public(key))
        return
    if target.read_bytes() != live_x86.public(key):
        raise ValueError("Different release authority")
    publish(root / "POSITRON.LIV", release(key))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume", type=Path)
    parser.add_argument("--provision", action="store_true")
    args = parser.parse_args()
    export(args.volume, provision=args.provision)
