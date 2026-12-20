"""Local Windows revision storage for a dedicated, trusted directory."""

import os
import platform
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from harness.workspace import Offer


def host():
    return f"Windows {platform.machine()}  /  {os.cpu_count()} logical CPUs"


class Folder:
    def __init__(self, path: Path):
        path.mkdir(parents=True, exist_ok=True)
        self.path = path.resolve(strict=True)
        self.identity = self.path.stat()

    def close(self):
        self.identity = None

    def directory(self):
        if self.identity is None or not os.path.samestat(
            self.identity, self.path.stat()
        ):
            raise OSError("Revision folder closed or replaced")
        return self.path

    def revision_path(self, revision):
        return self.directory() / f"positron-{revision:08d}.txt"

    def read(self, revision):
        path = self.revision_path(revision)
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError("Expected a regular revision file")
        return path.read_bytes()

    def put(self, revision, data):
        tmp = None
        try:
            with NamedTemporaryFile(
                dir=self.directory(), prefix=".px-", delete=False
            ) as f:
                tmp = Path(f.name)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            # On Windows rename refuses an existing destination.
            tmp.rename(self.revision_path(revision))
        except BaseException:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
            raise

    def probe(self):
        root = self.directory()
        head = 0
        for path in root.glob("positron-????????.txt"):
            number = path.stem[9:]
            if number.isascii() and number.isdigit():
                head = max(head, int(number))
        try:
            with NamedTemporaryFile(dir=root, prefix=".px-") as f:
                f.write(b"check")
                f.flush()
                os.fsync(f.fileno())
        except OSError as exc:
            return Offer(
                head, None, 0, f"Write probe failed ({exc.strerror})", reopen=True
            )
        return Offer(
            head,
            None,
            99999999 - head,
            "Wrote and synced a temporary file",
            reopen=True,
        )
