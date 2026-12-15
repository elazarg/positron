"""Link a DOS publication to later EXEC attempts and independent observations."""
import argparse
import fcntl
import hashlib
import json
import ntpath
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from .media import SOURCE, fat, mtools


def digest(data):
    return hashlib.sha256(data).hexdigest()


def append(path, event):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as out:
        print(json.dumps(event, separators=(",", ":")), file=out)


def manifest(drive):
    path = drive / ".supervision.json"
    return json.loads(path.read_text()) if path.exists() else {}


def remember(drive, name, revision, **fields):
    from .assist import write_atomic
    programs = manifest(drive)
    programs[name] = dict(revision=revision, **fields)
    write_atomic(drive / ".supervision.json", json.dumps(programs).encode())


def checker_path(folder, key):
    # A disk entry may select a digest. It can never supply executable Python.
    if key and len(key) == 64 and all(c in "0123456789abcdef" for c in key):
        for path in [folder / (key + ".py"), *SOURCE.glob("*_check.py")]:
            if path.is_file() and digest(path.read_bytes()) == key:
                return path


class Tracker:
    def __init__(self, folder, log, drive):
        self.folder, self.log, self.drive = folder, log, drive
        self.session = folder.parent if drive else folder
        self.programs = manifest(drive) if drive else {}
        self.worker = self.active = self.reading = None
        self.contracts = {}
        self.rehearsal = False
        self.launch = 0
        self.receipts = self.session / "interventions.jsonl"
        self.events = self.session / "watch.jsonl"
        self.cursor = 0
        self.discard()

    def note(self, request, event, **fields):
        # Filenames, predictions and checker details stay out of the public trace.
        entry = dict(request=request, event=event, time=time.time(), **fields)
        append(self.receipts, entry)
        state = {k: v for k, v in entry.items() if k in {
            "request", "revision", "launch", "size", "elapsed_ms", "role", "failures", "samples", "status",
            "site", "polls", "player_matches", "target_matches", "step", "lower", "higher",
            "player", "target", "matches", "disagreements", "narrow", "phase",
            "generation", "rule", "calls", "confirmed", "changed", "probes", "evaluations", "max_us", "assessment", "scope"}}
        self.log.note("DOS " + event, source="controller", state=state)

    def discard(self):
        self.file = self.closed = None
        self.plan = {}

    def sent(self, reply):
        kind = reply[2:3]
        body = reply[6:6+int.from_bytes(reply[4:6], "little")]
        if kind == b"F":
            self.file = body.rstrip(b"\0").decode("ascii")
            self.sha, self.size = hashlib.sha256(), 0
        elif kind == b"B":
            self.sha.update(body)
            self.size += len(body)
        elif kind == b"C":
            self.closed, self.file = self.file, None

    def acknowledge(self, request):
        # DOS requests another packet only after close succeeded. E cancels
        # the in-flight record. Already closed files survive a later error.
        if self.closed:
            name, self.closed = self.closed, None
            revision = self.sha.hexdigest()
            fields = dict(size=self.size, **self.plan)
            self.note(request, "file accepted", path=name, revision=revision, **fields)
            if name.endswith((".COM", ".EXE")):
                self.programs[name] = dict(revision=revision, **fields)
                if self.drive:
                    remember(self.drive, name, revision, **fields)

    def lookup(self, name):
        self.reading = None
        info = self.programs.get(name)
        if info and info["size"] <= 64 * 1024:
            self.reading = name, info, hashlib.sha256()
            return True
        return False

    def executable(self, request, data):
        if not self.reading:
            return
        name, info, sha = self.reading
        if data[3:4] == b"B":
            sha.update(data[6:6+int.from_bytes(data[4:6], "little")])
            return
        self.reading = None
        if data[3:4] != b"Z" or sha.hexdigest() != info["revision"]:
            self.note(request, "revision mismatch", path=name, revision=info["revision"])
            return
        self.launch += 1
        self.active = dict(request=request, launch=self.launch, **info)
        self.note(event="EXEC requested", path=name, **self.active)

    def start(self):
        if not self.active:
            return
        key = self.active.get("checker")
        checker = checker_path(self.folder, key)
        if checker is None:
            self.note(event="observer unavailable" if key else "no observer assigned", **self.active)
            return
        extra = []
        if key in self.contracts:
            from .assist import write_atomic
            spec = self.session / (key + ".contract.json")
            write_atomic(spec, json.dumps(self.contracts[key]).encode())
            extra = ["--contract", str(spec), "--scope", "rehearsal" if self.rehearsal else "live"]
        try:
            self.worker = subprocess.Popen([
                sys.executable, "-m", "harness.worlds.dos.watch", str(self.session),
                str(self.active["request"]), self.active["revision"], str(checker),
                "--launch", str(self.launch), "--checker-sha", key, *extra],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        except OSError:
            self.note(event="observer unavailable", **self.active)

    def poll(self):
        if not self.worker:
            return
        ended = self.worker.poll() is not None
        if self.events.exists():
            with self.events.open("rb") as stream:
                stream.seek(self.cursor)
                for line in stream:
                    if not line.endswith(b"\n"):
                        break
                    self.cursor += len(line)
                    item = json.loads(line)
                    if item.get("launch") == self.launch:
                        result = item["result"]
                        label = "active" if result["status"] == "observing" else result["status"]
                        self.note(event="observer " + label, **self.active,
                                  samples=item["samples"], failures=item["failures"], result=result,
                                  last_failure=item["last_failure"], **item.get("grade", {}))
        if ended:
            if self.worker.returncode:
                self.note(event="observer unavailable", **self.active)
            self.worker = None

    def stop(self):
        if self.worker:
            self.poll()
            if self.worker:
                self.worker.terminate()
                try:
                    self.worker.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    self.worker.kill()
                    self.worker.wait()
                self.worker = None
        if self.active:
            latest = self.session / "watch.json"
            if latest.exists():
                info = json.loads(latest.read_text())
                if info.get("launch") == self.launch:
                    from .assist import write_atomic
                    info.update(ended=time.time())
                    write_atomic(latest, json.dumps(info).encode())
                    self.note(event="observation ended", **self.active, samples=info["samples"],
                              failures=info["failures"], result=info["result"], last_failure=info["last_failure"], **info.get("grade", {}))
            self.active = None
        self.reading = None


def main():
    parser = argparse.ArgumentParser(description="Register an existing small DOS binary while the PC is stopped")
    parser.add_argument("drive", type=Path)
    parser.add_argument("program")
    parser.add_argument("--watch", required=True, type=Path)
    parser.add_argument("--expect", required=True)
    args = parser.parse_args()
    from .assist import short_path
    name = short_path(args.program)
    key = digest(args.watch.read_bytes())
    if not name.endswith((".COM", ".EXE")) or not any(
            digest(p.read_bytes()) == key for p in SOURCE.glob("*_check.py")):
        parser.error("Choose a COM or EXE and a trusted worlds/dos/*_check.py")
    mtools()
    with (args.drive / ".lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = Path(tmp) / "copy"
        fat(args.drive / "C.IMG", "mcopy", "::/" + name.replace("\\", "/"), path)
        if path.stat().st_size > 65536:
            parser.error("Only executables up to 64 KiB support automatic observation")
        code = path.read_bytes()
        remember(args.drive, ntpath.join("C:\\", name), digest(code), size=len(code),
                 checker=key, expect=args.expect, role="operator")
        print(digest(code))


if __name__ == "__main__":
    main()
