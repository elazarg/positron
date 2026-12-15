"""Crash boundaries, inode continuity and isolated recovery capacity."""
from contextlib import closing
import errno
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import unittest

from bench import durable as trial
from harness.worlds.unix import durable
from harness.worlds.unix.files import BLOCK, Tree
from harness.worlds.unix.home import Home, digest
from harness.worlds.unix.machine import GATE, RELAY, ROOT

REGULAR = stat.S_IFREG | 0o640


class HomeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tree = Tree(b"fixture")
        self.home = self.tree.home
        self.store = Home(self.root, create=True)
        self.addCleanup(self.store.close)
        self.store.save(self.tree)

    def restore(self):
        tree = Tree(b"fixture")
        with closing(Home(self.root, readonly=True)) as store:
            store.restore(tree)
        return tree

    def test_writes_cross_boundaries_and_zero_fill_holes(self):
        node = self.tree.create(self.home, "file", REGULAR)
        expected = b"a"*(BLOCK+7)
        node.write(0, expected)
        self.store.save(self.tree)
        node.write(BLOCK-1, b"abc")
        node.write(3*BLOCK+77, b"tail")
        expected = (expected[:BLOCK-1]+b"abc"+expected[BLOCK+2:]).ljust(3*BLOCK+77, b"\0")+b"tail"
        self.store.save(self.tree)
        restored = self.restore().home.children["file"]
        self.assertEqual(restored.read(0, len(expected)), expected)
        self.assertEqual((restored.mode, restored.ino, restored.modified), (node.mode, node.ino, node.modified))
        self.assertTrue(restored.spilled)

    def test_truncate_shrink_and_reextend(self):
        node = self.tree.create(self.home, "x", REGULAR)
        node.write(0, b"x"*(3*BLOCK))
        self.store.save(self.tree)
        node.truncate(BLOCK+1)
        self.store.save(self.tree)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM blocks").fetchone()[0], 2)
        node.truncate(2*BLOCK)
        self.store.save(self.tree)
        self.assertEqual(self.restore().home.children["x"].read(BLOCK, BLOCK), b"x"+bytes(BLOCK-1))

    def test_rename_unlink_and_mode_survive_without_reopening_an_unlinked_file(self):
        old = self.tree.create(self.home, "old", REGULAR)
        old.write(0, b"removed")
        new = self.tree.create(self.home, "new", REGULAR)
        new.write(0, b"present")
        self.store.save(self.tree)
        self.tree.rename((self.home, "new"), (self.home, "old"), 0)
        new.mode = stat.S_IFREG | 0o700
        self.store.save(self.tree)
        old.write(0, b"ghost")
        self.store.save(self.tree)
        root = self.restore().home
        self.assertEqual(list(root.children), ["old"])
        self.assertEqual(root.children["old"].read(0, 8), b"present")
        self.assertEqual(root.children["old"].mode, new.mode)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM blocks").fetchone()[0], 1)

    def test_bytes_links_and_ephemeral_names(self):
        name = os.fsdecode(b"\xff")
        sub = self.tree.create(self.home, "sub", stat.S_IFDIR | 0o755)
        node = self.tree.create(sub, name, REGULAR)
        node.write(0, b"value")
        tmp = self.tree.resolve(self.home, "/tmp")
        self.tree.link(node, (self.home, "alias"))
        self.tree.link(node, (tmp, "reference"))
        moved = self.tree.create(tmp, "move", REGULAR)
        self.tree.rename((tmp, "move"), (self.home, "kept"), 0)
        generated = self.tree.add("/tmp/system", REGULAR, owner=1000)
        for action in (lambda: self.tree.link(generated, (tmp, "extra")),
                       lambda: self.tree.rename((tmp, "system"), (self.home, "kept"), 0)):
            with self.assertRaises(OSError) as caught:
                action()
            self.assertEqual(caught.exception.errno, errno.EXDEV)
        self.assertIs(tmp.children["system"], generated)
        self.tree.create(self.home, "symlink", stat.S_IFLNK | 0o777, target="sub/"+name)
        self.store.save(self.tree)
        new = self.restore()
        alias = new.home.children["alias"]
        self.assertIs(new.resolve(new.home, "symlink"), alias)
        self.assertEqual(alias.links, 2)
        new.link(alias, (new.home, "restored"))
        self.assertEqual(new.home.children["kept"].ino, moved.ino)
        self.assertEqual(new.home.children["sub"].path(), "/home/guest/sub")
        self.assertNotIn("reference", new.resolve(new.home, "/tmp").children)
        self.assertGreater(new.node(REGULAR).ino, alias.ino)

    def test_transaction_failure_preserves_old_contents_and_namespace(self):
        node = self.tree.create(self.home, "before", REGULAR)
        node.write(0, b"old")
        self.store.save(self.tree)
        revision = self.store.revision
        node.write(0, b"new")
        self.tree.rename((self.home,"before"), (self.home,"after"), 0)
        self.store.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON state
                                 BEGIN SELECT RAISE(ABORT, 'injected storage error'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.save(self.tree)
        self.assertEqual(self.store.revision, revision)
        self.assertEqual(self.restore().home.children["before"].read(0, 3), b"old")
        self.store.db.execute("DROP TRIGGER fail")
        self.store.save(self.tree)
        self.assertEqual(self.restore().home.children["after"].read(0, 3), b"new")

    def test_uncommitted_state_is_invisible_and_unchanged_state_does_not_advance(self):
        self.store.save(self.tree)
        self.assertEqual(self.store.revision, 1)
        self.tree.create(self.home, "private", REGULAR)
        self.assertFalse(self.restore().home.children)

    def test_malformed_namespace_and_manifest_digest_rejected(self):
        self.tree.create(self.home, "item", REGULAR)
        self.store.save(self.tree)
        raw, = self.store.db.execute("SELECT manifest FROM state").fetchone()
        entries = json.loads(raw)
        entries[0]["children"][0][0] = b"../escape".hex()
        changed = json.dumps(entries, sort_keys=True, separators=(",",":"))
        for key in (digest(raw.encode()), digest(changed.encode())):
            with self.store.db:
                self.store.db.execute("UPDATE state SET manifest=?,digest=?", (changed,key))
            with self.assertRaises(ValueError):
                self.restore()

    def test_corrupt_or_missing_block_rejected(self):
        self.tree.create(self.home, "file", REGULAR).write(0, b"test")
        self.store.save(self.tree)
        for sql in ("UPDATE blocks SET data=x'62616421'", "DELETE FROM blocks"):
            with self.store.db:
                self.store.db.execute(sql)
            with self.assertRaisesRegex(ValueError, "file block"):
                self.restore()

    def test_one_writer_and_private_permissions(self):
        with durable.private(self.root, exclusive=True):
            with self.assertRaises(ValueError), durable.private(self.root, exclusive=True):
                self.fail("Acquired the same world twice")
        self.root.chmod(0o755)
        with self.assertRaises(ValueError), durable.private(self.root):
            self.fail("Public directory accepted")


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists() and RELAY.exists() and shutil.which("qemu-system-riscv64")
                     and (ROOT / "build/cache/busybox-riscv64").exists(), "cache the Unix world first")
class LiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/"trial"

    def test_crash_mid_command_reserve_and_independent_copy(self):
        trial.run(self.root)
        result = trial.verify(self.root)
        self.assertGreater(result["latest_revision"], result["recovered_revision"])
        self.assertNotEqual(result["interrupted"], result["recovered"])
        self.assertEqual(result["ordinary_tasks"], 19)

    def test_clean_reopen_and_stale_identity(self):
        first = trial.start("--durable", "--workdir", str(self.root), "--harts", "2")
        self.addCleanup(trial.cleanup, first)
        initial = trial.wait_for(self.root, first, 1)
        trial.command("--attach", str(self.root), "--command",
                      "echo hello > text && chmod 600 text && "
                      "! ln /etc/hostname system && ! ln /dev/null device && "
                      "! ln /proc/self /tmp/indirect && cp /etc/hostname copy")
        trial.command("--stop", str(self.root))
        self.assertEqual(first.wait(timeout=10), 0)
        trial.command("--recover",str(self.root),"--expect-machine","0"*32,status=125)
        second = trial.start("--recover",str(self.root),"--expect-machine",initial["machine"])
        self.addCleanup(trial.cleanup, second)
        current = trial.wait_for(self.root, second, 2)
        self.assertEqual(initial["machine"], current["machine"])
        self.assertNotEqual(initial["world"], current["world"])
        self.assertEqual(trial.command("--rescue", str(self.root), "--command",
                                       "cat text copy"), ["hello", "positron"])
        trial.command("--stop", str(self.root))
        self.assertEqual(second.wait(timeout=10), 0)
        info = durable.inspect(self.root)
        self.assertEqual([b["access"] for b in info["boots"]], ["met", "met"])
        self.assertEqual(info["boots"][0]["end"], info["boots"][1]["start"])

    def test_corrupt_store_cannot_start_a_fresh_empty_home(self):
        first = trial.start("--durable", "--workdir", str(self.root))
        self.addCleanup(trial.cleanup, first)
        initial = trial.wait_for(self.root, first, 1)
        trial.command("--attach",str(self.root),"--command","echo state > test")
        trial.command("--stop",str(self.root))
        self.assertEqual(first.wait(timeout=10), 0)
        with closing(sqlite3.connect(self.root/"home.sqlite")) as db, db:
            db.execute("DELETE FROM blocks")
        backup = self.root.parent / "invalid"
        trial.command("--backup", str(self.root), "--workdir", str(backup), status=2)
        self.assertFalse((backup / "home.sqlite").exists())
        trial.command("--recover",str(self.root),status=125)
        self.assertEqual(json.loads((self.root/"current.json").read_text()),initial)
        with self.assertRaises(ValueError):
            durable.inspect(self.root)
