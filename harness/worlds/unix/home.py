"""A durable guest home. Guest names remain bytes in a virtual namespace."""
from __future__ import annotations

import hashlib
import itertools
import os
from pathlib import Path
import sqlite3
import stat
import weakref

from harness.contract import encode
from harness.history import parse
from .files import BLOCK, MAX_FILE, VOLUME_SIZE, Node

DATABASE = "home.sqlite"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def walk(home):
    """Visit each inode once. Preserve directory order and hard links."""
    pending = [home]
    seen = set()
    for node in pending:
        if node.ino not in seen:
            seen.add(node.ino)
            pending.extend(node.children.values())
            yield node


def description(node, hashes):
    return dict(ino=node.ino, mode=node.mode, owner=node.owner, modified=node.modified,
                target=os.fsencode(node.target).hex(), size=node.size, hashes=hashes,
                children=[[os.fsencode(name).hex(), child.ino] for name, child in node.children.items()])


class Home:
    """Commit namespace and dirty file blocks together before returning a syscall."""

    def __init__(self, directory: Path, *, create=False, readonly=False):
        path = directory / DATABASE
        if create:
            path.touch(mode=0o600, exist_ok=False)
        mode = "ro" if readonly else "rw"
        self.db = sqlite3.connect(path.resolve().as_uri()+"?mode="+mode, uri=True)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA trusted_schema=OFF")
        if create:
            self.db.executescript("""
                CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER,
                                   manifest TEXT, digest TEXT);
                CREATE TABLE blocks(ino INTEGER, number INTEGER, data BLOB,
                                    PRIMARY KEY(ino, number)) WITHOUT ROWID;
            """)
        self.index = {}
        self.revision = 0
        self.digest = None

    def close(self):
        self.db.close()

    def save(self, tree):
        nodes, changed = [], []
        for node in walk(tree.home):
            old = self.index.get(node.ino, [])
            count = (node.size+BLOCK-1)//BLOCK if stat.S_ISREG(node.mode) else 0
            hashes = old[:count]
            dirty = node.dirty or ()
            for i in range(count):
                if i < len(old) and i not in dirty:
                    continue
                data = node.read(i*BLOCK, min(BLOCK, node.size-i*BLOCK))
                value = digest(data)
                if i == len(hashes):
                    hashes.append(value)
                elif hashes[i] == value:
                    continue
                else:
                    hashes[i] = value
                changed.append((node.ino, i, data))
            nodes.append(description(node, hashes))
        manifest = encode(nodes)
        value = digest(manifest.encode())
        if value != self.digest:
            index = {n["ino"]: n["hashes"] for n in nodes}
            with self.db:
                for ino, old in self.index.items():
                    count = len(index.get(ino, ()))
                    if len(old) > count:
                        self.db.execute("DELETE FROM blocks WHERE ino=? AND number>=?", (ino, count))
                self.db.executemany("INSERT OR REPLACE INTO blocks VALUES(?,?,?)", changed)
                self.db.execute("INSERT OR REPLACE INTO state VALUES(1,?,?,?)",
                                (self.revision+1, manifest, value))
            self.digest, self.index = value, index
            self.revision += 1
        for node in walk(tree.home):
            node.dirty = None
        tree.changed = False
        tree.tracking = True

    def restore(self, tree):
        """Reject incomplete, disconnected or inconsistent graphs before publishing a boot."""
        record = self.db.execute("SELECT revision,manifest,digest FROM state WHERE id=1").fetchone()
        if not record or digest(record[1].encode()) != record[2]:
            raise ValueError("Missing or corrupt guest home manifest")
        revision, raw, value = record
        entries = parse(raw)
        if (not isinstance(entries, list) or not entries or entries[0]["ino"] != tree.home.ino
                or type(revision) is not int or revision < 1):
            raise ValueError("Invalid home root or revision")
        objects = {}
        total = 0
        for entry in entries:
            ino, mode, size = entry["ino"], entry["mode"], entry["size"]
            if (type(ino) is not int or not 0 < ino < 2**63 or ino in objects
                    or type(mode) is not int or mode < 0 or mode & ~0o177777
                    or entry["owner"] != 1000 or type(size) is not int or not 0 <= size <= MAX_FILE
                    or not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode))):
                raise ValueError("Invalid guest inode")
            target = os.fsdecode(bytes.fromhex(entry["target"]))
            if bool(target) != stat.S_ISLNK(mode) or "\0" in target:
                raise ValueError("Invalid symbolic link")
            if ino == tree.home.ino:
                if not stat.S_ISDIR(mode):
                    raise ValueError("Home must be a directory")
                node = tree.home
                node.mode = mode
            else:
                if ino in tree.nodes:
                    raise ValueError("Guest inode collides with the initial world")
                node = Node(ino, mode, 1000, weakref.proxy(tree), target=target)
                tree.nodes[ino] = node
                node.links = 0
            hashes = entry["hashes"]
            if stat.S_ISREG(mode):
                total += size
                if total > VOLUME_SIZE or len(hashes) != (size+BLOCK-1)//BLOCK:
                    raise ValueError("Invalid file length")
                for i, expected in enumerate(hashes):
                    row = self.db.execute("SELECT data FROM blocks WHERE ino=? AND number=?", (ino, i)).fetchone()
                    if (not row or len(row[0]) != min(BLOCK, size-i*BLOCK)
                            or digest(row[0]) != expected):
                        raise ValueError("Missing or corrupt guest file block")
                    node.write(i*BLOCK, row[0])
            elif hashes:
                raise ValueError("Unexpected file data")
            node.modified = entry["modified"]
            objects[ino] = node
            self.index[ino] = hashes
        for entry in entries:
            parent = objects[entry["ino"]]
            for raw_name, ino in entry["children"]:
                name = os.fsdecode(bytes.fromhex(raw_name))
                child = objects.get(ino)
                if (not parent.directory() or not child or name in ("", ".", "..") or "/" in name
                        or "\0" in name or len(os.fsencode(name)) > 255 or name in parent.children
                        or child.directory() and child.links):
                    raise ValueError("Invalid guest directory entry")
                if child.directory():
                    child.parent = parent
                child.links += 1
                parent.children[name] = child
        reconstructed = [description(node, self.index[node.ino]) for node in walk(tree.home)]
        if encode(reconstructed) != raw:
            raise ValueError("Guest home cannot be reconstructed exactly")
        tree.ids = itertools.count(max(tree.nodes)+1)
        tree.tracking = True
        self.revision, self.digest = revision, value
