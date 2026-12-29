"""The editor owns a standing copy request and the separate restart question.

Only the owner thread calls these methods. A worker may take its time answering
a detached frame. It has no access through this interface to document bytes,
paths, store instances or the authority to create a new request.
"""

from __future__ import annotations

import secrets
from copy import deepcopy
from dataclasses import asdict, dataclass
from time import monotonic
from typing import Literal

from harness import counts
from harness.adviser import AdviserError
from harness.ganglion import Worker
from harness.keep import Keep
from harness.workspace import Snapshot, Workspace, local_counts
from harness.workspace_worker import Local, choice


@dataclass(frozen=True)
class Reading:
    state: str
    now: str
    evidence: str
    next: str


@dataclass(frozen=True)
class View:
    """Private to the editor. Editing or reselecting advances the revision."""

    revision: int
    draft: bytes
    selected: Literal["draft", "counts"] | None
    counts_visible: bool

    @property
    def visible(self):
        return ["draft", "counts"] if self.counts_visible else ["draft"]


class Operator:
    """One owner per running editor. Keep still serializes and verifies effects."""

    def __init__(self, workspace: Workspace, where: str, *, worker=None, operator=None):
        self.workspace, self.where = workspace, where
        self.operator = operator or secrets.token_hex(8)
        self.boot = secrets.token_hex(8)
        self.worker = worker or Local()
        self.generation = 1
        self.goal = None
        self.words = ""
        self.history = []
        self.turn = None
        self.view = None
        self.target = None
        self.store = None
        self.proposed = None
        self.job = None
        self.last = None
        self.last_store = None
        self.reason = ""
        self.fallback = False
        self.changed = None
        self.observations = []
        self.attempt = workspace.pending
        self.receipt = None
        # A Linux recovery journal carries a bound copy and possibly its
        # slot. It supplies neither the prior conversation nor a new grant.
        restored = getattr(workspace, "restored", None)
        job = workspace.deferred
        if (
            restored is not None
            and job
            and job.data == restored
            and job.product == "draft"
            and list(job.stores) == ["folder"]
        ):
            self.goal = secrets.token_hex(12)
            self.target, self.store = "folder", job.stores["folder"]
            self.history = [{"recovered": "draft"}]
            self._bind(job)

    def replace(self, worker):
        """Revoke outstanding suggestions. Preserve the owner's verified facts."""
        self.worker = worker
        self.generation += 1
        self.turn = self.proposed = None
        if self.job and self.job.active:
            self.job.replace(_Route(self))
        elif self.view:
            self.reason = "Request a fresh suggestion"

    def prediction(self):
        """Describe the owner's exact comparison without exporting the bytes."""
        w = self.workspace
        item = w.pending
        if item is None:
            return None
        return {
            "source": item.source,
            "revision": item.revision,
            "product": item.product,
            "compare": "exact bytes",
            "reopen": w.readback.reopen,
        }

    def _frame(self, tool):
        w = self.workspace
        offer = w.offers.get(self.target)
        pending = w.pending
        result = self.receipt
        return {
            "v": 1,
            "turn": secrets.token_hex(12),
            "tool": tool,
            "operator": self.operator,
            "workspace": self.where,
            "boot": self.boot,
            "worker": self.generation,
            "request": self.goal,
            "words": self.words,
            "conversation": deepcopy(self.history),
            "recent": deepcopy(self.observations[-4:]),
            "destination": self.target,
            "offer": None
            if not offer or w.stores.get(self.target) is not self.store
            else {
                "head": offer.head,
                "age_ms": int((monotonic() - w.observed_at[self.target]) * 1000),
                "reopen": offer.reopen,
                # A cached offer can predate the attempted append. Only
                # reconcile can answer for the outstanding publication.
                "settled": None if pending else offer.settled,
                "remaining": offer.remaining,
                "max_bytes": offer.max_bytes,
            },
            "attempt": pending.revision if pending else None,
            "prediction": self.prediction(),
            "returned": w.readback.returned if pending else None,
            "observation": w.readback.observation if pending else None,
            "verified": result.revision if result else None,
            "draft_changed": self.changed,
            "restart": "Verify the current draft separately",
        }

    def request(self, words: str, view: View, target: str):
        """Ask about the object to keep. This alone can never dispatch a write."""
        if self.view or self.workspace.pending or self.workspace.deferred:
            raise ValueError("Finish or cancel the current request first")
        if not words.strip() or len(words.encode()) > 1024:
            raise ValueError("Use a question of 1 to 1024 bytes")
        if view.selected is not None and view.selected not in view.visible:
            raise ValueError("Choose an item that is visible")
        if target not in self.workspace.stores:
            raise ValueError("Attach the destination first")
        self.goal = secrets.token_hex(12)
        self.words = words
        self.history = []
        self.observations.clear()
        self.attempt = self.receipt = None
        self.changed = None
        self.view = view
        self.target, self.store = target, self.workspace.stores[target]
        self.job = self.proposed = None
        self.fallback = False
        return self.question()

    def question(self):
        if not self.view:
            raise ValueError("No open question")
        self.reason = "Waiting for a suggestion"
        self.proposed = None
        frame = self._frame("resolve")
        self.turn = frame["turn"]
        frame.update(
            revision=self.view.revision,
            selected=self.view.selected,
            visible=self.view.visible,
            choices=self._choices(),
        )
        return frame

    def _choices(self):
        offered = [*self.view.visible, "ask"]
        if not self.history:
            offered.append("count")
        return offered

    def current(self, view):
        w = self.workspace
        return (
            self.view is not None
            and self.view == view
            and w.stores.get(self.target) is self.store
            and not w.pending
            and not w.deferred
        )

    def answer(self, frame, reply, view):
        """Consume one proposal. A count is a read-only tool with one follow-up."""
        if self.turn is None or frame.get("turn") != self.turn:
            return "stale"
        self.turn = None
        if not self.current(view):
            self.invalidate()
            return "stale"
        try:
            proposed = choice(
                {"turn": frame["turn"], "choices": self._choices()}, reply
            )
        except AdviserError:
            self.reason = "No answer. Choose the copy yourself or ask again."
            return "unavailable"
        if proposed == "count":
            self.history.append({"count": asdict(local_counts(view.draft))})
            return "observe"
        if proposed == "ask":
            self.reason = "Which item should I keep?"
            return "ask"
        self.proposed = proposed
        self.reason = f"Suggested {proposed}. Confirm the item to keep."
        return proposed

    def invalidate(self):
        if self.view:
            self.view = self.turn = self.proposed = None
            self.reason = "The selection or destination changed. Ask again."

    def confirm(self, request, role: str, view: View):
        """The user chooses the object. The worker never chooses a destination."""
        if request != self.goal:
            raise ValueError("This request is out of date")
        if not self.current(view):
            self.invalidate()
            raise ValueError("This request is out of date")
        if role not in view.visible:
            raise ValueError("Choose a visible item")
        w = self.workspace
        if role == "counts":
            job = Keep(
                w,
                view.draft,
                (self.target,),
                product=counts.REPORT,
                computations=(counts.local(),),
                reopen=True,
            )
        elif self.target == "folder" and hasattr(w, "queue"):
            job = w.queue(view.draft)
        else:
            job = Keep(w, view.draft, (self.target,), reopen=True)
        self.history.append({"confirmed": role, "revision": view.revision})
        self.view = self.proposed = self.turn = None
        self._bind(job)
        return job

    def _bind(self, job):
        self.job = job
        self.reason = ""
        job.record = self._observe
        job.replace(_Route(self))

    def _observe(self, observation):
        # Keep counts its own route changes, including the initial bind.
        # The synchronous editor history uses the same clock as _frame.
        row = observation | {"worker": self.generation}
        self.observations = [*self.observations[-3:], row]
        if self.workspace.pending:
            self.attempt = self.workspace.pending
        if self.job.result:
            self.remember(self.job.result)

    def wake(self, draft: bytes):
        """Advance only the bound task, even if its conversation is closed."""
        if not self.job or not self.job.active:
            return None
        self.changed = self.job.data != draft
        return self.job.advance()

    def cancel(self):
        if self.job and self.job.active:
            self.job.cancel()
        self.view = self.proposed = self.turn = None
        self.reason = "Stopped. Verify any pending revision before saving again."

    def remember(self, snapshot: Snapshot):
        if snapshot is self.attempt or (self.job and snapshot is self.job.result):
            self.receipt = snapshot
        if snapshot.product == "draft":
            self.last = snapshot
            self.last_store = self.workspace.stores.get(snapshot.source)

    def copy(self):
        w = self.workspace
        if w.pending:
            return Reading(
                "unknown",
                "Copy may still finish"
                if w.readback.observation == "in progress"
                else "Copy unverified",
                f"{w.pending.source} revision {w.pending.revision}",
                "Check the same revision",
            )
        if self.view:
            return Reading("paused", "Choose a copy", self.reason, "Confirm an item")
        job = self.job
        if job and job.active:
            return Reading("blocked", "Copy queued", job.reason, "Check the same store")
        if w.deferred:
            return Reading("blocked", "Copy queued", w.deferred.reason, "See Resources")
        if self.receipt:
            item = self.receipt
            name = "Counts" if item.product == counts.REPORT else "Draft"
            return Reading(
                "passed",
                f"{name} verified",
                f"{item.source} revision {item.revision}",
                "Check current edits",
            )
        if job:
            return Reading("paused", "Copy stopped", job.reason, "Review the draft")
        return Reading(
            "paused",
            "No copy requested",
            self.reason or "Choose a draft or its counts",
            "Ask Ganglion",
        )

    def restart(self, draft: bytes, *, recheck=False):
        """Answer only for this draft. Recheck on request before relying on it."""
        w = self.workspace
        if self.view or w.deferred or w.pending:
            return Reading(
                "blocked",
                "Request unfinished",
                "Work still in memory",
                "Finish the copy first",
            )
        item = self.last
        if item is None or item.data != draft:
            return Reading(
                "blocked",
                "Edits in memory",
                "Later changes unsaved" if item else "Draft unverified",
                "Save or discard edits",
            )
        if w.stores.get(item.source) is self.last_store and self.last_store is not None:
            if recheck:
                try:
                    found = w.load(item.source, item.revision)
                    if w.offers[item.source].reopen and found.data == draft:
                        return Reading(
                            "passed",
                            "Current draft read",
                            f"{item.source} revision {item.revision}",
                            "Draft can be reopened",
                        )
                except (OSError, RuntimeError, ValueError):
                    pass
            else:
                return Reading(
                    "paused",
                    "Last copy matches",
                    f"{item.source} revision {item.revision}",
                    "Check before closing",
                )
        return Reading(
            "unknown",
            "Readback unavailable",
            "Keep the editor open",
            "Check original store",
        )


class _Route:
    """The small planner can continue an already confirmed task offline."""

    def __init__(self, owner):
        self.owner = owner

    def choose(self, goal, known, offers):
        owner = self.owner
        frame = owner._frame("route")
        frame.update(
            goal=goal,
            known=sorted(known),
            offers=[asdict(step) for step in offers],
            choices=["wait"]
            + [str(i) for i, step in enumerate(offers) if step.requires in known],
        )
        try:
            expected = {"turn": frame["turn"], "choices": tuple(frame["choices"])}
            pick = choice(expected, owner.worker.respond(frame))
        except AdviserError:
            owner.fallback = True
            return Worker().choose(goal, known, offers)
        return None if pick == "wait" else offers[int(pick)]
