"""Reversibly switch an existing paired, removable POSITRON FAT volume.

Keep the private backup outside the checkout. Never copy its contents
into the kit or the guest. No partition table, filesystem or boot entry
is created here.
"""

import argparse
import json
import os
import stat
import subprocess
from pathlib import Path

from tools import build_x86, portable, x86_media
from tools import touch_media as media

from . import build

BOOT = x86_media.PATH
PAIR = {
    BOOT,
    portable.MOUSE,
    portable.NATIVE,
    "POSBOOT.UPD",
    "SHA256SUMS",
    "START-HERE.TXT",
    *(
        f"EFI/POSITRON/{suffix}"
        for suffix in (
            "AUDIO.KEY",
            "UPDATE.PUB",
            "START.PIX",
            "RESCUE.BIN",
            "BT0.SFI",
            "BT0.DDC",
            "BT16.SFI",
            "BT16.DDC",
            "BTAX.SFI",
            "BTAX.DDC",
        )
    ),
}
STUDY = {BOOT, portable.MOUSE}
TRACE_KEY = "EFI/BOOT/TRACE.KEY"
ASSISTED = STUDY | {TRACE_KEY}
DEVELOPMENT = PAIR | {TRACE_KEY}
SEAL = ".input-lab.json"
NEXT = SEAL + ".next"


def paths(root, *, private=False):
    result = {}
    for p in root.rglob("*"):
        name = p.relative_to(root)
        if (
            name.parts[0] == "System Volume Information"
            or private
            and str(name) in {SEAL, NEXT}
        ):
            continue
        if p.is_symlink():
            raise ValueError("Unexpected link")
        if p.is_dir():
            continue
        key = name.as_posix().upper()
        if (
            not p.is_file()
            or key in result
            or key not in (PAIR if private else PAIR | {TRACE_KEY})
        ):
            raise ValueError("Unrecognized volume contents")
        result[key] = p
    return result


def read_study(root, expected):
    files = paths(root)
    if set(files) != STUDY or set(expected) != STUDY:
        raise ValueError("Expected only the two study boot files")
    actual = {k: media.readback(p) for k, p in files.items()}
    if actual != expected:
        raise ValueError("Study files differ from this build")
    return actual


def volume_id(root):
    if media.mounted(root):
        raise ValueError("Read-only mount")
    uuid = subprocess.check_output(
        ["findmnt", "-nro", "UUID", "--mountpoint", root], text=True
    ).strip()
    if not uuid:
        raise ValueError("Missing FAT identifier")
    return uuid


