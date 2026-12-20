"""A Linux revision folder that can be identified after its owner exits."""

import os
import secrets
import stat
from pathlib import Path

from harness.workspace import Offer

from .linux import Folder

MARKER = ".positron-folder-id"


def identity(folder, *, create=False, across_boot=False):
    """Bind to the open directory and a public marker, never the display name."""
    info = os.fstat(folder.fd)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(MARKER, flags, dir_fd=folder.fd)
    except FileNotFoundError:
        if not create:
            raise
        try:
            folder._publish(MARKER, secrets.token_bytes(16))
        except FileExistsError:
            pass
        fd = os.open(MARKER, flags, dir_fd=folder.fd)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Invalid folder identifier")
        token = f.read(17)
        if len(token) != 16:
            raise ValueError("Invalid folder identifier")
    # Device numbers can be reassigned at boot. Keep the original spelling
    # for existing journals, the live notebook protocol and filesystems
    # that supply no filesystem ID.
    volume = str(info.st_dev)
    if across_boot:
        fsid = getattr(os.fstatvfs(folder.fd), "f_fsid", 0)
        if fsid:
            volume = f"fs:{fsid}"
    return f"{volume}:{info.st_ino}:{token.hex()}"


class Destination:
    """Reopen the selected provider only after matching its identity."""

    def __init__(
        self, path: Path, expected: str | None = None, *, create=True, across_boot=False
    ):
        self.path = path.absolute()
        self.expected = expected
        self.bound = None
        if expected is None:
            self.bound = Folder(self.path, create=create)
            try:
                self.expected = identity(
                    self.bound, create=create, across_boot=across_boot
                )
            except BaseException:
                self.close()
                raise
        self._across_boot = self.expected.startswith("fs:")

    def _get(self):
        if self.bound is None:
            candidate = Folder(self.path, create=False)
            try:
                if identity(candidate, across_boot=self._across_boot) != self.expected:
                    raise ValueError("Different revision folder")
            except BaseException:
                candidate.close()
                raise
            self.bound = candidate
        if (
            not os.path.samestat(os.fstat(self.bound.fd), self.path.stat())
            or identity(self.bound, across_boot=self._across_boot) != self.expected
        ):
            raise ValueError("Original revision folder unavailable")
        return self.bound

    def probe(self):
        try:
            return self._get().probe()
        except (OSError, ValueError):
            return Offer(0, None, 0, "Waiting for the original folder", reopen=False)

    def read(self, revision):
        return self._get().read(revision)

    def put(self, revision, data):
        self._get().put(revision, data)

    def close(self):
        if self.bound:
            self.bound.close()
            self.bound = None
