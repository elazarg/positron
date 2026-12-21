"""Prepare the existing paired kit for disposable trials, preserving its private backup."""

import argparse
import hmac
import json
import os
from pathlib import Path

from bench.input_lab import volume
from bench.input_lab.wire import check
from bench.input_radio.provision import controller_key, default_key
from harness import x86_ble
from tools import build_x86, touch_media
from tools.boot_cycle import build, drivers, release

from . import startup


def original(backup):
    check(
        not backup.is_relative_to(build_x86.ROOT) and not backup.stat().st_mode & 0o077,
        "Keep the private backup outside the checkout",
    )
    record = json.loads((backup / volume.SEAL).read_text())
    paths = volume.paths(backup, private=True)
    check(
        set(paths) == volume.PAIR
        and all(not p.stat().st_mode & 0o077 for p in paths.values()),
        "Expected the private paired installation",
    )
    old = {k: p.read_bytes() for k, p in paths.items()}
    check(volume.summary(old) == record["original"], "Backup changed")
    arena = old[build.UPDATE]
    seal = arena[:512]
    check(len(arena) == build.FILE_SIZE and seal == arena[-512:], "Invalid arena")
    drivers.confirmed(arena)
    public = drivers.contents(release.contents(seal), seal)
    check(
        {k.upper(): v for k, v in public.items()}
        == {k: old[k] for k in volume.PAIR - {touch_media.PRIVATE, build.UPDATE}},
        "Backup differs from the reviewed paired build",
    )
    check(
        hmac.compare_digest(
            old[touch_media.PRIVATE], x86_ble.private_key(x86_ble.audio_path())
        ),
        "Dashboard pairing changed",
    )
    return record, old, public


def prepared(backup):
    record, old, public = original(backup)
    public, manifest = startup.profile(public)
    trace = controller_key(default_key())
    check(
        not hmac.compare_digest(trace, old[touch_media.PRIVATE]),
        "Separate observer key required",
    )
    wanted = old | {k.upper(): v for k, v in public.items()} | {volume.TRACE_KEY: trace}
    return record, wanted, public, manifest


def consumed(original, active):
    """Accept exactly the reusable one-shot window with an empty record."""
    start = build.payload(0)
    return (
        len(active) == len(original) == build.FILE_SIZE
        and active[512:1024] == bytes(512)
        and active[:512] == original[:512]
        and active[1024:start] == original[1024:start]
        and active[start + build.WINDOW :] == original[start + build.WINDOW :]
    )


def run(root, backup, mode):
    root = root.resolve(strict=True)
    backup = backup.resolve(strict=True)
    check(not backup.is_relative_to(root), "Keep the backup on the controller")
    record, wanted, public, manifest = prepared(backup)
    check(
        "pending" not in record,
        "Unfinished switch. Restore from the backup before proceeding.",
    )
    identity = record["volume"]
    check(volume.volume_id(root) == identity, "Other volume")
    if mode in ("preview", "install"):
        previous = volume.paths(root)
        check(
            set(previous) == volume.ASSISTED
            and volume.summary(
                {k: touch_media.readback(p) for k, p in previous.items()}
            )
            == record["study"],
            "Unexpected previous study",
        )
        check(
            touch_media.readback(previous[volume.TRACE_KEY])
            == wanted[volume.TRACE_KEY],
            "Observer pairing changed",
        )
    if mode == "install":
        volume.switch(root, backup, wanted, update=True)
        record = json.loads((backup / volume.SEAL).read_text())
    paths = volume.paths(root)
    seen = {k: touch_media.readback(p) for k, p in paths.items()}
    if mode != "preview":
        check(set(seen) == volume.DEVELOPMENT, "Incomplete development installation")
        allowed = [volume.summary(wanted)]
        if mode in ("check", "restore") and consumed(
            wanted[build.UPDATE], seen[build.UPDATE]
        ):
            # An updated slot A is expected after a consumed trial. Never
            # drop a pending trial, a new confirmation or an unknown change.
            wanted[build.UPDATE] = seen[build.UPDATE]
            allowed.append(volume.summary(wanted))
        check(
            seen == wanted and record["study"] in allowed,
            "Development readback differs",
        )
        if mode == "restore":
            if record["study"] != allowed[-1]:
                record["study"] = allowed[-1]
                volume.reseal(backup, record)
            volume.switch(root, backup)
            return None
        public = {k: seen[k.upper()] for k in public}
    check(
        "pending" not in record and volume.volume_id(root) == identity,
        "Incomplete switch",
    )
    return public, wanted[build.UPDATE], manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preview", "install", "check", "restore"))
    parser.add_argument("mount", type=Path)
    parser.add_argument("backup", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    result = run(args.mount, args.backup, args.mode)
    if result:
        print("Development entry", result[2]["sha256"])


if __name__ == "__main__":
    main()
