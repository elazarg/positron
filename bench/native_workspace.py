"""Run under Xvfb. Exercise a real editor and two boots of a disposable store."""

import argparse
import hashlib
import json
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path

import harness.workspace as core
from harness.worlds.native.linux import host
from harness.worlds.native.window import Editor


def check(condition, message):
    if not condition:
        raise ValueError(message)


def exercise_counts(editor, finish):
    """Keep the verified guest revision selected while changing the count service."""
    editor.text.tag_add("sel", "2.0", "2.4")
    before = editor.draft()
    expected = editor.last
    w = editor.workspace
    menu = editor.provider.nametowidget(str(editor.provider["menu"]))
    checks = []
    for name in ("local", "service", "hosted", "rv64", "local"):
        menu.invoke(editor.providers[name])
        finish()
        stats = w.statistics
        check(stats.name == name, editor.feedback["text"])
        editor.measure.invoke()
        finish()
        reading = editor.result["text"]
        check(reading.startswith(editor.providers[name]), "Wrong source")
        check("93 characters" in reading and "3 lines" in reading, "Bad result")
        check(
            editor.draft() == before
            and editor.last is expected
            and editor.state["text"] == "Verified · Notebook.img · r1"
            and w.plan(len(before)).target == "vm"
            and tuple(map(str, editor.text.tag_ranges("sel"))) == ("2.0", "2.4"),
            "Switch changed the draft, selection or save status",
        )
        info = {"provider": name, "result": reading}
        if stats.offer:
            info.update(evidence=stats.offer.evidence, max_bytes=stats.offer.max_bytes)
        checks.append(info)
        if name == "hosted":
            editor.measure.invoke()
            editor.text.insert("end", "!")
            finish()
            check(
                not editor.measured
                and "Draft changed" in editor.feedback["text"]
                and editor.dirty(),
                "Late count covered a new edit",
            )
            editor.text.delete("end-2c", "end-1c")
            finish()
    return {
        "counts": checks,
        "late_count_discarded": True,
        "save_and_selection_preserved": True,
    }


def exercise(tmp, screenshot=None, services=False):
    root = tk.Tk()
    w = core.Workspace()
    example = Path(__file__).resolve().parents[1] / "worlds/native/counter.py"
    editor = Editor(root, w, {}, service=example if services else None)

    def finish():
        deadline = time.monotonic() + 45
        while editor.busy:
            root.update()
            time.sleep(0.01)
            check(time.monotonic() < deadline, "Operation did not end")
        root.update()

    try:
        note = "One note, two machines\nThis draft started in memory."
        editor.text.insert("1.0", note)
        finish()
        check(w.plan(len(note)).target is None, "Unexpected default destination")
        editor.connect("folder", tmp / "Projects")
        finish()
        editor.save()
        finish()
        check((tmp / "Projects/positron-00000001.txt").read_text() == note, "Bad file")
        check(
            "harness.worlds.records" not in sys.modules, "Guest imported before grant"
        )
        disk = tmp / "Notebook.img"
        editor.connect("vm", disk)
        editor.text.insert("end", "\nI can still write while the guest boots.")
        editor.text.mark_set("insert", "2.4")
        editor.text.tag_add("sel", "2.0", "2.4")
        expected = editor.draft()
        finish()
        check("vm" in w.offers and w.offers["vm"].max_bytes == 1024, "No VM offer")
        check(
            editor.state["text"] == "In memory"
            and editor.route["text"] == "RV64 guest",
            "Old revision marked current after typing",
        )
        first = w.stores["vm"].boot_id
        check(
            str(editor.text.index("insert")) == "2.4"
            and tuple(map(str, editor.text.tag_ranges("sel"))) == ("2.0", "2.4"),
            "Selection lost",
        )
        editor.save()
        editor.text.insert("end", "!")
        finish()
        check(
            editor.last.source == "vm"
            and editor.last.data == expected
            and editor.dirty(),
            "Late completion claimed a newer edit",
        )
        editor.text.insert("end", "x" * (1025 - len(editor.draft())))
        finish()
        check(w.plan(len(editor.draft())).target == "folder", "Capacity ignored")
        editor.save()
        finish()
        check(
            (tmp / "Projects/positron-00000002.txt").read_bytes() == editor.draft(),
            "Bad fallback",
        )
        check(
            editor.state["text"] == "Verified · Projects · r2"
            and editor.route["text"] == "Linux folder",
            "Folder fallback not visible",
        )
        editor.toggle("vm")
        finish()
        editor.connect("vm", disk)
        finish()
        check(w.stores["vm"].boot_id != first, "Expected a new boot")
        editor.load("vm")
        finish()
        check(editor.draft() == expected and not editor.dirty(), "Guest lost the draft")
        check(
            editor.state["text"] == "Verified · Notebook.img · r1",
            "Guest readback missing",
        )
        results = exercise_counts(editor, finish) if services else {}
        if screenshot:
            from PIL import ImageGrab

            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            ImageGrab.grab(
                (x, y, x + root.winfo_width(), y + root.winfo_height())
            ).save(screenshot)
        return {
            "operator_sha256": hashlib.sha256(
                Path(core.__file__).read_bytes()
            ).hexdigest(),
            "host": host(),
            "ui": "Tk on Xvfb",
            "initial_destination": None,
            "guest_imported_before_attach": False,
            "selection_preserved": True,
            "newer_edit_kept_dirty": True,
            "guest_boots": 2,
            "folder_bytes": [len(note.encode()), 1025],
            "vm_bytes": len(expected),
            "vm_limit": w.offers["vm"].max_bytes,
            "fresh_boot_readback": True,
            **results,
        }
    finally:
        editor.worker.shutdown()
        w.close()
        root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--services",
        action="store_true",
        help="Exercise both gates and the Python example",
    )
    parser.add_argument(
        "--screenshot", type=Path, help="Capture the window on Xvfb with Pillow"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(exercise(Path(tmp), args.screenshot, args.services), indent=2))
