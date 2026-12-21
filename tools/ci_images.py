"""Rebuild the x86 CI images twice and compare the manifest, loader and disk bytes."""

import tempfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from tools import build_x86, portable


def build_twice(name, flags):
    original = build_x86.build(**flags)
    media = build_x86.verified_image(**flags)
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(build_x86, "OUTPUT", Path(tmp)),
    ):
        rebuilt = build_x86.build(**flags)
        comparison = build_x86.verified_image(**flags)
    if original != rebuilt or media != comparison:
        raise ValueError(f"{name} builds differ")
    return sha256(media).hexdigest()


if __name__ == "__main__":
    first = portable.distribution()
    if first != portable.distribution():
        raise ValueError("Portable builds differ")
    print("portable", first[-1]["media"]["image_sha256"], flush=True)
    del first
    for mode in ("uefi", "link", "ble", "touch"):
        print(
            mode, build_twice(mode, {} if mode == "uefi" else {mode: True}), flush=True
        )
