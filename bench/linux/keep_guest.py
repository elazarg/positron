"""One disposable Linux boot. PID 1 stops immediately at the requested cut."""

import json
import os
import signal
import sqlite3
import sys
from pathlib import Path

from harness.worlds.native.folders import MARKER
from harness.worlds.native.linux import Folder
from harness.worlds.native.recovery import RecoveringWorkspace

ROOT = Path("/state")
FOLDER = ROOT / "notes"
JOURNAL = ROOT / "keep.sqlite"
SELECTED = b"first selected copy\n"
OTHER = b"a different revision"
PREFIX = "POSITRON-KEEP "


def emit(**observation):
    # Send observations to the host without syncing the filesystem or
    # allowing any open database, store or context manager to close.
    observation["boot"] = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    observation["kernel"] = os.uname().release
    observation["python"] = sys.version.split()[0]
    observation["sqlite"] = sqlite3.sqlite_version
    observation["inode"] = FOLDER.stat().st_ino
    observation["device"] = FOLDER.stat().st_dev
    observation["fsid"] = os.statvfs(FOLDER).f_fsid
    print(PREFIX + json.dumps(observation, sort_keys=True), flush=True)
    while True:
        signal.pause()


def prepare(w, cut):
    request = w.queue(SELECTED)
    if cut == "cancelled":
        request.cancel()
    if cut in ("waiting", "cancelled", "moved", "substitute"):
        emit(cut=cut, recorded=w.journal.current is not None)
    publish = w.destination.put

    def put(slot, data):
        if cut == "conflict":
            writer = Folder(FOLDER)
            writer.put(slot, OTHER)
            writer.close()
        if cut in ("issued", "conflict"):
            emit(cut=cut, issued=slot)
        publish(slot, data)
        if cut == "published":
            emit(cut=cut, issued=slot)

    w.destination.put = put
    request.advance()
    if cut != "verified" or request.status != "verified":
        raise ValueError("Did not reach the selected interruption")
    emit(cut=cut, recorded=w.journal.current is not None)


def resume(w):
    puts, reads = [], []
    publish, read = w.destination.put, w.destination.read

    def put(slot, data):
        puts.append(slot)
        return publish(slot, data)

    def get(slot):
        reads.append(slot)
        return read(slot)

    w.destination.put, w.destination.read = put, get
    job = w.deferred
    attempted = w.pending.revision if w.pending else None
    if job:
        job.advance()
    files = sorted(FOLDER.glob("positron-*.txt"))
    if files and files != [FOLDER / Folder.filename(1)]:
        raise ValueError("Unexpected revision number")
    versions = []
    for path in files:
        data = path.read_bytes()
        versions.append(
            "selected" if data == SELECTED else "other" if data == OTHER else "invalid"
        )
    leftover = list(FOLDER.glob(".px-*"))
    emit(
        restored=w.restored == SELECTED,
        attempted=attempted,
        puts=puts,
        reads=reads,
        result=job.status if job else "idle",
        versions=versions,
        review=w.journal.review,
        active=bool(w.deferred or w.pending),
        staging=len(leftover),
        selected_links=sum(
            path.read_bytes() == SELECTED and any(path.samefile(f) for f in files)
            for path in leftover
        ),
    )


def main():
    if os.getpid() != 1 or not ROOT.is_mount():
        raise RuntimeError("Run through the disposable Linux guest")
    # The workload runs as an ordinary user, with only the guest disk writable.
    if ROOT.stat().st_uid == 0:
        os.chown(ROOT, 1000, 1000)
        os.chmod(ROOT, 0o700)
        os.sync()
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)
    phase, cut = sys.argv[1:]
    journal = JOURNAL
    if cut == "substitute" and phase in ("prepare", "substitute"):
        FOLDER.mkdir()
    if phase == "substitute":
        # Same path, device number, directory inode and copied marker.
        # The journal stays on the original filesystem at its new mount.
        original = Path("/original")
        (FOLDER / MARKER).write_bytes((original / "notes" / MARKER).read_bytes())
        journal = original / JOURNAL.name
    workspace = RecoveringWorkspace(FOLDER, journal)
    if phase == "prepare":
        prepare(workspace, cut)
    else:
        resume(workspace)


if __name__ == "__main__":
    main()