def sync(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def summary(files):
    return {k: build.digest(v) for k, v in files.items()}


def save(root, backup, ident, study):
    installed = paths(root)
    if set(installed) != PAIR:
        raise ValueError("Expected the complete paired portable kit")
    original = {key: media.readback(p) for key, p in installed.items()}
    if not backup.exists():
        backup.mkdir(mode=0o700, parents=True)
        for k, p in installed.items():
            dest = backup / p.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as f:
                f.write(original[k])
                f.flush()
                os.fsync(f.fileno())
            sync(dest.parent)
    if backup.stat().st_mode & 0o077 or (backup / SEAL).exists():
        raise ValueError("Use a new private backup directory")
    if {k: p.read_bytes() for k, p in paths(backup, private=True).items()} != original:
        raise ValueError("Private backup differs")
    with (backup / SEAL).open("x") as f:
        json.dump(
            {"volume": ident, "original": summary(original), "study": summary(study)}, f
        )
        f.flush()
        os.fsync(f.fileno())
    sync(backup)
    sync(backup.parent)


def reseal(backup, seal):
    # This Linux controller writes only in the private backup. A power
    # cut can leave a partial NEXT. Only SEAL is authoritative until rename.
    import fcntl

    directory = os.open(backup, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = backup / NEXT
        try:
            old = pending.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(old.st_mode) or old.st_nlink != 1:
                raise ValueError("Unexpected temporary inventory")
            pending.unlink()
        with pending.open("x") as f:
            json.dump(seal, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, backup / SEAL)
        os.fsync(directory)
    finally:
        os.close(directory)


def switch(root, backup, study=None, *, update=False, mouse=None):
    if backup.is_relative_to(root) or backup.is_relative_to(build_x86.ROOT):
        raise ValueError("Keep the private backup off the USB and outside the checkout")
    ident = volume_id(root)
    if update and study is None:
        raise ValueError("Missing update")
    if study is not None:
        if set(study) not in (STUDY, ASSISTED, DEVELOPMENT):
            raise ValueError("Unexpected study kit")
        if TRACE_KEY in study and not (
            update and len(study[TRACE_KEY]) == 16 and any(study[TRACE_KEY])
        ):
            raise ValueError("Expected a provisioned observer update")
        if not update:
            save(root, backup, ident, study)
    seal = json.loads((backup / SEAL).read_text())
    private = paths(backup, private=True)
    old = {k: p.read_bytes() for k, p in private.items()}
    if set(old) != PAIR or summary(old) != seal["original"] or seal["volume"] != ident:
        raise ValueError("Backup or volume changed")
    if study is not None and set(study) == DEVELOPMENT:
        allowed = {BOOT, TRACE_KEY, "SHA256SUMS", "START-HERE.TXT"}
        if mouse is not None and study[portable.MOUSE] == mouse:
            allowed.add(portable.MOUSE)
        if not update or any(study[k] != old[k] for k in PAIR - allowed):
            raise ValueError(
                "Development entry must preserve the paired drivers and slots"
            )
    if (
        study is not None
        and TRACE_KEY in study
        and study[TRACE_KEY] == old["EFI/POSITRON/AUDIO.KEY"]
    ):
        raise ValueError("Use a separate observer key")
    # Permit restoration following a partial switch, but never silently
    # replace files added or edited after the study was installed.
    current = paths(root)
    installed = {k: build.digest(media.readback(p)) for k, p in current.items()}
    for k, digest in installed.items():
        if digest not in (
            seal["original"].get(k),
            seal["study"].get(k),
            seal.get("pending", {}).get(k),
        ):
            raise ValueError("Unrecognized change on volume")
    if update:
        if (
            set(current) not in (STUDY, ASSISTED)
            or installed != seal["study"]
            or "pending" in seal
        ):
            raise ValueError("Expected the previous complete study. Restore first.")
        seal["pending"] = summary(study)
        reseal(backup, seal)
    wanted = old if study is None else study

    def check():
        if volume_id(root) != ident:
            raise ValueError("Volume changed")

    def write(k):
        check()
        p = root / (k if k == TRACE_KEY else private[k].relative_to(backup))
        p.parent.mkdir(exist_ok=True, parents=True)
        media.replace(p, wanted[k])
        sync(p.parent)
        if media.readback(p) != wanted[k]:
            raise ValueError("Readback differs")

    for k in sorted(set(wanted) - {BOOT}):
        write(k)
    write(BOOT)
    for k in sorted(set(current) - set(wanted)):
        check()
        current[k].unlink()
        sync(current[k].parent)
    if study is not None and set(study) != DEVELOPMENT:
        check()
        support = root / "EFI/POSITRON"
        if support.exists():
            support.rmdir()
            sync(support.parent)
    sync(root)
    check()
    if {k: media.readback(p) for k, p in paths(root).items()} != wanted:
        raise ValueError("Incomplete switch")
    if update:
        seal["study"] = seal.pop("pending")
        reseal(backup, seal)
    elif study is None:
        # A restored stick no longer contains the development entry, even
        # when the one-use slot was never consumed.
        seal.pop("pending", None)
        seal["study"] = seal["original"]
        reseal(backup, seal)
    print("Verified", len(wanted), "POSITRON files.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("operation", choices=("install", "update", "restore"))
    ap.add_argument("mount", type=Path)
    ap.add_argument("backup", type=Path)
    args = ap.parse_args()
    os.umask(0o077)
    study = build.assemble(build.snapshot())[0] if args.operation != "restore" else None
    switch(
        args.mount.resolve(strict=True),
        args.backup.resolve(),
        study,
        update=args.operation == "update",
    )


if __name__ == "__main__":
    main()
