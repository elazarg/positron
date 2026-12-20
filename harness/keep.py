"""One in-memory request for a verified copy. The workspace serializes all calls."""

from dataclasses import dataclass

from harness.ganglion import Action, Worker
from harness.workspace import Snapshot, Workspace


@dataclass(frozen=True)
class Proposal:
    action: Action
    head: int


class Keep:
    """Bind the allowed provider instances and the requested bytes just once."""

    def __init__(self, workspace: Workspace, data: bytes, allowed, *, record=None):
        if workspace.pending or workspace.deferred:
            raise ValueError("Another save is in progress")
        self.stores = {name: workspace.stores[name] for name in allowed}
        if not self.stores:
            raise ValueError("Select a destination")
        self.workspace = workspace
        self.data = bytes(data)
        self.worker = Worker()
        self.generation = 1
        self.record = record
        self.status, self.reason = "waiting", "Check storage"
        self.result: Snapshot | None = None
        self._proposal = None
        self._different = {}
        self._unreadable = set()
        workspace.deferred = self

    @property
    def active(self):
        return self.workspace.deferred is self

    def replace(self, worker):
        self._proposal = None
        self.worker = worker
        self.generation += 1

    def _finish(self, status, reason):
        self._proposal = None
        self.workspace.deferred = None
        self.status, self.reason = status, reason

    def cancel(self):
        if self.active:
            # Any uncertain attempt stays with Workspace for manual Check save.
            self._finish("cancelled", "Stopped automatic checks")

    def _verified(self, snapshot):
        self.result = snapshot
        self._finish("verified", f"{snapshot.source} revision {snapshot.revision}")

    def propose(self) -> Proposal | None:
        self._proposal = None
        if not self.active:
            return None
        w = self.workspace
        known = {"draft"}
        offers = []
        heads = {}
        reasons = []
        for name, store in self.stores.items():
            if w.pending and name != w.pending.source:
                continue
            if w.stores.get(name) is not store:
                reasons.append(f"{name} attachment changed")
                continue
            if name in self._unreadable:
                reasons.append(f"{name} read unavailable")
                continue
            attempt = f"attempt/{name}"
            if w.pending:
                known.add(attempt)
                heads[name] = w.pending.revision
            else:
                offer = w.observe(name)
                if offer is None:
                    reasons.append(f"{name} unavailable")
                    continue
                heads[name] = offer.head
                if offer.head and self._different.get(name) != offer.head:
                    offers.append(Action("read", name, "draft", "copy"))
                    continue
                why = offer.objection(len(self.data))
                if why:
                    reasons.append(f"{name} unavailable ({why})")
                    continue
                offers.append(Action("append", name, "draft", attempt))
            offers.append(Action("check", name, attempt, "copy"))

        step = self.worker.choose("copy", known.copy(), offers.copy())
        if step is None:
            self.reason = ". ".join(reasons) or "No eligible operation"
            return None
        if step not in offers or step.requires not in known:
            raise ValueError("Worker proposed an unavailable operation")
        self._proposal = Proposal(step, heads[step.source])
        return self._proposal

    def apply(self, proposal) -> bool:
        """Accept a proposal once and only for the observation that produced it."""
        if proposal is None or proposal is not self._proposal or not self.active:
            return False
        self._proposal = None
        w = self.workspace
        step, head = proposal.action, proposal.head
        name = step.source
        store = self.stores[name]
        if w.stores.get(name) is not store:
            self.reason = f"{name} attachment changed"
            return False
        if step.operation == "check":
            try:
                verified = w.reconcile(owner=self)
            except (OSError, ValueError, RuntimeError):
                if w.pending:
                    self.status, self.reason = "unknown", "Waiting for readback"
                else:
                    self._finish("conflict", "Revision differs. Draft retained.")
                return False
            if verified is None:
                self._finish("missing", "No revision found. Draft retained.")
                return False
            self._verified(verified)
        elif step.operation == "read":
            try:
                latest = store.read(head)
            except (OSError, ValueError, RuntimeError):
                self._unreadable.add(name)
                return True
            if latest == self.data:
                self._verified(Snapshot(name, head, self.data))
            else:
                self._different[name] = head
        else:
            offer = w.observe(name)
            if not offer or offer.head != head or offer.objection(len(self.data)):
                self.reason = f"{name} offer changed"
                return False
            self.status, self.reason = "unknown", "Awaiting readback"
            try:
                w.dispatch(Snapshot(name, head + 1, self.data), owner=self)
            except (OSError, ValueError, RuntimeError):
                return False
        return True

    def advance(self):
        """One event. Stop on missing evidence. Never loop on a failed operation."""
        self._different.clear()
        self._unreadable.clear()
        # One head comparison per provider, one publication and one readback.
        for _ in range(len(self.stores) + 2):
            if not self.active:
                break
            proposal = self.propose()
            progressed = self.apply(proposal)
            if self.record:
                step = proposal.action if proposal else None
                observed = self.status
                if progressed and self.active:
                    observed = step.produces
                    if step.operation == "read":
                        observed = (
                            "unavailable"
                            if step.source in self._unreadable
                            else "different"
                        )
                self.record(
                    {
                        "worker": self.generation,
                        "operation": step.operation if step else "wait",
                        "source": step.source if step else None,
                        "expected": step.produces if step else None,
                        "observed": observed,
                    }
                )
            if not progressed:
                break
        return self.result
