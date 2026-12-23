"""Apply one rehearsed portable upgrade to the enrolled development USB."""

import json
import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

from bench.input_lab import volume
from tools import portable, touch_media
from tools.boot_cycle import build
from tools.touch_media import check

# The pinned application moves last. No native package, slot or key is writable.
CHANGES = (portable.MOUSE, "START-HERE.TXT", "SHA256SUMS", volume.BOOT)


def consumed(original, active):
    """Only slot A's payload may differ after its one-use record clears."""
    start = build.payload(0)
    return (
        len(active) == len(original) == build.FILE_SIZE
        and active[512:1024] == bytes(512)
        and active[:512] == original[:512]
        and active[1024:start] == original[1024:start]
        and active[start + build.WINDOW :] == original[start + build.WINDOW :]
    )


def identify(root, plan):
    check(volume.volume_id(root) == plan["volume"], "Wrong FAT volume")
    source = subprocess.check_output(
        ["findmnt", "-nro", "SOURCE", "--mountpoint", root], text=True
    ).strip()
    check(Path(plan["device"]).samefile(source), "Wrong USB partition")


def inventory(root):
    paths = volume.paths(root)
    check(set(paths) == volume.DEVELOPMENT, "Expected a complete development USB")
    return paths, {k: touch_media.readback(p) for k, p in paths.items()}


def apply(root, plan, changes):
    backup = Path(plan["backup"])
    identify(root, plan)
    with (backup / volume.SEAL).open("rb") as seal:
        record = json.load(seal)
    original = {
        k: p.read_bytes() for k, p in volume.paths(backup, private=True).items()
    }
    target = plan["target"]
    check(
        record["volume"] == plan["volume"]
        and record["original"] == volume.summary(original)
        and record["study"] in (plan["previous"], target)
        and set(record["study"]) == set(target) == volume.DEVELOPMENT
        and set(changes) == set(CHANGES)
        and all(target[k] == v for k, v in volume.summary(changes).items())
        and record.get("pending", target) == target,
        "Backup or staged release changed",
    )
    paths, files = inventory(root)
    arena = files[build.UPDATE]
    check(
        arena == original[build.UPDATE] or consumed(original[build.UPDATE], arena),
        "Unexpected boot slots or a pending trial",
    )
    # The controller's installation record always identifies the original
    # slots. The consumed payload on the actual volume must remain byte exact.
    actual = volume.summary(files | {build.UPDATE: original[build.UPDATE]})
    for name, digest in actual.items():
        previous = record["study"][name]
        check(
            digest == previous or digest == record.get("pending", {}).get(name),
            f"Unexpected change to {name}",
        )
        check(name in changes or digest == target[name], f"Protected file {name}")
    if actual == target and "pending" not in record:
        return []
    wanted = files | changes
    replaced = [k for k in CHANGES if files[k] != wanted[k]]
    if "pending" not in record:
        record["pending"] = target
        volume.reseal(backup, record)
    for name in replaced:
        identify(root, plan)
        if name == volume.BOOT:
            check(
                inventory(root)[1] == wanted | {name: files[name]},
                "USB changed during copy",
            )
        touch_media.replace(paths[name], wanted[name])
        volume.sync(paths[name].parent)
        check(touch_media.readback(paths[name]) == wanted[name], "Readback differs")
    identify(root, plan)
    check(inventory(root)[1] == wanted, "Incomplete development update")
    record["study"] = record.pop("pending")
    volume.reseal(backup, record)
    return replaced


def main():
    import fcntl

    from gi.repository import Gio, GLib

    os.umask(0o077)
    package = Path(sys.argv[0])
    with ZipFile(package) as archive:
        plan = json.loads(archive.read("plan.json"))
        changes = {k: archive.read(k) for k in CHANGES}

    def mounted(monitor, mount):
        device = mount.get_volume()
        if not device or device.get_uuid() != plan["volume"]:
            return
        root = Path(mount.get_root().get_path())
        with (Path(plan["backup"]).parent / ".portable-refresh.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            names = apply(root, plan, changes)
        print(
            portable.VERSION,
            "verified",
            ", ".join(names) or "already current",
            flush=True,
        )

    monitor = Gio.VolumeMonitor.get()
    if "--once" not in sys.argv:
        monitor.connect("mount-added", mounted)
    for mount in monitor.get_mounts():
        mounted(monitor, mount)
    if "--once" not in sys.argv:
        GLib.MainLoop().run()


if __name__ == "__main__":
    main()
