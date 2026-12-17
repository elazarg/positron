"""The same save goal with changing resources and a live optional guest."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.workspace import Offer, Workspace
from harness.worlds.native import Folder, attach

ROOT = Path(__file__).resolve().parents[1]


class Memory:
    def __init__(self):
        self.rows = []
        self.closed = self.offline = self.interrupt = False

    def probe(self):
        if self.offline:
            raise OSError("offline")
        return Offer(len(self.rows), 5, 2 - len(self.rows), "two slots")

    def put(self, n, data):
        assert n == len(self.rows) + 1
        self.rows.append(data)
        if self.interrupt:
            raise TimeoutError("lost confirmation")

    def read(self, n):
        return self.rows[n - 1]

    def close(self):
        self.closed = True


class Native(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.world = Workspace()
        self.addCleanup(self.world.close)
        self.small = Memory()

    def test_fit_refresh_full_and_detach(self):
        w = self.world
        self.assertIsNone(w.plan(1).target)
        with self.assertRaises(ValueError):
            w.save(b"x")
        attach(w, "folder", self.root)
        w.attach("second", self.small)
        self.assertEqual(w.save(b"five!").source, "second")
        self.assertEqual(w.save("€€".encode()).source, "folder")
        self.assertEqual(w.save(b"short").source, "second")
        self.assertEqual(w.save(b"next").source, "folder")
        self.assertEqual(w.load("folder", 1).data, "€€".encode())
        self.assertEqual(w.save(b"next").revision, 2)
        w.detach("second")
        self.assertTrue(self.small.closed)
        w.detach("folder")
        self.assertIsNone(w.plan(1).target)

    def test_preview_does_not_authorize_a_different_destination(self):
        attach(self.world, "folder", self.root)
        self.world.attach("remote", self.small)
        self.small.offline = True
        with self.assertRaisesRegex(ValueError, "Destination changed"):
            self.world.save(b"note", expected="remote")
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.world.plan(4).target, "folder")
        self.small.offline = False
        self.world.refresh()
        self.assertEqual(self.world.plan(4).target, "remote")

    def test_lost_reply_then_reconcile_no_second_write(self):
        w = self.world
        attach(w, "folder", self.root)
        w.attach("other", self.small)
        self.small.interrupt = True
        with self.assertRaisesRegex(RuntimeError, "unverified"):
            w.save(b"hello")
        self.small.offline = True
        with self.assertRaises(OSError):
            w.reconcile()
        with self.assertRaises(ValueError):
            w.detach("other")
        with self.assertRaises(ValueError):
            w.save(b"longer")
        self.assertEqual(list(self.root.iterdir()), [])
        self.small.offline = False
        self.assertEqual(w.reconcile().data, b"hello")
        self.assertEqual(self.small.rows, [b"hello"])
        self.assertIsNone(w.pending)

    def test_wrong_readback_never_verifies(self):
        self.world.attach("other", self.small)
        with (
            patch.object(self.small, "read", return_value=b"wrong"),
            self.assertRaisesRegex(RuntimeError, "unverified"),
        ):
            self.world.save(b"hello")

    @unittest.skipUnless(os.name == "nt", "Windows rename semantics")
    def test_windows_folder_rejects_replacement_and_revision_collision(self):
        path = self.root / "note"
        store = Folder(path)
        self.addCleanup(store.close)
        store.put(1, b"one")
        with self.assertRaises(FileExistsError):
            store.put(1, b"two")
        self.assertEqual(store.read(1), b"one")
        self.assertEqual(len(list(path.iterdir())), 1)
        path.rename(self.root / "moved")
        path.mkdir()
        with self.assertRaises(OSError):
            store.put(2, b"two")
        self.assertFalse(list(path.iterdir()))

    @unittest.skipIf(os.name == "nt", "Linux directory descriptors")
    def test_folder_is_anchored_and_never_replaces_an_existing_revision(self):
        path = self.root / "note"
        store = Folder(path)
        self.addCleanup(store.close)
        moved = self.root / "moved"
        path.rename(moved)
        path.mkdir()
        store.put(1, b"one")
        with self.assertRaises(FileExistsError):
            store.put(1, b"two")
        self.assertEqual(store.read(1), b"one")
        self.assertEqual(list(path.iterdir()), [])
        self.assertEqual(len(list(moved.iterdir())), 1)
        (moved / store.filename(2)).symlink_to(moved / store.filename(1))
        with self.assertRaises(OSError):
            store.read(2)

    def test_fresh_process_without_emulator(self):
        def run(*commands):
            return subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "positron"),
                    "world",
                    "native",
                    "--folder",
                    "my notes",
                    "--terminal",
                ],
                cwd=self.root,
                input="\n".join(commands),
                capture_output=True,
                encoding="utf-8",
                check=True,
                timeout=10,
                env={**os.environ, "PATH": "/usr/bin:/bin", "PYTHONUTF8": "1"},
            )

        run("set Hello", "append κόσμος", "save")
        self.assertIn("Hello\nκόσμος", run("open folder", "show").stdout)

    @unittest.skipUnless(
        os.getenv("POSITRON_NO_QEMU") != "1"
        and shutil.which("qemu-system-riscv64")
        and (ROOT / "build/workloads/record-store.elf").is_file(),
        "requires the built record service and QEMU",
    )
    def test_guest_and_folder_same_operator(self):
        w = self.world
        attach(w, "folder", self.root / "notes")
        image = self.root / "note.img"
        attach(w, "vm", image)
        self.assertEqual(w.save(b"v" * 1024).source, "vm")
        self.assertEqual(w.save(b"f" * 1025).source, "folder")
        w.detach("vm")
        attach(w, "vm", image)
        self.assertEqual(w.load("vm").data, b"v" * 1024)
