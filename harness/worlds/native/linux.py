"""Linux bindings for the native workspace. No guest dependencies at import."""

import os
import secrets
import stat
from pathlib import Path

from harness.workspace import Offer


class Folder:
    """Anchor the store to the directory we opened, including across renames."""

    def __init__(self, path: Path, *, create=True):
        if create:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = path.absolute()
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)

    def close(self):
        os.close(self.fd)

    @staticmethod
    def filename(number):
        return f"positron-{number:08d}.txt"

    def read(self, revision):
        fd = os.open(
            self.filename(revision),
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=self.fd,
        )
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Expected a regular revision file")
            return f.read()

    def _publish(self, name, data, *, temporary=False):
        # Publish only complete files. Concurrent writers cannot replace a revision.
        tmp = ".px-" + secrets.token_hex(12)
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.link(tmp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
            if temporary:
                os.unlink(name, dir_fd=self.fd)
        finally:
            os.unlink(tmp, dir_fd=self.fd)
            # Commit the final directory state. A sync before the unlinks can
            # bring both temporary names back on the next mount after a crash.
            self._sync_directory()

    def _sync_directory(self):
        os.fsync(self.fd)

    def put(self, revision, data):
        self._publish(self.filename(revision), data)

    def probe(self):
        head = 0
        try:
            reopen = os.path.samestat(os.fstat(self.fd), self.path.stat())
        except OSError:
            reopen = False
        for name in os.listdir(self.fd):
            if name.startswith("positron-") and name.endswith(".txt"):
                number = name[9:-4]
                if number.isascii() and number.isdigit() and len(number) == 8:
                    head = max(head, int(number))
        probe = ".px-check-" + secrets.token_hex(12)
        try:
            self._publish(probe, b"check", temporary=True)
        except OSError as exc:
            return Offer(
                head, None, 0, f"Write probe failed ({exc.strerror})", reopen=reopen
            )
        return Offer(
            head,
            None,
            99999999 - head,
            "Created, synced and linked a temporary file",
            reopen=reopen,
        )


def host():
    """Describe execution available to this process, including CPU affinity."""
    return f"Linux {os.uname().machine}  /  {len(os.sched_getaffinity(0))} logical CPUs"
