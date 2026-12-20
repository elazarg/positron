"""Observe the real Linux store and optionally cut the link during publication."""

from hashlib import sha256

from bench.x86_ble import check
from harness.worlds.native.linux import Folder


class ObservedFolder(Folder):
    def __init__(self, path, *, trace=None):
        super().__init__(path)
        self.puts = []
        self.reads = []
        self.disconnect = None
        self.cut = False
        self._writing = None
        self.trace = trace

    def put(self, revision, data):
        self.puts.append(revision)
        if self.trace is not None:
            self.trace.append(["put", revision, sha256(data).hexdigest()])
        self._writing = self.filename(revision)
        try:
            super().put(revision, data)
        finally:
            self._writing = None

    def _sync_directory(self):
        # Only the numbered revision, never the availability probe. Stop
        # between linking it and syncing the directory. Always finish sync.
        try:
            if self._writing and self.disconnect and not self.cut:
                check((self.path / self._writing).is_file(), "Early cut")
                if self.trace is not None:
                    self.trace.append(["linked", self._writing])
                self.disconnect()
                self.cut = True
        finally:
            super()._sync_directory()
            if self._writing and self.trace is not None:
                self.trace.append(["directory synced", self._writing])

    def read(self, revision):
        self.reads.append(revision)
        data = super().read(revision)
        if self.trace is not None:
            self.trace.append(["read", revision, sha256(data).hexdigest()])
        return data
