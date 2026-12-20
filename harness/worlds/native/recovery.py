"""A single opt-in Linux folder request. Keep the private selection until readback."""

import os
import secrets
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from harness.keep import Keep
from harness.workspace import Offer, Snapshot, Workspace

from .linux import Folder

MARKER = ".positron-folder-id"


@dataclass(frozen=True)
class Record:
    folder: str
    data: bytes
    slot: int = 0
    stopped: bool = False


class Journal:
    """One private row and one live owner. The directory can be elsewhere."""

    def __init__(self, path: Path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_mode & 0o077
                or info.st_uid != os.getuid()
            ):
                raise ValueError("Choose an owner-only recovery file")
        # The native editor serializes UI and background operations. The
        # exclusive connection also excludes a second process until close.
        self.db = sqlite3.connect(path, timeout=0, check_same_thread=False)
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA locking_mode=EXCLUSIVE")
            self.db.execute("BEGIN EXCLUSIVE")
            tables = {
                name
                for (name,) in self.db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if tables and tables != {"queued_copy_v1"}:
                raise ValueError("Choose a dedicated POSITRON recovery file")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS queued_copy_v1 ("
                "id INTEGER PRIMARY KEY CHECK (id=1), folder TEXT NOT NULL, "
                "payload BLOB NOT NULL, slot INTEGER NOT NULL CHECK(slot BETWEEN 0 AND 99999999), "
                "stopped INTEGER NOT NULL CHECK(stopped IN (0,1)))"
            )
            row = self.db.execute(
                "SELECT folder,payload,slot,stopped FROM queued_copy_v1 WHERE id=1"
            ).fetchone()
            self.db.commit()
            self.current = Record(*row) if row else None
            if row and (not isinstance(row[1], bytes) or not isinstance(row[2], int)):
                raise ValueError("Unreadable recovery record")
        except BaseException:
            self.db.close()
            raise

    @property
    def review(self):
        return bool(self.current and self.current.stopped and not self.current.slot)

    def dismiss(self):
        if not self.review:
            raise ValueError("No completed check awaits review")
        self.set(None)

    def set(self, record: Record | None):
        try:
            with self.db:
                if record is None:
                    self.db.execute("DELETE FROM queued_copy_v1")
                else:
                    self.db.execute(
                        "INSERT OR REPLACE INTO queued_copy_v1 VALUES (1,?,?,?,?)",
                        (record.folder, record.data, record.slot, record.stopped),
                    )
        except sqlite3.Error as exc:
            raise OSError("Could not commit the recovery record") from exc
        self.current = record

    def close(self):
        self.db.close()


def identity(folder, *, create=False):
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
    return f"{info.st_dev}:{info.st_ino}:{token.hex()}"


class Destination:
    """Reopen the selected provider only after matching its identity."""

    def __init__(self, path: Path, record: Record | None):
        self.path = path.absolute()
        self.expected = record.folder if record else None
        self.bound = None
        if not record:
            self.bound = Folder(self.path)
            try:
                self.expected = identity(self.bound, create=True)
            except BaseException:
                self.close()
                raise

    def _get(self):
        if self.bound is None:
            candidate = Folder(self.path, create=False)
            try:
                if identity(candidate) != self.expected:
                    raise ValueError("Different revision folder")
            except BaseException:
                candidate.close()
                raise
            self.bound = candidate
        if (
            not os.path.samestat(os.fstat(self.bound.fd), self.path.stat())
            or identity(self.bound) != self.expected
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


class RecoveringWorkspace(Workspace):
    """Persist only Keep for the pinned folder. Ordinary Save stays immediate."""

    def __init__(self, folder: Path, journal: Path):
        super().__init__()
        try:
            self.journal = Journal(journal)
        except sqlite3.Error as exc:
            raise ValueError("Recovery file is busy or unreadable") from exc
        try:
            prior = self.journal.current
            self.destination = Destination(folder, prior)
            self.attach("folder", self.destination)
            self.restored = prior.data if prior else None
            if prior:
                if not prior.stopped:
                    _Request(self, prior.data, ("folder",), reopen=True)
                if prior.slot:
                    self.hold(
                        Snapshot("folder", prior.slot, prior.data),
                        owner=self.deferred,
                        reopen=True,
                    )
        except BaseException:
            self.close()
            raise

    def queue(self, data):
        if self.pending or self.deferred:
            raise ValueError("Another save is in progress")
        self.journal.set(Record(self.destination.expected, bytes(data)))
        return _Request(self, data, ("folder",), reopen=True)

    def hold(self, item, *, owner=None, reopen=False):
        if isinstance(owner, _Request) and owner is self.deferred and not self.pending:
            record = self.journal.current
            if (
                item.source != "folder"
                or item.data != record.data
                or (record.slot and record.slot != item.revision)
            ):
                raise ValueError("The selected copy changed")
            if not record.slot:
                self.journal.set(Record(record.folder, record.data, item.revision))
        super().hold(item, owner=owner, reopen=reopen)

    def reconcile(self, *, owner=None):
        record = self.journal.current
        if not (self.pending and record and record.slot):
            return super().reconcile(owner=owner)
        attempted = self.pending

        def settle(verified):
            # A definite absence or conflict ends automation. Retain the
            # selected bytes for review until the user chooses another copy.
            try:
                self.journal.set(
                    None
                    if verified
                    else Record(record.folder, record.data, stopped=True)
                )
            except OSError:
                self.pending = attempted
                raise

        try:
            result = super().reconcile(owner=owner)
        except ValueError:
            if self.pending is None:
                settle(False)
            raise
        settle(result is not None)
        return result

    def detach(self, name):
        if name == "folder":
            raise ValueError("This recovery session belongs to the selected folder")
        super().detach(name)

    def close(self):
        try:
            # Shutdown is distinct from a user cancelling the selected copy.
            if isinstance(self.deferred, _Request):
                self.deferred = None
            super().close()
        finally:
            self.journal.close()


class _Request(Keep):
    def advance(self):
        result = super().advance()
        folder = self.workspace.offers.get("folder")
        if self.active and folder and not folder.reopen:
            self.reason = "Waiting for the original folder"
        return result

    def _verified(self, snapshot):
        # An existing matching head can satisfy Keep without an issued write.
        if self.workspace.journal.current is not None:
            self.workspace.journal.set(None)
        super()._verified(snapshot)

    def cancel(self):
        if self.active:
            journal = self.workspace.journal
            r = journal.current
            journal.set(Record(r.folder, r.data, r.slot, True) if r.slot else None)
        super().cancel()
