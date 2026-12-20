"""One editable note. No platform imports or machine-specific save paths."""

from contextlib import ExitStack
from dataclasses import dataclass
from time import monotonic
from typing import Protocol


@dataclass(frozen=True)
class Offer:
    """Observed limits on adding a single immutable revision."""

    # Zero means an observed empty store. None means we could not look.
    head: int | None
    max_bytes: int | None
    remaining: int | None
    evidence: str
    # A fresh workspace can attach this same store and address its revisions.
    reopen: bool = False
    # The observed head includes all effects of earlier puts on this attachment.
    # Synchronous providers promise this even after an exception. An asynchronous
    # provider must withhold it until no earlier put can publish after the probe.
    settled: bool = True

    def require_head(self) -> int:
        if self.head is None:
            raise ValueError(self.evidence or "Revision history unavailable")
        return self.head

    def objection(self, size: int) -> str:
        if self.settled is not True:
            return "an earlier publication can still finish"
        if self.head is None:
            return "revision history unavailable"
        if self.remaining == 0:
            return "no writable slots"
        if self.max_bytes is not None and size > self.max_bytes:
            return f"{size} bytes exceed the {self.max_bytes} byte limit"
        return ""


class Store(Protocol):
    def probe(self) -> Offer: ...
    def read(self, revision: int) -> bytes: ...
    def put(self, revision: int, data: bytes) -> None: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class Plan:
    target: str | None
    reason: str


@dataclass(frozen=True)
class Counts:
    characters: int
    lines: int


def local_counts(data: bytes) -> Counts:
    """Count Unicode scalar values and LF-terminated or final nonempty lines."""
    return Counts(
        len(data.decode()),
        data.count(b"\n") + int(bool(data) and not data.endswith(b"\n")),
    )


@dataclass(frozen=True)
class StatsOffer:
    max_bytes: int
    evidence: str


class Counter(Protocol):
    def probe(self) -> StatsOffer: ...
    def count(self, data: bytes) -> Counts: ...
    def close(self) -> None: ...


class Statistics:
    """One optional service, independent of storage and the live editor."""

    def __init__(self):
        self.name = "local"
        self.provider: Counter | None = None
        self.offer: StatsOffer | None = None

    def attach(self, name: str, provider: Counter) -> None:
        """Test the replacement with public samples before sending it a note."""
        try:
            offer = provider.probe()
            sample = "A\n€".encode()
            if not name or name == "local" or offer.max_bytes < len(sample):
                raise ValueError("Invalid statistics offer")
            for data in (b"", sample):
                if provider.count(data) != local_counts(data):
                    raise ValueError("Statistics probe disagreed with local counts")
        except BaseException:
            provider.close()
            raise
        previous = self.provider
        self.provider, self.name, self.offer = provider, name, offer
        if previous:
            previous.close()

    def close(self) -> None:
        previous = self.provider
        self.provider, self.name, self.offer = None, "local", None
        if previous:
            previous.close()

    def plan(self, size: int) -> Plan:
        if not self.offer:
            return Plan("local", "In this process")
        limit = self.offer.max_bytes
        if size > limit:
            return Plan(
                "local", f"{size} bytes exceed the {self.name} limit of {limit}"
            )
        return Plan(self.name, f"{self.offer.evidence} · {limit} byte limit")

    def measure(self, data: bytes) -> tuple[Plan, Counts]:
        plan = self.plan(len(data))
        expected = local_counts(data)
        if plan.target == "local":
            return plan, expected
        assert self.provider is not None
        try:
            result = self.provider.count(data)
            if result != expected:
                raise ValueError("Statistics disagreed with local counts")
        except Exception:
            self.close()
            raise
        return plan, result


@dataclass(frozen=True)
class Snapshot:
    source: str
    revision: int
    data: bytes
    # The current request knows what it published. Reopened text has no
    # such metadata and becomes a new editable draft.
    product: str = "draft"


@dataclass
class Readback:
    """Evidence for the pending snapshot. A returned put never proves a match."""

    reopen: bool
    returned: bool = False
    observation: str = "unchecked"


