"""A single note and the resources currently backing it. Only Tk owns the text."""

import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

from harness.cockpit import scene
from harness.counts import REPORT, keep_report, progress
from harness.keep import Keep
from harness.monitor import COLORS
from harness.monitor.workspace import cancelled, report

from . import WINDOWS, attach, host
from .service import select

PAPER, SIDE, NAVY = "#fffdf8", "#eff2ed", COLORS["navy"]
INK, DIM, EDGE, TEAL = "#193438", "#516666", "#d6ded7", "#006958"
MINT = COLORS["confirmed"]
SANS, MONO, SERIF = "Lato", "DejaVu Sans Mono", "Liberation Serif"
if WINDOWS:
    SANS, MONO, SERIF = "Segoe UI", "Consolas", "Georgia"
    NAMES = {"folder": "Windows folder"}
else:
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


class Mark(tk.Canvas):
    """Use the cockpit's tilted orbit, central minus and orbiting plus."""

    def __init__(self, bar):
        super().__init__(bar, width=48, height=32, bg=NAVY, highlightthickness=0)
        scene.orbit(self, 21, 17, 19, 8, 32, scene.CYAN)
        self.create_line(17, 17, 26, 17, fill=COLORS["text"], width=2)
        self.create_oval(33, 4, 45, 16, fill=NAVY, outline=NAVY)
        self.create_line(34, 10, 44, 10, fill=MINT, width=3)
        self.create_line(39, 5, 39, 15, fill=MINT, width=3)

    def line(self, x1, y1, x2, y2, color):
        self.create_line(
            x1, y1, x2, y2, fill=f"#{color:06x}", width=2, capstyle="round"
        )


