"""One snapshot and one desired result. The workspace serializes all calls."""

from collections.abc import Callable
from dataclasses import dataclass

from harness.ganglion import Action, Worker
from harness.workspace import Snapshot, Workspace


@dataclass(frozen=True)
class Computation:
    """A pure, checked operation on draft bytes. Returning bytes certifies its result."""

    source: str
    product: str
    available: Callable[[int], bool]
    compute: Callable[[bytes], bytes]

    @property
    def action(self):
        return Action("compute", self.source, "draft", self.product)

    def accepts(self, size):
        try:
            return self.available(size)
        except (ValueError, OSError, RuntimeError):
            return False


def derived(name):
    # The workspace supplies the initial, pending and terminal facts itself.
    return bool(name) and name not in ("draft", "copy") and "/" not in name


@dataclass(frozen=True)
class Proposal:
    action: Action
    head: int


class Keep:
    """Bind the allowed provider instances and the requested bytes just once."""

    def __init__(
        self,
        workspace: Workspace,
        data: bytes,
        allowed,
        *,
        record=None,
        product="draft",
        computations=(),
        reopen=False,
    ):
        """Use allowed=None for a computation with no publication effect."""
        if workspace.pending or workspace.deferred:
            raise ValueError("Another save is in progress")
        if product != "draft" and not derived(product):
            raise ValueError("Invalid product")
        self.stores = {name: workspace.stores[name] for name in allowed or ()}
        if not self.stores and (allowed is not None or product == "draft"):
            raise ValueError("Select a destination")
        self.computations = {}
        for item in computations:
            if item.action in self.computations or not derived(item.product):
                raise ValueError("Ambiguous computation")
            self.computations[item.action] = item
        self._failed = set()
        self.product = product
        self.reopen = reopen
        self.workspace = workspace
        self.data = bytes(data)
        self.outputs = {"draft": self.data}
        self.worker = Worker()
        self.generation = 1
        self.record = record
        self.status, self.reason = "waiting", "Check storage"
        self.result: Snapshot | bytes | None = None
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
        known = set(self.outputs)
        offers = []
        if not w.pending and self.product not in known:
            offers.extend(
                action
                for action, item in self.computations.items()
                if action.produces == self.product
                and action not in self._failed
                and item.accepts(len(self.data))
            )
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
                if offer is None or offer.head is None:
                    reasons.append(f"{name} unavailable")
                    continue
                if self.reopen and not offer.reopen:
                    reasons.append(
                        f"{name} cannot promise access from a fresh workspace"
                    )
                    continue
                heads[name] = offer.head
                if offer.head and self._different.get(name) != offer.head:
                    offers.append(Action("read", name, self.product, "copy"))
                    continue
                # Replan with the actual output size after a computation.
                why = offer.objection(len(self.outputs.get(self.product, b"")))
                if why:
                    reasons.append(f"{name} unavailable ({why})")
                    continue
                offers.append(Action("append", name, self.product, attempt))
            offers.append(Action("check", name, attempt, "copy"))

        goal = "copy" if self.stores else self.product
        step = self.worker.choose(goal, known.copy(), offers.copy())
        if step is None:
            if self.product not in known and not any(
                step.operation == "compute" for step in offers
            ):
                reasons.append(f"No provider for {self.product}")
            self.reason = ". ".join(reasons) or "No eligible operation"
            return None
        if step not in offers or step.requires not in known:
            raise ValueError("Worker proposed an unavailable operation")
        self._proposal = Proposal(step, heads.get(step.source, 0))
        return self._proposal

    def apply(self, proposal) -> bool:
        """Accept a proposal once and only for the observation that produced it."""
        if proposal is None or proposal is not self._proposal or not self.active:
            return False
        self._proposal = None
        w = self.workspace
        step, head = proposal.action, proposal.head
        name = step.source
        if step.operation == "compute":
            item = self.computations[step]
            try:
                value = (
                    item.compute(self.data) if item.accepts(len(self.data)) else None
                )
            except (ValueError, OSError, RuntimeError):
                value = None
            if not isinstance(value, bytes):
                self._failed.add(step)
                return True
            self.outputs[item.product] = value
            if not self.stores:
                self.result = value
                self._finish("verified", name)
            return True
        payload = self.outputs[self.product]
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
            if self.reopen:
                current = w.observe(name)
                if not current or not current.reopen:
                    self._unreadable.add(name)
                    return True
            try:
                latest = store.read(head)
            except (OSError, ValueError, RuntimeError):
                self._unreadable.add(name)
                return True
            if latest == payload:
                self._verified(Snapshot(name, head, payload, self.product))
            else:
                self._different[name] = head
        else:
            offer = w.observe(name)
            if (
                not offer
                or offer.head != head
                or offer.objection(len(payload))
                or (self.reopen and not offer.reopen)
            ):
                self.reason = f"{name} offer changed"
                return False
            self.status, self.reason = "unknown", "Awaiting readback"
            try:
                w.dispatch(
                    Snapshot(name, head + 1, payload, self.product),
                    owner=self,
                    reopen=self.reopen,
                )
            except (OSError, ValueError, RuntimeError):
                return False
        return True

    def advance(self):
        """One event. Stop on missing evidence. Never loop on a failed operation."""
        self._different.clear()
        self._unreadable.clear()
        self._failed.clear()
        # One try per pure provider, one head comparison per store, one
        # publication and one readback. No retries of an uncertain write.
        for _ in range(len(self.computations) + len(self.stores) + 2):
            if not self.active:
                break
            proposal = self.propose()
            progressed = self.apply(proposal)
            if self.record:
                step = proposal.action if proposal else None
                observed = self.status
                if progressed and self.active:
                    observed = step.produces
                    if step in self._failed:
                        observed = "unavailable"
                    elif step.operation == "read":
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
