"""Keep a counts report in the native editor with separated provider lifetimes."""

import json
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from bench.compose_workspace import COUNTER
from bench.keep_restart import finish
from bench.keep_workspace import Interrupted, check, witness
from harness.counts import REPORT
from harness.workspace import Workspace

INPUT = "Río\n月\n"
REPORT_BYTES = b"6 characters\n2 lines\n"
LATER = "Still editing."


def wait(editor, condition):
    end = time.monotonic() + 10
    while True:
        finish(editor)
        if condition():
            return
        check(time.monotonic() < end, "The queued report did not advance")
        time.sleep(0.01)


@contextmanager
def window(parent, **options):
    import tkinter as tk

    from harness.worlds.native.window import Editor

    root = tk.Toplevel(parent)
    try:
        with closing(Workspace()) as world:
            editor = Editor(root, world, **options)
            try:
                finish(editor)
                yield editor
            finally:
                editor.worker.shutdown()
    finally:
        root.destroy()


def exercise(editor, path, *, automatic):
    world, root = editor.workspace, editor.root
    root.geometry("850x650" if automatic else "1080x710")
    finish(editor)
    counter = world.statistics.provider
    check(counter is not None, "Counter did not start")
    initial = counter.seq
    store = Interrupted(path)
    with patch("harness.worlds.native.connect", return_value=store):
        editor.connect("folder", path)
        finish(editor)
    away = path.rename(path.with_name("away"))
    path.mkdir()
    # Block the real service call until the application processes a later edit.
    running, release = threading.Event(), threading.Event()
    measure = counter.count

    def blocked(data):
        running.set()
        check(release.wait(10), "No edit during the operation")
        return measure(data)

    editor.text.insert("1.0", INPUT)
    with patch.object(counter, "count", blocked):
        try:
            editor.report_button.invoke()
            check(running.wait(5) and editor.busy, "No background count")
            editor.text.insert("end", LATER)
            editor.text.mark_set("insert", "3.5")
            editor.text.tag_add("sel", "3.0", "3.5")
            root.update()
            check(editor.draft() == (INPUT + LATER).encode(), "Blocked editor")
        finally:
            release.set()
        finish(editor)
    request = world.deferred
    check(
        request
        and request.outputs[REPORT] == REPORT_BYTES
        and not store.writes
        and not list(path.iterdir()),
        "Wrong output or substitute folder used",
    )
    check(
        "earlier draft" in editor.reason["text"]
        and "Offline" in editor.rows["folder"][1]["text"]
        and editor.report_button["text"] == "Cancel report",
        "Missing progress",
    )
    calls = counter.seq - initial
    check(calls == 1, "Unexpected provider calls")
    editor.compute("local")
    finish(editor)
    check(counter.process.poll() is not None, "Counter still running")
    path.rmdir()
    away.rename(path)
    # Allow the real Tk retry timer to see the folder, then lose the reply.
    wait(editor, lambda: world.pending is not None)
    check(
        world.pending.product == REPORT
        and editor.state["text"] == "Report unverified"
        and editor.report_button["text"] == "Stop checks",
        "Misidentified the pending report",
    )
    if not automatic:
        editor.report_button.invoke()
        finish(editor)
        check(
            world.pending
            and not world.deferred
            and not editor.recheck
            and editor.publish["text"] == "Check report",
            "Lost manual check",
        )
    store.online = True
    if not automatic:
        editor.publish.invoke()
    wait(editor, lambda: world.pending is None)
    check(
        world.deferred is None
        and editor.last is None
        and editor.dirty()
        and editor.draft() == (INPUT + LATER).encode()
        and editor.state["text"] == "In memory"
        and "Counts verified" in editor.feedback["text"],
        "Report claimed the draft",
    )
    caret = editor.text.index("insert")
    selection = [str(pos) for pos in editor.text.tag_ranges("sel")]
    check(caret == "3.5" and selection == ["3.0", "3.5"], "Lost selection or caret")
    independent = witness(path, REPORT_BYTES)
    check(
        independent["match"] and store.writes == store.reads == 1, "Wrong report file"
    )
    return {
        "readback": "automatic" if automatic else "manual",
        "size": [root.winfo_width(), root.winfo_height()],
        "edited_during_count": True,
        "service_calls": calls,
        "counter_stopped_before_put": True,
        "writes": store.writes,
        "reads": store.reads,
        "reopened": independent,
        "caret": caret,
        "selection": selection,
        "draft": editor.state["text"],
        "feedback": editor.feedback["text"],
    }


def history(editor):
    # Use real buttons and storage. Supply only the modal answers.
    editor.text.insert("1.0", "First draft")
    editor.publish.invoke()
    finish(editor)
    original = editor.last
    check(original and not editor.dirty(), "Draft should be verified")
    editor.report_button.invoke()
    finish(editor)
    check(editor.last == original and not editor.dirty(), "Lost draft verification")
    editor.rows["folder"][2].invoke()
    finish(editor)
    check(editor.draft() == b"11 characters\n1 line\n", "Expected the latest report")
    editor.text.insert("end", "Another line")
    modified = editor.draft()
    button = editor.earlier_buttons["folder"]
    check(button.winfo_ismapped(), "Cannot choose an earlier revision")
    with (
        patch("tkinter.simpledialog.askinteger", return_value=1),
        patch("tkinter.messagebox.askyesno", side_effect=[False, True]) as ask,
    ):
        button.invoke()
        finish(editor)
        check(editor.draft() == modified and editor.dirty(), "Discarded this edit")
        button.invoke()
        finish(editor)
        check(
            ask.call_count == 2
            and editor.draft() == original.data
            and editor.last == original
            and not editor.dirty(),
            "Wrong earlier revision",
        )
    return {
        "verification_preserved": True,
        "unsaved_edit_retained": True,
        "latest_report_opened": True,
        "earlier_note_reopened": True,
    }


def run(base):
    import tkinter as tk

    # Keep a single interpreter alive until every worker has stopped.
    # An old window can otherwise be collected in the next worker thread.
    parent = tk.Tk()
    parent.withdraw()
    try:
        trials = []
        for label in ("automatic", "manual"):
            with window(
                parent, starts={}, provider="service", service=COUNTER
            ) as editor:
                trials.append(
                    exercise(editor, base / label, automatic=label == "automatic")
                )
        with window(parent, starts={"folder": base / "history"}) as editor:
            return {"interruptions": trials, "history": history(editor)}
    finally:
        parent.destroy()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)), indent=2))
