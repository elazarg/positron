"""Check the copy independently of the service, after the editor has decided."""

import json
import os
import stat
import subprocess
import sys
from contextlib import ExitStack

NAME = "positron-00000001.txt"


def reopen(folder):
    """Keep the selected directory pinned here. The child opens it by name."""
    try:
        held = os.fstat(folder.fd)
        expected = json.dumps([str(folder.path), held.st_dev, held.st_ino])
        return (
            subprocess.check_output(
                [sys.executable, "-IS", __file__],
                input=expected.encode(),
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            == b"matched\n"
        )
    except (OSError, subprocess.SubprocessError):
        return False


def unchanged(before, after):
    return os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns


def matches(path, device, inode):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with ExitStack() as stack:
        directory = os.open(path, flags | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        selected = os.fstat(directory)
        if (selected.st_dev, selected.st_ino) != (device, inode):
            return False
        with os.scandir(directory) as entries:
            entry = next(entries, None)
            if entry is None or entry.name != NAME or next(entries, None) is not None:
                return False
        before = os.stat(NAME, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_size != 3:
            return False
        fd = os.open(NAME, flags, dir_fd=directory)
        stack.callback(os.close, fd)
        return (
            unchanged(before, os.fstat(fd))
            and os.read(fd, 4) == b"sun"
            and unchanged(
                before, os.stat(NAME, dir_fd=directory, follow_symlinks=False)
            )
            and unchanged(selected, os.stat(path, follow_symlinks=False))
        )


if __name__ == "__main__":
    if not matches(*json.load(sys.stdin)):
        raise SystemExit(1)
    print("matched")
