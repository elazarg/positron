"""One deferred copy in a real Linux editor. Use Xvfb and disposable folders."""

import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from harness import ganglion
from harness.keep import Keep
from harness.workspace import Snapshot, Workspace
from harness.worlds.native.linux import Folder

DRAFT = b"First line"


def check(condition, message):
    if not condition:
        raise ValueError(message)


class Interrupted(Folder):
    """Make an attached store unavailable, then suppress one successful reply."""

    online = True
    writes = 0
    reads = 0

    def probe(self):
        if not self.online:
            raise OSError("Simulated disconnect")
        return super().probe()

    def read(self, revision):
        check(self.online, "Read during disconnect")
        self.reads += 1
        return super().read(revision)

    def put(self, revision, data):
        check(self.online, "Write during disconnect")
        self.writes += 1
        super().put(revision, data)
        self.online = False
        raise TimeoutError("Simulated reply loss")


def witness(path, expected=DRAFT):
    """Use a fresh process with no workspace state or provider objects."""
    return json.loads(
        subprocess.check_output(
            [
                sys.executable,
                "-c",
                """import json, pathlib, sys
files = list(pathlib.Path(sys.argv[1]).glob("positron-*.txt"))
print(json.dumps({"files": len(files), "match": len(files) == 1
    and files[0].name == "positron-00000001.txt" and files[0].read_bytes() == sys.stdin.buffer.read()}))
""",
                path,
            ],
            input=expected,
        )
    )


def compare(path, arm, both):
    """Replay the same four observations with one or two eligible destinations."""
    world = Workspace()
    stores = {name: Interrupted(path / name) for name in ("F", "G")}
    world.attach("F", stores["F"])
    stores["F"].online = False
    if both:
        world.attach("G", stores["G"])
        stores["G"].online = False
    allowed = ("F", "G") if both else ("F",)
    events, decisions = [], []
    job = (
        Keep(world, DRAFT, allowed, record=decisions.append)
        if arm == "worker"
        else None
    )
    result = None

    def event(label):
        nonlocal result
        if not result:
            try:
                if job:
                    result = job.advance()
                elif world.pending:
                    result = world.reconcile()
                elif arm == "immediate":
                    if not events:
                        result = world.save(DRAFT, expected="F")
                else:
                    for name in allowed:
                        if name not in world.stores:
                            continue
                        offer = world.observe(name)
                        if offer and not offer.objection(len(DRAFT)):
                            world.dispatch(Snapshot(name, offer.head + 1, DRAFT))
                            result = world.reconcile()
                            break
            except OSError:
                if arm != "retry" or not world.pending:
                    raise
            except ValueError:
                if arm != "immediate" or events or world.pending:
                    raise
        events.append(
            [
                label,
                result.source if result else None,
                world.pending.source if world.pending else None,
            ]
        )

    try:
        event("request")
        if not both:
            world.attach("G", stores["G"])
        stores["G"].online = True
        event("G available")
        stores["F"].online = True
        event("F available")
        for store in stores.values():
            store.online = True
        event("readback available")
        expected = None if arm == "immediate" else ("G" if both else "F")
        check((result.source if result else None) == expected, "Unexpected destination")
        check(world.pending is None, "Unsettled effect")
        if expected:
            check(result.data == DRAFT and result.revision == 1, "Wrong snapshot")
        evidence = {}
        for name, store in stores.items():
            external = witness(path / name)
            check(
                store.writes == external["files"] == int(expected == name)
                and external["match"] == (expected == name),
                "Wrong copy",
            )
            evidence[name] = dict(writes=store.writes, reads=store.reads, **external)
        return {
            "arm": arm,
            "allowed": list(allowed),
            "events": events,
            "stores": evidence,
            "decisions": decisions,
        }
    finally:
        world.close()


def editor_run(path):
    import tkinter as tk
    from unittest.mock import patch

    from harness.worlds.native.window import Editor

    root = tk.Tk()
    world = Workspace()
    editor = Editor(root, world, {})
    store = Interrupted(path)
    decisions = []

    def wait(condition):
        end = time.monotonic() + 12
        while True:
            root.update()
            if not editor.busy and condition():
                return
            check(time.monotonic() < end, "Editor timed out")
            time.sleep(0.01)

    try:
        with patch("harness.worlds.native.connect", return_value=store):
            editor.connect("folder", path)
            wait(lambda: "folder" in world.stores)
        editor.text.insert("1.0", DRAFT.decode())
        store.online = False
        editor.keep_buttons["folder"].invoke()
        job = world.deferred
        wait(lambda: job.reason == "folder unavailable")
        check(not store.writes and not world.pending, "Early dispatch")
        job.record = decisions.append
        job.replace(ganglion.Worker())
        editor.text.insert("end", "\nStill typing.")
        editor.text.mark_set("insert", "2.5")
        editor.text.tag_add("sel", "2.0", "2.5")
        root.update()
        newer = editor.draft()
        check("earlier draft" in editor.reason["text"], "Wrong queued snapshot")
        store.online = True
        wait(lambda: job.status == "unknown")
        check(editor.state["text"] == "Save unverified", "Hidden uncertainty")
        check(store.writes == 1 and not store.online, "Reply loss missing")
        stale = job.propose()
        job.replace(ganglion.Worker())
        check(not job.apply(stale), "Retired decision was accepted")
        store.online = True
        wait(lambda: not job.active)
        check(editor.last == Snapshot("folder", 1, DRAFT), "Wrong revision")
        check(
            editor.dirty()
            and editor.draft() == newer
            and newer != DRAFT
            and editor.state["text"] == "In memory",
            "New draft mislabelled",
        )
        check(
            str(editor.text.index("insert")) == "2.5"
            and tuple(map(str, editor.text.tag_ranges("sel"))) == ("2.0", "2.5"),
            "Selection changed",
        )
        external = witness(path)
        check(external["match"] and store.writes == store.reads == 1, "Copy mismatch")
        return {
            "ui": "Tk on Xvfb",
            "injected": "offline and one lost write reply",
            "decisions": decisions,
            "writes": store.writes,
            "reads": store.reads,
            "second_process": external,
            "stale_proposal_rejected": True,
            "newer_draft_unsaved": True,
            "cursor_and_selection_preserved": True,
            "automatic_recheck": True,
        }
    finally:
        editor.worker.shutdown()
        world.close()
        root.destroy()


def run(tmp):
    arms = ("immediate", "retry", "worker")
    return {
        "worker_sha256": hashlib.sha256(
            Path(ganglion.__file__).read_bytes()
        ).hexdigest(),
        "comparison": [
            compare(tmp / f"{arm}-{both}", arm, both)
            for both in (False, True)
            for arm in arms
        ],
        "editor": editor_run(tmp / "editor"),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)), indent=2))
