"""A single note and the resources currently backing it. Only Tk owns the text."""

import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox

from .linux import attach, host

PAPER, SIDE, NAVY = "#fffdf8", "#eff2ed", "#142d32"
INK, DIM, EDGE, TEAL = "#193438", "#516666", "#d6ded7", "#006958"
MINT, GOLD = "#8ae4bc", "#ffd58c"
SANS, MONO, SERIF = "Lato", "DejaVu Sans Mono", "Liberation Serif"
NAMES = {"folder": "Linux folder", "vm": "RV64 guest"}


def label(parent, text, size=14, color=INK, *, weight="normal", face=SANS, **opts):
    return tk.Label(
        parent,
        text=text,
        font=(face, -size, weight),
        fg=color,
        bg=parent["bg"],
        anchor="w",
        justify="left",
        bd=0,
        padx=0,
        pady=0,
        **opts,
    )


def button(parent, text, command, *, primary=False):
    bg = MINT if primary else parent["bg"]
    return tk.Button(
        parent,
        text=text,
        command=command,
        cursor="hand2",
        bg=bg,
        activebackground="#bce9d3",
        activeforeground=NAVY,
        fg=NAVY if primary else TEAL,
        font=(SANS, -14, "bold"),
        relief="flat",
        overrelief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=bg,
        highlightcolor=TEAL,
        padx=14 if primary else 3,
        pady=7 if primary else 3,
    )


def rule(parent):
    tk.Frame(parent, bg=EDGE, height=1).pack(fill="x")


def amount(n, unit):
    return f"{n} {unit}" + ("" if n == 1 else "s")


