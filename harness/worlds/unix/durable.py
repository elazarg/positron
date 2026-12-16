"""Durable owner worlds. A machine can have many separately graded boots."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing, contextmanager

from harness.contract import encode
from harness.history import parse
from . import access
from harness.transcript.writer import read_transcript
from .files import Tree
from .home import DATABASE, Home
from .identity import IMAGE_HASH

STAGING = "creating-"  # A directory holding an unpublished database.


@contextmanager
def private(directory, *, exclusive=False):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("A durable world needs a private directory owned by the launcher")
        if exclusive:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("A supervisor already owns this world") from None
        yield
    finally:
        os.close(fd)


def read_db(directory):
    return sqlite3.connect((directory / DATABASE).resolve().as_uri()+"?mode=ro", uri=True)


def settings(db):
    profile = parse(db.execute("SELECT profile FROM machine WHERE id=1").fetchone()[0])
    if (profile["format"] != 1 or not access.identifier(profile["machine"])
            or profile["image"] != IMAGE_HASH or profile["harts"] not in (2, 3)
            or not 1 <= profile["budget_ms"] <= 300_000):
        raise ValueError("Unsupported durable world configuration")
    access.check_contract(profile["contract"])
    return profile


def new_profile(db, args):
    profile = dict(format=1, image=IMAGE_HASH, contract=args.contract,
                   budget_ms=args.access_ms, harts=args.harts, machine=secrets.token_hex(16))
    with db:
        db.execute("CREATE TABLE machine(id INTEGER PRIMARY KEY, profile TEXT NOT NULL)")
        db.execute("INSERT INTO machine VALUES(1,?)", (encode(profile),))
        db.execute("""CREATE TABLE boots(
            epoch INTEGER PRIMARY KEY, world TEXT UNIQUE, initial_revision INTEGER,
            initial_digest TEXT, final_revision INTEGER, final_digest TEXT, outcome INTEGER)""")


def claim(directory):
    """Take a new work directory, or one whose creation stopped before publication."""
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        return
    except FileExistsError:
        pass
    with private(directory, exclusive=True):
        names = [entry.name for entry in directory.iterdir()]
        if DATABASE in names:
            raise ValueError("This directory already holds a durable world. Use --recover")
        if any(not name.startswith(STAGING) for name in names):
            raise ValueError("A new durable world needs an unused directory")
        # Nothing was published, so nothing here was ever a guest's home.
        for name in names:
            shutil.rmtree(directory / name)


def create(directory, args):
    """Publish a complete database or none.

    It holds the machine profile and revision 1, the empty home. Every boot,
    including the first, restores a committed home. A launch that fails at any
    later point therefore leaves a world that --recover accepts.
    """
    stage = Path(tempfile.mkdtemp(prefix=STAGING, dir=directory))
    try:
        with closing(Home(stage, create=True)) as home:
            new_profile(home.db, args)
            home.save(Tree(b""))
        # A link never replaces an existing home, whoever else was launched here.
        os.link(stage / DATABASE, directory / DATABASE)
        fd = os.open(directory, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def boot_dir(directory, epoch):
    if type(epoch) is not int or epoch < 1:
        raise ValueError("Invalid boot number")
    return directory / f"boot-{epoch:06d}"


def locate(directory, pin):
    current = directory / "current.json"
    if not current.exists():
        if pin is not None:
            raise ValueError("No published machine identity")
        return directory
    with private(directory):
        descriptor = parse(current.read_text())
        if pin is not None and descriptor["machine"] != pin:
            raise ValueError("Unexpected machine identity")
        boot = boot_dir(directory, descriptor["epoch"])
        if descriptor["world"] != parse((boot / "owner.json").read_text())["world"]:
            raise ValueError("Wrong boot descriptor")
        return boot


class Boot:
    def __init__(self, root, home, profile):
        self.root, self.home, self.profile = root, home, profile
        self.world = secrets.token_hex(16)
        with home.db:
            self.epoch = home.db.execute("INSERT INTO boots(world) VALUES(?)",
                                         (self.world,)).lastrowid
        self.directory = boot_dir(root, self.epoch)
        self.directory.mkdir(mode=0o700)

    def mount(self, provider):
        # Creation committed revision 1. No boot ever starts from an unsaved home.
        self.home.restore(provider.tree)
        preceding = self.home.db.execute(
            "SELECT final_revision,final_digest FROM boots WHERE epoch<? "
            "AND initial_revision IS NOT NULL ORDER BY epoch DESC LIMIT 1", (self.epoch,)).fetchone()
        if preceding is None and "source" in self.profile:
            source = self.profile["source"]
            preceding = (source["revision"], source["digest"])
        if preceding and preceding[0] is not None and preceding != (self.home.revision, self.home.digest):
            raise ValueError("The committed home disagrees with its predecessor")
        with self.home.db:
            self.home.db.execute("UPDATE boots SET initial_revision=?,initial_digest=? WHERE epoch=?",
                                 (self.home.revision, self.home.digest, self.epoch))
        provider.home_store = self.home
        provider.reserve_hart = max(provider.harts)
        provider.log.note("Home mounted", **self.state())

    def state(self):
        return dict(machine=self.profile["machine"], epoch=self.epoch, world=self.world,
                    revision=self.home.revision, digest=self.home.digest)

    def publish(self):
        tmp = self.root / "current.tmp"
        tmp.write_text(encode(dict(machine=self.profile["machine"], epoch=self.epoch,
                                   world=self.world, supervisor=os.getpid()))+"\n")
        tmp.replace(self.root / "current.json")

    def finish(self, status):
        with self.home.db:
            self.home.db.execute("UPDATE boots SET final_revision=?,final_digest=?,outcome=? WHERE epoch=?",
                                 (self.home.revision, self.home.digest, status, self.epoch))


def run(args, directory, binary, session):
    with ExitStack() as stack:
        stack.enter_context(private(directory, exclusive=True))
        if not args.recover:
            create(directory, args)
        home = stack.enter_context(closing(Home(directory)))
        profile = settings(home.db)
        if args.expect_machine is not None and args.expect_machine != profile["machine"]:
            raise ValueError("Unexpected machine identity")
        args.harts = profile["harts"]
        args.access_ms = profile["budget_ms"]
        args.contract = profile["contract"]
        args.owner = True
        boot = Boot(directory, home, profile)
        status = session(args, boot.directory, binary, boot=boot)
        boot.finish(status)
        return status


def backup(directory, destination):
    """Create an independently recoverable branch without copying machine RAM or sessions."""
    with private(directory), closing(read_db(directory)) as source:
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        with tempfile.TemporaryDirectory(dir=destination) as stage:
            tmp = Path(stage) / DATABASE
            tmp.touch(mode=0o600)
            with closing(sqlite3.connect(tmp)) as db:
                source.backup(db)
                profile = settings(db)
                revision, digest = db.execute("SELECT revision,digest FROM state WHERE id=1").fetchone()
                profile["source"] = dict(machine=profile["machine"], revision=revision, digest=digest)
                profile["machine"] = secrets.token_hex(16)
                with db:
                    db.execute("DELETE FROM boots")
                    db.execute("UPDATE machine SET profile=? WHERE id=1", (encode(profile),))
                db.execute("VACUUM")
            inspect(Path(stage))
            tmp.replace(destination / DATABASE)
        return dict(machine=profile["machine"], source=profile["source"])


def watch(args, directory):
    """Retry abnormal process death only. An assessment failure must remain visible."""
    if args.recover:
        command = ["--recover", str(directory)]
        if args.expect_machine:
            command += ["--expect-machine", args.expect_machine]
    else:
        command = ["--durable", "--contract", str(args.contract_path), "--workdir", str(directory),
                   "--harts", str(args.harts), "--access-ms", str(args.access_ms)]
    for attempt in range(4):
        status = subprocess.call([sys.executable, "-m", "harness.worlds.unix", *command])
        if status >= 0 or attempt == 3:
            return status if status >= 0 else 128-status
        if not (directory / "current.json").exists():
            print("Supervisor lost before first publication.", file=sys.stderr)
            return 128-status
        current = parse((directory / "current.json").read_text())
        print(f"Supervisor lost (signal {-status}). Recovering committed home.", file=sys.stderr, flush=True)
        command = ["--recover", str(directory), "--expect-machine", current["machine"]]


def inspect(directory):
    """Read a consistent snapshot and verify completed boots without running guest code."""
    with closing(Home(directory, readonly=True)) as home, home.db as db:
        db.execute("BEGIN")
        profile = settings(db)
        home.restore(Tree(b""))
        boots = []
        source = profile.get("source")
        previous = (source["revision"], source["digest"]) if source else None
        for epoch, world, start, before, end, after, status in db.execute("SELECT * FROM boots ORDER BY epoch"):
            boot = boot_dir(directory, epoch)
            outcome = "unclosed"
            if epoch != len(boots)+1 or not access.identifier(world):
                raise ValueError("Missing or malformed boot")
            if start is not None:
                if previous and (start, before) != previous:
                    raise ValueError("Discontinuity between home revisions")
                previous = None
            if status is not None:
                result = access.verify(boot, profile["contract"])
                session = parse((boot / "session.json").read_text())
                expected = dict(machine=profile["machine"], epoch=epoch, world=world,
                                revision=end, digest=after)
                notes = read_transcript(str(boot/"transcript.jsonl"), tolerant=False)
                mounts = [r.args for r in notes if r.dir == "note" and r.args.get("text") == "Home mounted"]
                mount = dict(expected, text="Home mounted", revision=start, digest=before)
                if (mounts != [mount] or start > end or session["home"] != expected
                        or session["exit_status"] != status
                        or parse((boot / "owner.json").read_text())["world"] != world):
                    raise ValueError("Wrong boot or final home")
                outcome = result["status"]
                previous = (end, after)
            boots.append(dict(epoch=epoch, world=world, start=start, end=end, access=outcome))
        if previous and previous != (home.revision, home.digest):
            raise ValueError("Home differs from its last receipt")
        return dict(machine=profile["machine"], source=source, revision=home.revision,
                    digest=home.digest, boots=boots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read durable machine identity and boot outcomes")
    parser.add_argument("directory", type=Path)
    try:
        print(json.dumps(inspect(parser.parse_args().directory), indent=2))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
