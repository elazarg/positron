"""SIGKILL between replacement of file blocks and publication of the manifest."""
from contextlib import closing
import json
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
import signal
import stat

from harness.worlds.unix.files import BLOCK, Tree
from harness.worlds.unix.home import Home


def writer(root, ready):
    tree = Tree(b"fixture")
    with closing(Home(root, create=True)) as store:
        store.db.execute("PRAGMA cache_size=5")
        name = tree.create(tree.home, "before", stat.S_IFREG | 0o600)
        name.write(0, b"a" * (32*BLOCK))
        store.save(tree)
        tree.rename((tree.home, "before"), (tree.home, "after"), 0)
        name.write(0, b"b" * (32*BLOCK))

        def stop_at_manifest(sql):
            if sql.startswith("INSERT OR REPLACE INTO state"):
                ready.set()
                signal.pause()

        store.db.set_trace_callback(stop_at_manifest)
        store.save(tree)


def trial():
    context = get_context("fork")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        ready = context.Event()
        child = context.Process(target=writer, args=(root, ready))
        child.start()
        try:
            if not ready.wait(8):
                raise TimeoutError("Writer did not reach the manifest")
            journal = (root/"home.sqlite-journal").stat().st_size
            if journal <= BLOCK:
                raise RuntimeError("No substantial rollback journal")
        finally:
            child.kill()
            child.join()
        if child.exitcode != -signal.SIGKILL:
            raise RuntimeError("Writer did not end at the requested interruption")
        tree = Tree(b"fixture")
        with closing(Home(root)) as store:
            store.restore(tree)
            if (store.revision != 1 or list(tree.home.children) != ["before"]
                    or tree.home.children["before"].read(0, 32*BLOCK) != b"a"*(32*BLOCK)):
                raise ValueError("Uncommitted file or name survived the interruption")
            return dict(revision=store.revision, data_bytes=32*BLOCK, journal_bytes=journal)


if __name__ == "__main__":
    print(json.dumps([trial() for _ in range(10)], indent=2))
