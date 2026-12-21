"""Build or verify the managed dashboard on the existing dedicated SanDisk."""

import argparse
import json
import subprocess
from pathlib import Path

from tools import portable, touch_media
from tools.boot_cycle import build, drivers, release


def verify(root):
    """Recognize the dedicated stick before or after portable conversion."""
    touch_media.mounted(root)
    seal = release.current_seal(root)
    old = release.contents(seal)
    if touch_media.readback(root / touch_media.BOOT) == old[touch_media.BOOT]:
        return release.verify(root, old)
    touch_media.check((root / portable.NATIVE).is_file(), "Unknown boot entry")
    return drivers.verify_public(root, drivers.contents(old, seal))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--build", action="store_true")
    group.add_argument("--install", type=Path)
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.build:
        result = release.rebuild()
        release.prepare()
    else:
        root = (args.verify or args.install).resolve(strict=True)
        readonly = touch_media.mounted(root)
        if args.install:
            touch_media.check(not readonly, "Read-only volume")
            # A fresh controller checkout may have a different unused label.
            # Always verify the existing selector against the labels on disk.
            seal = (
                release.current_seal(root)
                if (root / build.UPDATE).exists()
                else release.prepare()
            )
            result = release.install(root, seal)
            subprocess.run(["sync", "-f", root], check=True)
        else:
            result = verify(root)
        result["read_only"] = readonly
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