class Workspace:
    """The editor owns the draft. One operator serializes service calls."""

    def __init__(self):
        self.statistics = Statistics()
        self.stores: dict[str, Store] = {}
        self.offers: dict[str, Offer] = {}
        self.observed_at: dict[str, float] = {}
        self.failures: dict[str, str] = {}
        self.pending: Snapshot | None = None
        self.readback = Readback(False)
        self.deferred = None

    def attach(self, name: str, store: Store) -> Offer:
        """Take ownership even on failure. Never replace a working store implicitly."""
        try:
            if name in self.stores:
                raise ValueError(f"{name} is already attached")
            offer = store.probe()
        except BaseException:
            store.close()
            raise
        self.stores[name] = store
        self._observed(name, offer)
        return offer

    def detach(self, name: str) -> None:
        if self.pending and self.pending.source == name:
            raise ValueError("Save outcome unknown. Reconcile it before detaching.")
        self.offers.pop(name, None)
        self.observed_at.pop(name, None)
        self.failures.pop(name, None)
        self.stores.pop(name).close()

    def close(self) -> None:
        if self.deferred:
            self.deferred.cancel()
        with ExitStack() as stack:
            stack.callback(self.statistics.close)
            while self.stores:
                _, store = self.stores.popitem()
                stack.callback(store.close)
            self.offers.clear()
            self.observed_at.clear()
            self.failures.clear()

    def _observed(self, name, offer):
        self.offers[name] = offer
        self.observed_at[name] = monotonic()
        self.failures.pop(name, None)
        return offer

    def observe(self, name: str) -> Offer | None:
        try:
            return self._observed(name, self.stores[name].probe())
        except (OSError, ValueError, RuntimeError) as exc:
            self.offers.pop(name, None)
            self.observed_at.pop(name, None)
            self.failures[name] = str(exc)
            return None

    def refresh(self) -> None:
        for name in self.stores:
            self.observe(name)

    def plan(self, size: int) -> Plan:
        if self.pending:
            return Plan(
                None,
                f"Check {self.pending.source} revision {self.pending.revision} first",
            )
        reasons = []
        for name in reversed(self.stores):
            if name in self.failures:
                reasons.append(f"{name} did not respond")
                continue
            why = self.offers[name].objection(size)
            if not why:
                reasons.append(f"{name} can hold {size} bytes")
                return Plan(name, ". ".join(reasons))
            reasons.append(f"{name} unavailable ({why})")
        return Plan(None, ". ".join(reasons) or "Attach storage to keep a copy")

    def load(self, name: str, revision: int | None = None) -> Snapshot:
        store = self.stores[name]
        offer = self._observed(name, store.probe())
        head = offer.require_head()
        number = head if revision is None else revision
        if not 1 <= number <= head:
            raise ValueError(f"No such revision. {name} has {head}.")
        return Snapshot(name, number, store.read(number))

    def reconcile(self, *, owner=None) -> Snapshot | None:
        """Read the exact pending slot before allowing any further publication."""
        if self.deferred is not owner:
            raise ValueError("A different request owns this save")
        item = self.pending
        if not item:
            return None
        self.readback.observation = "unavailable"
        current = self._observed(item.source, self.stores[item.source].probe())
        if current.settled is not True:
            self.readback.observation = "in progress"
            raise ValueError("An earlier publication can still finish")
        head = current.require_head()
        if self.readback.reopen and not current.reopen:
            raise ValueError("Cannot confirm access from a fresh workspace")
        if head < item.revision:
            self.readback.observation = "missing"
            self.pending = None
            return None
        if self.stores[item.source].read(item.revision) != item.data:
            self.readback.observation = "different"
            self.pending = None
            raise ValueError("Another version occupies this slot. Draft retained.")
        self.readback.observation = "match"
        self.pending = None
        return item

    def hold(self, item: Snapshot, *, owner=None, reopen=False) -> None:
        """Remember an attempted slot, including one restored by the owner."""
        if self.pending or self.deferred is not owner:
            raise ValueError("Another save is in progress")
        self.pending = item
        self.readback = Readback(reopen)

    def dispatch(self, item: Snapshot, *, owner=None, reopen=False) -> None:
        """Keep the exact attempted slot even when the provider never replies."""
        self.hold(item, owner=owner, reopen=reopen)
        self.stores[item.source].put(item.revision, item.data)
        self.readback.returned = True

    def save(self, data: bytes, *, expected: str | None = None) -> Snapshot:
        if self.deferred:
            raise ValueError("Finish or cancel the queued copy first")
        if self.pending:
            raise ValueError(self.plan(len(data)).reason)
        self.refresh()
        plan = self.plan(len(data))
        if plan.target is None:
            raise ValueError(plan.reason)
        if expected is not None and plan.target != expected:
            raise ValueError("Destination changed. Review the next save and try again.")
        name = plan.target
        store, head = self.stores[name], self.offers[name].require_head()
        if head and store.read(head) == data:
            return Snapshot(name, head, data)
        try:
            self.dispatch(Snapshot(name, head + 1, data))
            verified = self.reconcile()
        except Exception as exc:
            raise RuntimeError(f"Save unverified on {name}. {exc}") from exc
        if verified is None:
            raise RuntimeError(f"Missing revision on {name}. Draft retained.")
        return verified