class Editor:
    def __init__(
        self, root, workspace, starts, provider="local", service=None, *, adviser=None
    ):
        self.root, self.workspace = root, workspace
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.activity = ""
        self.last = None
        self.paths = {}
        self.recovery = getattr(workspace, "journal", None)
        self.resume = False
        if self.recovery:
            self.paths["folder"] = workspace.destination.path
            self.resume = workspace.deferred is not None
        self.starts = list(starts.items())
        self.initial_provider, self.service = provider, service
        self.measured = None
        self.conversation = None
        self.adviser = adviser
        self.keep_buttons = {}
        self.earlier_buttons = {}
        self.recheck = None
        self.delay = 1000
        root.title("POSITRON   /   Workspace")
        root.geometry("1080x710")
        root.minsize(850, 650)
        root.configure(bg=PAPER)
        root.protocol("WM_DELETE_WINDOW", self.close)

        bar = tk.Frame(root, bg=NAVY, padx=26, pady=14)
        bar.pack(fill="x")
        Mark(bar).pack(side="left", padx=(0, 12))
        label(bar, "P O S I T R O N", 15, COLORS["text"], weight="bold").pack(
            side="left"
        )
        label(bar, "  /   Workspace", 16, COLORS["sub"]).pack(side="left")
        self.publish = button(bar, "Save revision", self.save, primary=True)
        self.publish.pack(side="right")
        assistant = button(bar, "Ganglion", self.ganglion)
        assistant.configure(fg=MINT)
        assistant.pack(side="right", padx=(0, 12))
        label(bar, host(), 12, COLORS["sub"], face=MONO).pack(side="right", padx=20)

        side = tk.Frame(root, bg=SIDE, width=337)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        self.stripe = tk.Frame(side, padx=0)
        self.stripe.pack(fill="x")
        monitor = tk.Frame(self.stripe, bg=COLORS["panel"], padx=24, pady=20)
        monitor.pack(fill="x", padx=(3, 0))
        self.now = label(monitor, "NOW", 12, weight="bold", face=MONO)
        self.now.pack(anchor="w")

        def reading():
            title = label(
                monitor, "", 19, COLORS["text"], weight="bold", wraplength=284
            )
            title.pack(anchor="w", pady=(5, 0))
            detail = label(monitor, "", 14, COLORS["sub"], wraplength=284)
            detail.pack(anchor="w", pady=(5, 0))
            return title, detail

        self.state, self.ram = reading()
        tk.Frame(monitor, bg=COLORS["line"], height=1).pack(fill="x", pady=14)
        self.next_label = label(
            monitor, "NEXT", 12, COLORS["info"], weight="bold", face=MONO
        )
        self.next_label.pack(anchor="w")
        self.route, self.reason = reading()
        rail = tk.Frame(side, bg=SIDE, padx=24, pady=19)
        rail.pack(fill="both", expand=True)
        header = tk.Frame(rail, bg=SIDE)
        header.pack(fill="x", pady=(0, 12))
        label(header, "Resources", 22, weight="bold").pack(side="left")
        self.refresh = button(header, "Refresh", self.probe)
        self.refresh.pack(side="right")
        self.rows = {}
        for name, title in NAMES.items():
            rule(rail)
            row = tk.Frame(rail, bg=SIDE)
            row.pack(fill="x", pady=(15, 4))
            label(row, title, 16, weight="bold").pack(side="left")
            toggle = button(row, "Attach", lambda n=name: self.toggle(n))
            toggle.pack(side="right")
            self.earlier_buttons[name] = button(
                row, "Earlier…", lambda n=name: self.earlier(n)
            )
            detail = label(rail, "", 13, DIM, wraplength=276)
            detail.pack(anchor="w", pady=(0, 5))
            actions = tk.Frame(rail, bg=SIDE)
            actions.pack(fill="x", pady=(0, 13))
            load = button(actions, "Open latest", lambda n=name: self.load(n))
            load.pack(side="left")
            keep = button(actions, "Keep when ready", lambda n=name: self.keep(n))
            keep.pack(side="right")
            self.keep_buttons[name] = keep
            self.rows[name] = (toggle, detail, load)
        left = tk.Frame(root, bg=PAPER)
        left.pack(fill="both", expand=True)
        foot = tk.Frame(left, bg=PAPER, padx=32, pady=16)
        foot.pack(side="bottom", fill="x")
        self.count = label(foot, "", 13, DIM)
        self.count.pack(side="right")
        self.feedback = label(foot, "Ready to write", 14, TEAL, wraplength=390)
        self.feedback.pack(side="left", fill="x", expand=True, padx=(0, 14))
        self.feedback.bind(
            "<Configure>", lambda event: self.feedback.configure(wraplength=event.width)
        )
        tk.Frame(left, bg=EDGE, height=1).pack(side="bottom", fill="x")
        toolbar = tk.Frame(left, bg=PAPER)
        toolbar.pack(fill="x", padx=34, pady=(25, 0))
        label(toolbar, "PLAIN TEXT", 12, DIM, face=MONO, weight="bold").pack(
            side="left"
        )
        self.measure = button(toolbar, "Count text", self.stats)
        self.measure.pack(side="left", padx=(20, 0))
        self.providers = {"local": "Local", "hosted": "Hosted", "rv64": "RV64"}
        if service:
            self.providers["service"] = "Service"
        self.provider = tk.Menubutton(
            toolbar,
            bg=SIDE,
            fg=TEAL,
            activebackground="#bce9d3",
            font=(SANS, -14, "bold"),
            indicatoron=False,
            padx=8,
            cursor="hand2",
            takefocus=True,
            relief="flat",
        )
        menu = tk.Menu(self.provider, tearoff=False)
        for name, title in self.providers.items():
            menu.add_command(label=title, command=lambda n=name: self.compute(n))
        self.provider.configure(menu=menu)
        self.provider.pack(side="left", padx=8)
        for title, direction in (("Redo", "Redo"), ("Undo", "Undo")):
            button(
                toolbar, title, lambda d=direction: self.text.event_generate(f"<<{d}>>")
            ).pack(side="right", padx=6)
        results = tk.Frame(left, bg=PAPER)
        results.pack(fill="x", padx=34, pady=(4, 0))
        self.report_button = button(
            results, "Keep counts in folder", lambda: self.keep("folder", counts=True)
        )
        self.report_button.pack(side="right")
        self.result = label(results, "", 13, DIM, wraplength=264)
        self.result.pack(side="left")
        book = tk.Frame(left, bg=PAPER)
        book.pack(fill="both", expand=True, padx=40, pady=(18, 20))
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
        if self.recovery and workspace.restored is not None:
            self.text.insert("1.0", workspace.restored.decode())
            self.text.edit_reset()
            self.feedback.configure(
                text="The file was missing or different. Review the recovered draft."
                if self.recovery.review
                else "Recovered the requested copy. Later edits lived in memory."
            )
        self.text.focus_set()
        root.bind("<Control-s>", lambda _: self.save())
        root.bind("<Control-Shift-S>", lambda _: self.ganglion())
        self.render()
        self.start_next()

    def ganglion(self):
        if self.busy:
            return
        if self.conversation is None:
            from .assistant import Conversation

            self.conversation = Conversation(self)
        self.conversation.show()

    def start_next(self):
        if self.resume:
            self.resume = False
            self.check_copy()
        elif self.starts:
            self.connect(*self.starts.pop(0))
        elif self.initial_provider != "local":
            name, self.initial_provider = self.initial_provider, "local"
            self.compute(name)

    def compute(self, name):
        def ready(_):
            self.measured = None
            self.feedback.configure(text=f"{self.providers[name]} ready to count.")

        self.background(
            f"Checking {self.providers[name]}…",
            lambda: select(self.workspace.statistics, name, self.service),
            ready,
        )

    def stats(self):
        data = self.draft()
        self.measured = None

        def ready(measurement):
            if data != self.draft():
                self.feedback.configure(
                    text="Draft changed. Count again for the latest text."
                )
                return
            plan, counts = measurement
            self.measured = (
                data,
                (
                    f"{self.providers[plan.target]}   ·   "
                    f"{amount(counts.characters, 'character')}   ·   "
                    f"{amount(counts.lines, 'line')}"
                ),
            )
            self.feedback.configure(text=plan.reason)

        self.background(
            "Counting text…", lambda: self.workspace.statistics.measure(data), ready
        )

    def draft(self):
        return self.text.get("1.0", "end-1c").encode()

    def changed(self, _):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            if self.conversation:
                self.conversation.changed()
            self.render()

    def render(self):
        if self.conversation:
            self.conversation.render()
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
        verified = ""
        if self.last and self.last.data == data:
            verified = f"{self.last_path.name[:22] or self.last.source} · r{self.last.revision}"
        w = self.workspace
        summary = report(
            len(data),
            workspace=w,
            names=NAMES,
            verified=verified,
            activity=self.activity,
        )
        self.now.configure(fg=COLORS[summary.tone])
        self.stripe.configure(bg=COLORS[summary.tone])
        self.state.configure(text=summary.now)
        self.ram.configure(text=summary.evidence)
        self.next_label.configure(text="NEXT SAVE" if summary.target else "NEXT")
        self.route.configure(text=summary.next)
        self.reason.configure(
            text=summary.detail.replace("vm ", "RV64 guest ").replace(
                "folder ", NAMES["folder"] + " "
            )
        )
        if self.busy:
            self.result.configure(text="")
            return
        self.render_request(data)
        self.render_counter(data)
        self.render_resources()
        self.publish.configure(text=self.save_action(summary.target))

    def save_action(self, target):
        w = self.workspace
        current = w.deferred or w.pending
        if current and current.product == REPORT:
            return "Check report"
        if w.deferred:
            return "Check queued copy"
        if w.pending:
            return "Check save"
        if target:
            return "Save revision    Ctrl+S"
        return "Check storage" if "folder" in w.stores else "Attach folder"

    def render_request(self, data):
        w = self.workspace
        request = w.deferred
        counting = request and request.product == REPORT
        if request:
            name = next(iter(request.stores))
            self.next_label.configure(text="NEXT")
            self.route.configure(text=f"Recheck {NAMES[name]}")
            which = "this draft" if request.data == data else "the earlier draft"
            if counting:
                self.route.configure(
                    text="Check report" if w.pending else "Keep counts in folder"
                )
                self.reason.configure(
                    text=f"Counts ready for {which}. {progress(request)}."
                )
            elif self.recovery and name == "folder":
                offer = w.offers.get(name)
                if offer and not offer.reopen:
                    self.route.configure(
                        text=f"Waiting for {self.paths[name].name[:20]}"
                    )
                self.reason.configure(
                    text=f"Checking {which} automatically. Only that copy survives a restart."
                )
            else:
                self.reason.configure(
                    text=f"{request.reason}. Auto-check queued for {which}."
                )
        self.report_button.configure(
            text="Stop checks"
            if counting and w.pending
            else "Cancel report"
            if counting
            else "Keep counts in folder",
            state="normal"
            if counting or ("folder" in w.stores and not request and not w.pending)
            else "disabled",
        )

    def render_counter(self, data):
        stats = self.workspace.statistics
        self.provider.configure(text=f"{self.providers[stats.name]}  ▾")
        if self.measured and self.measured[0] == data:
            self.result.configure(text=self.measured[1])
        else:
            self.measured = None
            plan = stats.plan(len(data))
            hint = "Characters and lines" if stats.name == "local" else plan.reason
            if plan.target != stats.name:
                hint = "Counting locally. " + hint
            self.result.configure(text=hint)

    def render_resources(self):
        w = self.workspace
        request = w.deferred
        counting = request and request.product == REPORT
        for name, (toggle, detail, load) in self.rows.items():
            present = name in w.stores
            fixed = self.recovery and name == "folder"
            reserved = request and name in request.stores
            queued = reserved and not counting
            if fixed and self.recovery.review:
                toggle.configure(text="Forget recovery", state="normal")
            else:
                toggle.configure(
                    text="Pinned" if fixed else "Detach" if present else "+ Attach",
                    state="disabled" if reserved or fixed else "normal",
                )
            self.keep_buttons[name].configure(
                text="Stop checks"
                if queued and w.pending
                else "Cancel copy"
                if queued
                else "Keep across restarts"
                if fixed
                else "Keep when ready",
                state="normal"
                if queued or (present and not request and not w.pending)
                else "disabled",
            )
            offer = w.offers.get(name)
            earlier = self.earlier_buttons[name]
            if offer and offer.head is not None and offer.head > 1:
                earlier.pack(side="left", padx=(8, 0))
                earlier.configure(
                    state="disabled" if request or w.pending else "normal"
                )
            else:
                earlier.pack_forget()
            load.configure(
                state="normal"
                if offer and offer.head and not request and not w.pending
                else "disabled"
            )
            if name == "folder" and offer and not offer.reopen:
                info = f"{self.paths[name].name[:22]}   ·   Offline\nRestore the original folder to continue."
            elif offer:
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

    def background(self, activity, action, done, *, settled=None):
        if self.busy:
            return
        self.busy = True
        self.feedback.configure(text=activity, fg=TEAL)
        self.activity = activity
        self.render()
        controls = [
            self.publish,
            self.refresh,
            self.provider,
            self.measure,
            self.report_button,
            *self.keep_buttons.values(),
            *self.earlier_buttons.values(),
        ]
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
            self.activity = ""
            for control in controls:
                control.configure(state="normal")
            try:
                done(future.result())
            except Exception as exc:  # noqa: BLE001 - surface a failed provider without losing edits
                self.feedback.configure(text=str(exc), fg="#a34121")
            if settled:
                settled()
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
        if self.recovery and name == "folder":
            self.background(
                "Removing the recovery record…",
                self.recovery.dismiss,
                lambda _: self.feedback.configure(
                    text="Removed recovery record. Draft unchanged."
                ),
            )
            return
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
        if self.workspace.deferred:
            self.check_copy()
            return
        self.background(
            "Checking providers…",
            self.workspace.refresh,
            lambda _: self.feedback.configure(text="Resources checked."),
        )

    def keep(self, name, *, counts=False):
        if self.busy:
            return
        w = self.workspace
        if w.deferred:
            if (
                counts != (w.deferred.product == REPORT)
                or name not in w.deferred.stores
            ):
                return
            if self.recheck:
                self.root.after_cancel(self.recheck)
                self.recheck = None
            try:
                w.deferred.cancel()
            except OSError as exc:
                self.feedback.configure(text=str(exc))
                self.render()
                return
            self.feedback.configure(text=cancelled(counting=counts, pending=w.pending))
            self.render()
            return
        self.delay = 1000
        if counts:
            keep_report(w, self.draft())
            self.check_copy()
        elif self.recovery and name == "folder":
            data = self.draft()

            def queued(_):
                self.resume = True

            self.background("Recording this copy…", lambda: w.queue(data), queued)
        else:
            Keep(w, self.draft(), (name,), reopen=True)
            self.check_copy()

    def schedule_check(self, request):
        # A failed journal operation can leave the same request active.
        if request and request.active and self.recheck is None:
            self.recheck = self.root.after(self.delay, self.check_copy)
            self.delay = min(15000, self.delay * 2)

    def check_copy(self):
        if self.recheck:
            self.root.after_cancel(self.recheck)
            self.recheck = None
        request = self.workspace.deferred
        if not request:
            return
        if self.busy:
            self.recheck = self.root.after(500, self.check_copy)
            return

        def ready(snapshot):
            if snapshot:
                self.verified(snapshot)
                return
            if request.product == REPORT and request.active:
                self.feedback.configure(
                    text="Checking the counts report automatically."
                )
            else:
                self.feedback.configure(text=request.reason)

        activity = (
            "Checking counts report…"
            if request.product == REPORT
            else "Checking queued copy…"
        )
        advance = request.advance
        conversation = getattr(self, "conversation", None)
        if conversation and conversation.owner.job is request:
            draft = self.draft()

            def advance():
                return conversation.owner.wake(draft)

        self.background(
            activity,
            advance,
            ready,
            settled=lambda: self.schedule_check(request),
        )

    def verified(self, snapshot):
        if not snapshot:
            self.feedback.configure(text="No matching revision found. Draft retained.")
            return
        if self.conversation:
            self.conversation.owner.remember(snapshot)
        if snapshot.product == REPORT:
            self.feedback.configure(
                text=f"Counts verified in {NAMES[snapshot.source]} revision {snapshot.revision}."
            )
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
        if self.workspace.deferred:
            self.check_copy()
        elif self.workspace.pending:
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

    def earlier(self, name):
        maximum = self.workspace.offers[name].head - 1
        revision = simpledialog.askinteger(
            "Open earlier revision",
            f"{NAMES[name]}  ·  Choose a revision from 1 to {maximum}",
            minvalue=1,
            maxvalue=maximum,
            initialvalue=maximum,
            parent=self.root,
        )
        if revision is not None:
            self.load(name, revision)

    def load(self, name, revision=None):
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
            "Reading revision…", lambda: self.workspace.load(name, revision), replace
        )

    def dirty(self):
        return self.draft() != (self.last.data if self.last else b"")

    def close(self):
        if self.busy:
            self.feedback.configure(text="Wait for the operation before closing.")
            return
        # A modal question runs a nested Tk loop. Do not dispatch a queued
        # write while the user is deciding whether to abandon it.
        if self.recheck:
            self.root.after_cancel(self.recheck)
            self.recheck = None
        if (
            self.dirty() or self.workspace.pending or self.workspace.deferred
        ) and not messagebox.askyesno(
            "Leave workspace",
            "Only the requested copy can be recovered. Close and discard later edits?"
            if self.recovery and self.recovery.current
            else "Close with unsaved text or an unfinished request?",
            parent=self.root,
        ):
            if self.workspace.deferred:
                self.recheck = self.root.after(self.delay, self.check_copy)
            return
        self.worker.shutdown()
        self.root.destroy()