class Editor:
    def __init__(self, root, workspace, starts):
        self.root, self.workspace = root, workspace
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.last = None
        self.paths = {}
        self.starts = list(starts.items())
        root.title("POSITRON   /   Workspace")
        root.geometry("1080x710")
        root.minsize(850, 650)
        root.configure(bg=PAPER)
        root.protocol("WM_DELETE_WINDOW", self.close)

        bar = tk.Frame(root, bg=NAVY, padx=26, pady=14)
        bar.pack(fill="x")
        mark = tk.Canvas(bar, width=36, height=36, bg=NAVY, highlightthickness=0)
        mark.pack(side="left", padx=(0, 12))
        mark.create_oval(3, 3, 33, 33, outline=MINT, width=2)
        mark.create_line(9, 18, 27, 18, fill=MINT, width=2)
        mark.create_line(18, 9, 18, 27, fill=MINT, width=2)
        mark.create_oval(25, 2, 34, 11, fill=MINT, outline=NAVY)
        label(bar, "P O S I T R O N", 15, PAPER, weight="bold").pack(side="left")
        label(bar, "  /   Workspace", 16, "#abc6bf").pack(side="left")
        self.publish = button(bar, "Save revision", self.save, primary=True)
        self.publish.pack(side="right")
        self.state = label(bar, "", 14, GOLD, weight="bold")
        self.state.pack(side="right", padx=22)

        side = tk.Frame(root, bg=SIDE, width=329)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        rail = tk.Frame(side, bg=SIDE, padx=24, pady=25)
        rail.pack(fill="both", expand=True)
        header = tk.Frame(rail, bg=SIDE)
        header.pack(fill="x")
        label(header, "Resources", 22, weight="bold").pack(side="left")
        self.refresh = button(header, "Refresh", self.probe)
        self.refresh.pack(side="right")
        label(rail, host(), 13, DIM).pack(anchor="w", pady=(6, 20))
        rule(rail)
        label(rail, "Working memory", 16, weight="bold").pack(anchor="w", pady=(16, 5))
        self.ram = label(rail, "", 14, DIM)
        self.ram.pack(anchor="w", pady=(0, 16))
        self.rows = {}
        for name, title in NAMES.items():
            rule(rail)
            row = tk.Frame(rail, bg=SIDE)
            row.pack(fill="x", pady=(15, 4))
            label(row, title, 16, weight="bold").pack(side="left")
            toggle = button(row, "Attach", lambda n=name: self.toggle(n))
            toggle.pack(side="right")
            detail = label(rail, "", 13, DIM, wraplength=276)
            detail.pack(anchor="w", pady=(0, 5))
            load = button(rail, "Open latest", lambda n=name: self.load(n))
            load.pack(anchor="w", pady=(0, 13))
            self.rows[name] = (toggle, detail, load)
        rule(rail)
        label(rail, "NEXT SAVE", 12, TEAL, weight="bold", face=MONO).pack(
            anchor="w", pady=(19, 6)
        )
        self.route = label(rail, "", 19, weight="bold")
        self.route.pack(anchor="w")
        self.reason = label(rail, "", 14, DIM, wraplength=274)
        self.reason.pack(anchor="w", pady=6)

        left = tk.Frame(root, bg=PAPER)
        left.pack(fill="both", expand=True)
        foot = tk.Frame(left, bg=PAPER, padx=32, pady=16)
        foot.pack(side="bottom", fill="x")
        self.count = label(foot, "", 13, DIM)
        self.count.pack(side="right")
        self.feedback = label(foot, "Ready to write", 14, TEAL, wraplength=390)
        self.feedback.pack(side="left")
        tk.Frame(left, bg=EDGE, height=1).pack(side="bottom", fill="x")
        toolbar = tk.Frame(left, bg=PAPER)
        toolbar.pack(fill="x", padx=34, pady=(25, 0))
        label(toolbar, "PLAIN TEXT", 12, DIM, face=MONO, weight="bold").pack(
            side="left"
        )
        for title, direction in (("Redo", "Redo"), ("Undo", "Undo")):
            button(
                toolbar, title, lambda d=direction: self.text.event_generate(f"<<{d}>>")
            ).pack(side="right", padx=6)
        book = tk.Frame(left, bg=PAPER)
        book.pack(fill="both", expand=True, padx=40, pady=(34, 20))
        self.text = tk.Text(
            book,
            wrap="word",
            bg=PAPER,
            fg=INK,
            font=(SANS, -19),
            insertbackground=TEAL,
            insertwidth=2,
            selectbackground="#b9e5d3",
            selectforeground=INK,
            bd=0,
            highlightthickness=0,
            spacing1=4,
            spacing3=5,
            spacing2=5,
            undo=True,
            maxundo=500,
        )
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("heading", font=(SERIF, -35, "bold"), spacing3=19)
        self.hint = label(
            book, "Untitled note", 35, "#98a6a0", face=SERIF, weight="bold"
        )
        self.hint.bind("<Button-1>", lambda _: self.text.focus_set())
        self.text.bind("<<Modified>>", self.changed)
        self.text.focus_set()
        root.bind("<Control-s>", lambda _: self.save())
        self.render()
        self.start_next()

    def start_next(self):
        if self.starts:
            self.connect(*self.starts.pop(0))

    def draft(self):
        return self.text.get("1.0", "end-1c").encode()

    def changed(self, _):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.render()

    def render(self):
        data = self.draft()
        self.text.tag_remove("heading", "1.0", "end")
        self.text.tag_add("heading", "1.0", "1.end")
        if data:
            self.hint.place_forget()
        else:
            self.hint.place(x=0, y=4)
        self.count.configure(
            text=f"{amount(len(data.decode().split()), 'word')}    /    {amount(len(data), 'byte')}"
        )
        self.ram.configure(text=f"{amount(len(data), 'byte')}   ·   Editing locally")
        saved = self.last and self.last.data == data
        self.state.configure(
            text=f"Verified   /   {self.last_path.name[:22]}   ·   r{self.last.revision}"
            if saved
            else "In memory",
            fg=MINT if saved else GOLD,
        )
        if self.busy:
            return
        w = self.workspace
        for name, (toggle, detail, load) in self.rows.items():
            present = name in w.stores
            toggle.configure(text="Detach" if present else "+ Attach")
            offer = w.offers.get(name)
            load.configure(state="normal" if offer and offer.head else "disabled")
            if offer:
                info = f"{self.paths[name].name[:22]}   ·   {amount(offer.head, 'revision')}"
                if offer.max_bytes is not None:
                    info += f"\n{offer.max_bytes} B limit   ·   {offer.remaining} slots free"
                else:
                    info += "\n" + offer.evidence
            elif present:
                info = "Unavailable. Refresh to check again."
            else:
                info = (
                    "Keep numbered text files."
                    if name == "folder"
                    else "Start an optional VM with a record disk."
                )
            detail.configure(text=info)
        plan = w.plan(len(data))
        self.route.configure(
            text="Save unverified"
            if w.pending
            else NAMES.get(plan.target, "Memory only")
        )
        self.reason.configure(
            text=plan.reason.replace("vm ", "RV64 guest ").replace(
                "folder ", "Linux folder "
            )
        )
        self.publish.configure(
            text="Check save"
            if w.pending
            else "Save revision    Ctrl+S"
            if plan.target
            else "Attach folder"
            if "folder" not in w.stores
            else "Check storage"
        )

    def background(self, activity, action, done):
        if self.busy:
            return
        self.busy = True
        self.feedback.configure(text=activity, fg=TEAL)
        self.route.configure(text="Checking…")
        self.reason.configure(text="You can keep typing.")
        controls = [self.publish, self.refresh]
        for toggle, _, load in self.rows.values():
            controls.extend((toggle, load))
        for control in controls:
            control.configure(state="disabled")
        future = self.worker.submit(action)

        def finish():
            if not future.done():
                self.root.after(30, finish)
                return
            self.busy = False
            for control in controls:
                control.configure(state="normal")
            try:
                done(future.result())
            except Exception as exc:  # noqa: BLE001 - surface a failed provider without losing edits
                self.feedback.configure(text=str(exc), fg="#a34121")
            self.render()
            self.start_next()

        self.root.after(30, finish)

    def connect(self, name, path):
        def ready(offer):
            self.paths[name] = path
            text = (
                "Open latest to read the existing note."
                if offer.head
                else "Draft unchanged."
            )
            self.feedback.configure(text=f"{NAMES[name]} attached. {text}")

        self.background(
            f"Connecting {NAMES[name]}…",
            lambda: attach(self.workspace, name, path),
            ready,
        )

    def toggle(self, name):
        if name in self.workspace.stores:
            self.background(
                "Detaching…",
                lambda: self.workspace.detach(name),
                lambda _: self.feedback.configure(
                    text="Detached. Your draft is still here."
                ),
            )
            return
        if name == "folder":
            path = filedialog.askdirectory(
                title="Choose a revision folder", parent=self.root
            )
        else:
            path = filedialog.asksaveasfilename(
                title="Choose a new or existing record image",
                defaultextension=".img",
                confirmoverwrite=False,
                parent=self.root,
            )
        if path:
            self.connect(name, Path(path))

    def probe(self):
        self.background(
            "Checking providers…",
            self.workspace.refresh,
            lambda _: self.feedback.configure(text="Resources checked."),
        )

    def verified(self, snapshot):
        if not snapshot:
            self.feedback.configure(text="No matching revision found. Draft retained.")
            return
        self.last = snapshot
        self.last_path = self.paths[snapshot.source]
        status = (
            "Verified"
            if snapshot.data == self.draft()
            else "Verified an earlier draft on"
        )
        self.feedback.configure(
            text=f"{status} {NAMES[snapshot.source]} revision {snapshot.revision}"
        )

    def save(self):
        if self.busy:
            return
        data = self.draft()
        plan = self.workspace.plan(len(data))
        if self.workspace.pending:
            self.background("Verifying…", self.workspace.reconcile, self.verified)
        elif plan.target:
            self.background(
                f"Saving to {NAMES[plan.target]}…",
                lambda: self.workspace.save(data, expected=plan.target),
                self.verified,
            )
        elif "folder" not in self.workspace.stores:
            self.toggle("folder")
        else:
            self.probe()

    def load(self, name):
        def replace(snapshot):
            text = snapshot.data.decode()
            if self.dirty() and not messagebox.askyesno(
                "Open revision",
                "Replace your current draft with the saved text?",
                parent=self.root,
            ):
                self.feedback.configure(text="Kept current draft.")
                return
            self.text.delete("1.0", "end")
            self.text.insert("1.0", text)
            self.text.edit_reset()
            self.text.mark_set("insert", "1.0")
            self.text.see("1.0")
            self.verified(snapshot)

        self.background(
            "Reading latest revision…", lambda: self.workspace.load(name), replace
        )

    def dirty(self):
        return self.draft() != (self.last.data if self.last else b"")

    def close(self):
        if self.busy:
            self.feedback.configure(
                text="Wait for the storage operation before closing."
            )
            return
        if (self.dirty() or self.workspace.pending) and not messagebox.askyesno(
            "Leave workspace",
            "Close with unsaved text or an unverified save?",
            parent=self.root,
        ):
            return
        self.worker.shutdown()
        self.root.destroy()
