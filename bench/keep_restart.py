"""Kill the owner of a synthetic Linux copy and observe the next process."""

import argparse
import json
import multiprocessing
import signal
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from harness.worlds.native.linux import Folder
from harness.worlds.native.recovery import RecoveringWorkspace

A = b"one selected revision\n"
B = b"later unselected typing"
CASES = (
    "unrequested",
    "waiting",
    "issued",
    "published",
    "conflict",
    "stopped",
    "cancelled",
)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def workspace(path):
    return RecoveringWorkspace(path / "folder", path / "selection.sqlite")


def at_cut(conn, cut):
    # The parent kills this disposable child while its owner and store
    # are still open. No application shutdown or exception cleanup runs.
    conn.send(cut)
    conn.recv()
    raise AssertionError("Expected the owner to be interrupted")


def owner(path, cut, conn):
    w = workspace(path)
    if cut == "unrequested":
        at_cut(conn, cut)
    if cut in ("waiting", "cancelled"):
        (path / "folder").rename(path / "away")
    request = w.queue(A)
    if cut in ("waiting", "cancelled"):
        check(
            request.advance() is None and request.active, "Expected a queued selection"
        )
        if cut == "cancelled":
            request.cancel()
        at_cut(conn, cut)

    def put(revision, payload):
        if cut in ("issued", "conflict"):
            at_cut(conn, cut)
        publish(revision, payload)
        if cut == "stopped":
            raise TimeoutError("Reply withheld")
        at_cut(conn, cut)

    publish = w.destination.put
    with patch.object(w.destination, "put", put):
        request.advance()
    check(cut == "stopped" and w.pending, "Unexpected terminal result")
    request.cancel()
    at_cut(conn, cut)


def interrupt(path, cut, target=owner):
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe()
    child = ctx.Process(target=target, args=(path, cut, writer))
    child.start()
    writer.close()
    try:
        check(reader.poll(15) and reader.recv() == cut, "Failed to reach cut")
        try:
            with closing(workspace(path)):
                raise AssertionError("Two owners opened one recovery file")
        except ValueError as exc:
            check("busy" in str(exc), "Unexpected owner refusal")
    finally:
        if child.is_alive():
            child.kill()
        child.join(timeout=5)
        reader.close()
    check(child.exitcode == -signal.SIGKILL, "Owner exited normally")
    child.close()


def trial(path, cut):
    interrupt(path, cut)
    folder = path / "folder"
    original = (path / "away") if (path / "away").exists() else folder
    name = Folder.filename(1)
    if cut == "waiting":
        # A new directory at the familiar path is a different provider.
        folder.mkdir()
        with closing(workspace(path)) as wrong:
            check(
                wrong.deferred.advance() is None and wrong.deferred.active,
                "Wrong folder accepted",
            )
            check(not list(folder.iterdir()), "Changed another folder")
        folder.rmdir()
    if cut in ("waiting", "cancelled"):
        original.rename(folder)
    if cut == "conflict":
        with closing(Folder(folder)) as other:
            other.put(1, B)
    if cut == "published":
        with closing(Folder(folder)) as other:
            other.put(2, B)  # Verification has to use the first slot.

    writes, reads = [], []
    with closing(workspace(path)) as w:
        check(
            (w.restored == A) == (cut not in ("cancelled", "unrequested")),
            "Wrong restored draft",
        )
        before = w.pending.revision if w.pending else None
        with (
            patch.object(w.destination, "put", wraps=w.destination.put) as put,
            patch.object(w.destination, "read", wraps=w.destination.read) as read,
        ):
            request = w.deferred
            if request:
                request.advance()
                outcome = request.status
            elif cut == "stopped":
                check(w.pending and w.reconcile().data == A, "Manual check lost")
                outcome = "manual"
            else:
                outcome = "idle"
            writes = [c.args[0] for c in put.call_args_list]
            reads = [c.args[0] for c in read.call_args_list]
    with closing(workspace(path)) as again:
        check(not again.deferred and not again.pending, "Repeated a finished decision")
        review = again.restored == A
    files = sorted(folder.glob("positron-*.txt"))
    check(
        all(
            file.read_bytes() == (B if cut == "conflict" or file.name != name else A)
            for file in files
        ),
        "Wrong stored revision",
    )
    return {
        "cut": cut,
        "issued": before,
        "result": outcome,
        "new_puts": writes,
        "checks": reads,
        "files": len(files),
        "review": review,
    }


def finish(editor):
    end = time.monotonic() + 10
    while True:
        editor.root.update()
        if not editor.busy:
            return
        check(time.monotonic() < end, "Window did not settle")
        time.sleep(0.005)


def window_owner(path, cut, conn):
    import tkinter as tk

    from harness.worlds.native.window import Editor

    w = workspace(path)
    app = Editor(tk.Tk(), w, {})
    app.text.insert("1.0", A.decode())
    (path / "folder").rename(path / "away")
    app.keep_buttons["folder"].invoke()
    finish(app)
    app.text.insert("end", B.decode())
    finish(app)
    check(app.draft() == A + B and w.deferred.data == A, "Selection changed")
    at_cut(conn, cut)


def window(path):
    import tkinter as tk

    from harness.worlds.native.window import Editor

    interrupt(path, "window", window_owner)
    with closing(workspace(path)) as w:
        editor = Editor(tk.Tk(), w, {})
        try:
            finish(editor)
            check(
                editor.draft() == A and w.deferred,
                "Only the selected text should return",
            )
            editor.text.insert("end", B.decode())
            editor.text.mark_set("insert", "2.3")
            editor.text.tag_add("sel", "2.0", "2.3")
            (path / "away").rename(path / "folder")
            end = time.monotonic() + 5
            while w.deferred or editor.busy:
                editor.root.update()
                check(time.monotonic() < end, "Expected an automatic check")
                time.sleep(0.01)
            finish(editor)
            check(
                editor.draft() == A + B and editor.last.data == A and editor.dirty(),
                "Wrong saved draft",
            )
            check("earlier draft" in editor.feedback.cget("text"), "Incorrect status")
            check(
                editor.text.index("insert") == "2.3"
                and tuple(map(str, editor.text.tag_ranges("sel"))) == ("2.0", "2.3"),
                "Caret or selection changed",
            )
        finally:
            editor.worker.shutdown()
            editor.root.destroy()
    files = list((path / "folder").glob("positron-*.txt"))
    check(len(files) == 1 and files[0].read_bytes() == A, "Independent read failed")
    return {
        "only_selection_restored": True,
        "verified_revision": 1,
        "dirty": True,
        "caret_and_selection_intact": True,
    }


def run(gui=True):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        result = {"cases": [trial(root / cut, cut) for cut in CASES]}
        if gui:
            result["window"] = window(root / "window")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-gui", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(not args.no_gui), indent=2))
