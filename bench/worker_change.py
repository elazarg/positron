"""Keep one revision across worker replacement in the real Tk editor on Linux."""

import json
import os
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from bench.keep_restart import finish
from bench.keep_workspace import check, witness
from harness.workspace_worker import Process, separate
from harness.worlds.native.recovery import RecoveringWorkspace


def adviser():
    """Run in a fresh process beside a different file with the same title."""
    from harness.workspace_worker import decide

    os.chdir(sys.argv[2])
    frame = json.load(sys.stdin)
    if frame["tool"] != "resolve":
        return decide(frame)
    count = frame["conversation"]
    if not count:
        return {"turn": frame["turn"], "choice": "count"}
    check(len(Path("Untitled.txt").read_text()) != 3, "Ineffective host control")
    check(count == [{"count": {"characters": 3, "lines": 1}}], "Wrong workspace")
    return decide(frame)


def wait(app, condition):
    deadline = time.monotonic() + 15
    while not condition() or app.busy:
        check(time.monotonic() < deadline, "No automatic check")
        app.root.update()
        time.sleep(0.01)


class Witness:
    """Remember what a fresh process actually received. Publish only fixed fields."""

    def __init__(self):
        self.frames = []
        self.process = separate()
        self.name = self.process.name

    def respond(self, frame):
        self.frames.append(frame)
        return self.process.respond(frame)


def exercise(root, w, app):
    folder, away = root / "notes", root / "offline"
    host = root / "worker"
    host.mkdir()
    (host / "Untitled.txt").write_text("host decoy")
    app.text.insert("1.0", "sun")
    app.stats()
    finish(app)
    app.ganglion()
    panel = app.conversation
    owner = panel.owner
    owner.replace(
        Process((sys.executable, "-m", "bench.worker_change", "--adviser", str(host)))
    )
    panel.radios["draft"].invoke()
    panel.words.set("Keep a copy when the folder returns. Can I restart?")
    panel.ask.invoke()
    finish(app)
    check(owner.proposed == "draft" and not w.pending, "Wrong selection")
    check(
        owner.history == [{"count": {"characters": 3, "lines": 1}}],
        "Missing count result",
    )
    check(not list(folder.glob("positron-*.txt")), "Adviser wrote a revision")
    first = owner.goal
    late = owner.question()
    reply = owner.worker.respond(late)
    folder.rename(away)
    panel.keep["draft"].invoke()
    finish(app)
    check(owner.job.active and w.pending is None, "Unexpected dispatch")
    panel.close()
    app.text.insert("end", "rise")
    finish(app)
    check(owner.job.data == b"sun" and app.draft() == b"sunrise", "Selection changed")
    old = w.destination.put

    def lose(number, data):
        old(number, data)
        folder.rename(away)
        raise TimeoutError("Simulated loss after publication")

    with patch.object(w.destination, "put", side_effect=lose) as writes:
        away.rename(folder)
        wait(app, lambda: w.pending is not None)
        check(
            w.pending.data == b"sun" and owner.copy().state == "unknown",
            "Missing attempt",
        )
        check(not panel.window, "Conversation was open")
        outstanding = owner.job.propose()
        check(
            outstanding and outstanding.action.operation == "check", "Expected readback"
        )
        successor = Witness()
        owner.replace(successor)
        check(
            owner.answer(late, reply, panel.view()) == "stale",
            "Late interpretation accepted",
        )
        check(not owner.job.apply(outstanding), "Old operation accepted")
        away.rename(folder)
        wait(app, lambda: not owner.job.active)
        writes.assert_called_once_with(1, b"sun")
        check(owner.copy().state == "passed" and not owner.fallback, "Unverified copy")
        check(w.journal.current is None and w.pending is None, "Unsettled attempt")
        check(
            not panel.window and len(successor.frames) == 1, "Worker was not woken once"
        )
    frame = successor.frames[0]
    check(
        frame["operator"] == late["operator"]
        and frame["boot"] == late["boot"]
        and frame["request"] == first
        and frame["words"] == late["words"]
        and frame["worker"] != late["worker"],
        "Task lost during handoff",
    )
    check(
        frame["attempt"] == 1
        and frame["draft_changed"] is True
        and [a["operation"] for a in frame["offers"]] == ["check"],
        "Missing evidence",
    )
    check("sun" not in json.dumps(frame), "Unexpected content in projection")
    check(app.draft() == b"sunrise" and app.dirty(), "Latest draft was lost")
    app.ganglion()
    finish(app)
    check(
        panel.safety["text"] == "Edits in memory"
        and panel.summary["text"] == "Draft verified",
        "Both questions must be answered in the editor",
    )
    proof = witness(folder, b"sun")
    check(proof == {"files": 1, "match": True}, "Independent readback failed")
    return {
        "v": 1,
        "host_note_characters": len((host / "Untitled.txt").read_text()),
        "selection_characters": owner.history[0]["count"]["characters"],
        "worker_changed": True,
        "conversation_closed": True,
        "operation_after_change": frame["offers"][0]["operation"],
        "attempt": frame["attempt"],
        "writes": writes.call_count,
        "independent_read": proof,
        "late_suggestion": "stale",
        "late_operation": "discarded",
        "current_draft_bytes": len(app.draft()),
        "dirty": app.dirty(),
        "copy": panel.summary["text"],
        "restart": panel.safety["text"],
        "observations": owner.observations,
    }


def run():
    import tkinter as tk

    from harness.worlds.native.window import Editor

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with closing(RecoveringWorkspace(root / "notes", root / "private.sqlite")) as w:
            app = Editor(tk.Tk(), w, {})
            try:
                return exercise(root, w, app)
            finally:
                app.worker.shutdown()
                app.root.destroy()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--adviser":
        print(json.dumps(adviser()))
    else:
        print(json.dumps(run(), indent=2))
