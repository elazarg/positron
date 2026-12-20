"""A non-modal view of the hosted operator. Closing it leaves the task running."""

from __future__ import annotations

import sys
import tkinter as tk

from harness.adviser import AdviserError
from harness.autonomy import Operator, View
from harness.workspace_worker import Local, Process, separate

from . import WINDOWS
from .window import DIM, INK, MINT, NAVY, PAPER, TEAL, button, label, rule


class Conversation:
    def __init__(self, editor):
        self.editor = editor
        self.owner = Operator(
            editor.workspace, "Windows editor" if WINDOWS else "Linux editor"
        )
        if editor.last:
            self.owner.remember(editor.last)
        self.other = (
            Process((str(editor.adviser.expanduser().absolute()),))
            if editor.adviser
            else separate()
        )
        self.window = None
        self.revision = 0
        self.selection = tk.StringVar(editor.root, "")
        self.words = tk.StringVar(editor.root, "Save it")
        self.checked = None

    def show(self):
        if self.window:
            self.window.lift()
            return
        window = self.window = tk.Toplevel(self.editor.root)
        window.title("Ganglion  /  Keep a copy")
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self.close)
        top = tk.Frame(window, bg=NAVY, padx=22, pady=16)
        top.pack(fill="x")
        label(top, "Ganglion", 21, PAPER, weight="bold").pack(side="left")
        self.swap = button(top, "", self.replace)
        self.swap.configure(fg=MINT)
        if not getattr(sys, "frozen", False):
            self.swap.pack(side="right")
        body = tk.Frame(window, bg=PAPER, padx=22, pady=18)
        body.pack(fill="both", expand=True)

        def line(size=14, color=INK, bold=False):
            widget = label(
                body,
                "",
                size,
                color,
                weight="bold" if bold else "normal",
                wraplength=430,
            )
            widget.pack(anchor="w", pady=(0, 7))
            return widget

        self.location = line(14, TEAL, True)
        self.info = line(14, DIM)
        self.info.configure(
            text="Keep one snapshot when the folder returns. "
            "You can close this panel and keep editing."
        )
        self.entry = tk.Entry(
            body, textvariable=self.words, width=43, font=("TkDefaultFont", 12)
        )
        self.entry.pack(fill="x", pady=(4, 10))
        select = tk.Frame(body, bg=PAPER)
        select.pack(fill="x")
        self.radios = {}
        for role, title in (
            ("", "No selection"),
            ("draft", "Draft"),
            ("counts", "Counts"),
        ):
            control = tk.Radiobutton(
                select,
                text=title,
                variable=self.selection,
                value=role,
                bg=PAPER,
                command=self.changed,
            )
            control.pack(side="left")
            self.radios[role] = control
        self.ask = button(select, "Suggest", self.suggest)
        self.ask.pack(side="right")
        self.hint = line(13, DIM)
        self.hint.configure(
            text="The rule uses the selection. It cannot interpret free text."
        )
        rule(body)
        self.summary = line(17, INK, True)
        self.detail = line()
        actions = tk.Frame(body, bg=PAPER)
        actions.pack(fill="x", pady=(2, 14))
        self.keep = {}
        for role, title in (("draft", "Keep draft"), ("counts", "Keep counts")):
            control = button(
                actions, title, lambda r=role: self.confirm(r), primary=role == "draft"
            )
            control.pack(side="left", padx=(0, 8))
            self.keep[role] = control
        self.stop = button(actions, "Cancel", self.cancel)
        self.stop.pack(side="right")
        rule(body)
        line(13, TEAL, True).configure(text="BEFORE CLOSING THE EDITOR")
        self.safety = line(16, INK, True)
        self.next_step = line()
        self.check = button(body, "Check current draft", self.check_restart)
        self.check.pack(anchor="w")
        self.render()

    def close(self):
        self.window.destroy()
        self.window = None

    def view(self):
        data = self.editor.draft()
        counts = bool(self.editor.measured and self.editor.measured[0] == data)
        return View(self.revision, data, self.selection.get() or None, counts)

    def changed(self):
        self.revision += 1
        self.checked = None
        self.render()

    def replace(self):
        if not self.editor.busy:
            self.owner.replace(
                self.other if isinstance(self.owner.worker, Local) else Local()
            )
            self.render()

    def suggest(self):
        owner, editor = self.owner, self.editor
        if editor.busy:
            return
        try:
            frame = (
                owner.question()
                if owner.view
                else owner.request(self.words.get(), self.view(), "folder")
            )
        except ValueError as exc:
            self.detail.configure(text=str(exc))
            return
        worker = owner.worker

        def respond():
            try:
                return worker.respond(frame)
            except AdviserError:
                return None

        def answered(reply):
            if owner.answer(frame, reply, self.view()) == "observe":
                self.suggest()
            else:
                editor.feedback.configure(text=owner.reason)

        editor.background("Checking the selection…", respond, answered)

    def confirm(self, role):
        editor, owner = self.editor, self.owner
        if editor.busy:
            return
        view, goal = self.view(), owner.goal

        def queued(_):
            editor.delay = 1000
            editor.resume = True

        editor.background(
            "Recording the selection…", lambda: owner.confirm(goal, role, view), queued
        )

    def cancel(self):
        editor, owner = self.editor, self.owner
        if editor.busy:
            return
        if owner.job and owner.job.active:
            editor.keep(owner.target, counts=owner.job.product != "draft")
        else:
            owner.cancel()
        self.render()

    def check_restart(self):
        editor = self.editor
        if editor.busy:
            return
        view = self.view()

        def ready(answer):
            if view == self.view():
                self.checked = answer
                editor.feedback.configure(text=f"{answer.now}. {answer.next}.")
            else:
                editor.feedback.configure(text="Draft changed. Check again.")

        editor.background(
            "Reopening the current draft…",
            lambda: self.owner.restart(view.draft, recheck=True),
            ready,
        )

    def render(self):
        editor, owner = self.editor, self.owner
        if editor.busy:
            self.checked = None
        else:
            view = self.view()
            if not view.counts_visible and view.selected == "counts":
                self.selection.set("")
                view = self.view()
            if owner.view and not owner.current(view):
                owner.invalidate()
        if not self.window:
            return
        busy = editor.busy
        waiting = not busy and owner.view is not None
        active = not busy and owner.job and owner.job.active
        free = (
            not busy and not editor.workspace.pending and not editor.workspace.deferred
        )

        def enable(widget, yes):
            widget.configure(state="normal" if yes else "disabled")

        enable(self.swap, not busy)
        enable(self.entry, free and not waiting)
        enable(self.ask, free and "folder" in editor.workspace.stores)
        enable(self.stop, waiting or active)
        enable(self.check, free and not waiting and owner.last)
        for role, widget in self.radios.items():
            enable(widget, free and (role != "counts" or view.counts_visible))
        for role, widget in self.keep.items():
            enable(widget, waiting and role in view.visible)
        if busy:
            self.detail.configure(text=editor.activity)
            return
        self.stop.configure(
            text="Stop checks" if editor.workspace.pending else "Cancel"
        )
        self.swap.configure(
            text="Use adviser"
            if self.editor.adviser and isinstance(owner.worker, Local)
            else "Use separate process"
            if isinstance(owner.worker, Local)
            else "Use local rule"
        )
        self.hint.configure(
            text="The adviser receives this request and metadata. You choose what to keep."
            if self.editor.adviser and owner.worker is self.other
            else "The rule uses the selection. It cannot interpret free text."
        )
        store = (
            editor.paths.get("folder") if "folder" in editor.workspace.stores else None
        )
        location = store.name if store else "Attach a folder in Resources"
        self.location.configure(
            text=f"{owner.where}   ·   {location}\nDecisions   /   {owner.worker.name}"
        )
        summary = owner.copy()
        self.summary.configure(text=summary.now)
        extra = " Local fallback used." if owner.fallback else ""
        self.detail.configure(text=f"{summary.evidence} · {summary.next}{extra}")
        safety = self.checked or owner.restart(view.draft)
        self.safety.configure(text=safety.now)
        self.next_step.configure(text=f"{safety.evidence} · {safety.next}")
