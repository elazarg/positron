"""Learn from served requests. A change only ever affects the next call."""
from collections import OrderedDict
from dataclasses import dataclass
import json
import operator
import os
import secrets
import stat
from statistics import median
import time

from .decisions import Failure, MASK, build, check, evaluate

WINDOW = 8
DRIVE = {"direct": (0, 0), "folded": (0, 9), "ready-direct": (0, 0), "ready-folded": (0, 9)}
DECISIONS = {"fresh": (0, 0), "resident": (0, 0), "spin": (25, 0), "memo": (0, 32)}


def validate(layer, proposal):
    """A slow worker can add a strategy. It cannot select the winner."""
    if type(proposal) is not dict or set(proposal) != {"spin_us", "cache"}:
        raise ValueError("Expected spin_us and cache")
    spin, cache = proposal["spin_us"], proposal["cache"]
    if type(spin) is not int or not 0 <= spin <= 100:
        raise ValueError("Expected a spin limit of 0–100 microseconds")
    limit = 32 if layer == "drive" else 128
    if type(cache) is not int or not 0 <= cache <= limit:
        raise ValueError(f"Expected cache in 0–{limit}")
    return spin, cache


def offered(path, layer):
    # One atomic, local, bounded message. A hung or absent worker cannot
    # hold a request open. Never follow a link or wait on a FIFO.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Expected a regular file")
        data = os.read(fd, 257)
        if len(data) > 256:
            raise ValueError("Proposal exceeds 256 bytes")
        return validate(layer, json.loads(data))
    finally:
        os.close(fd)


@dataclass
class Estimate:
    cost: int = 0
    visits: int = 0
    last: int = 0

    def update(self, cost, tick):
        self.cost = (self.cost + cost) // 2 if self.visits else cost
        self.visits += 1
        self.last = tick


class Bandit:
    """Tabular contextual bandit with periodic exploration and recency weighting."""

    def __init__(self, layer, report, folder=None):
        self.layer, self.report = layer, report
        self.profiles = (DRIVE if layer == "drive" else DECISIONS).copy()
        self.active = self.original = next(iter(self.profiles))
        self.token = secrets.token_hex(12)
        self.inbox = folder / (".opt-" + self.token) if folder else None
        self.models = {}
        self.calls = self.hits = self.windows = 0
        self.rejected = set()
        self._reset()

    @property
    def settings(self):
        return self.profiles[self.active]

    def listen(self):
        if self.inbox is None:
            return {}
        try:
            proposal = offered(self.inbox, self.layer)
        except (OSError, ValueError):
            self.inbox = None
            return dict(admission="invalid")
        if proposal is None:
            return dict(accepting=True)
        self.inbox = None
        self.add(proposal)
        return dict(admission="accepted", spin_us=proposal[0], cache=proposal[1])

    def add(self, proposal):
        if "advisor" in self.profiles:
            raise ValueError("Already advised")
        self.profiles["advisor"] = proposal
        for model in self.models.values():
            model["advisor"] = Estimate()

    def _reset(self):
        self.keys = set()
        self.elapsed = []
        self.cpu = self.saved = self.excess = 0

    def reject(self):
        # Exclude a faulty path for the rest of this binding. Never train on a retry.
        self.rejected.add(self.active)
        self.report(dict(layer=self.layer, event="rejected", calls=self.calls + 1,
                         profile=self.active, next=self.original))
        self.active = self.original
        self._reset()

    def record(self, key, start, cpu, hit, polls=0):
        self.elapsed.append(time.monotonic_ns() - start)
        self.cpu += time.thread_time_ns() - cpu
        self.keys.add(key)
        self.excess += max(0, polls - 500_000)
        self.calls += 1
        self.hits += int(hit)
        self.saved += int(hit)
        if len(self.elapsed) != WINDOW:
            return

        advice = self.listen()
        trial = self.choose(len(self.keys), int(median(self.elapsed)), self.cpu // WINDOW, self.excess)
        self.report(dict(layer=self.layer, token=self.token, **advice, calls=self.calls, hits=self.saved,
                         max_ns=max(self.elapsed), **trial))
        self._reset()

    def choose(self, distinct, latency, cpu, extra_polls):
        """One deterministic training step, also replayable from a window summary."""
        self.windows += 1
        # Predict the next working set from the current one. No phase names,
        # executable identities, future requests or workload hints.
        context = "small" if distinct <= 2 else "medium" if distinct <= 4 else "large"
        model = self.models.setdefault(context, {p: Estimate() for p in self.profiles})
        available = [p for p in self.profiles if p not in self.rejected]
        # An explicit price for busy waiting, not a conversion to CPU time.
        # The first call after a switch still pays for the last idle policy.
        cost = latency + cpu + extra_polls // (4 * WINDOW)
        model[self.active].update(cost, self.windows)
        visits = sum(v.visits for v in model.values())
        best = min((p for p in available if model[p].visits), key=lambda p: model[p].cost)
        least = min(available, key=lambda p: (model[p].visits, model[p].last))
        if model[self.active].visits == 1:
            # A placement change discards the old tags. Give the new cache
            # another window to earn back its fill cost before switching.
            choice, reason = self.active, "explore"
        elif model[least].visits < 2:
            choice, reason = least, "explore"
        elif visits % 16 == 0:
            # Check expensive outliers less often, including after a regression.
            peers = [p for p in available if visits % 128 == 0 or model[p].cost <= 4 * model[best].cost]
            choice = min(peers, key=lambda p: model[p].last)
            reason = "challenge" if choice != best else "exploit"
        else:
            choice, reason = best, "exploit"
        previous, self.active = self.active, choice
        return dict(event=reason, profile=previous, context=context, distinct=distinct,
                    median_ns=latency, cpu_ns=cpu, extra_polls=extra_polls, best=best, next=choice,
                    costs={p: model[p].cost for p in available if model[p].visits})


OPS = {"==": operator.eq, "!=": operator.ne, "<": operator.lt,
       ">=": operator.ge, ">": operator.gt, "<=": operator.le}


class Decisions:
    """Specialize a validated rule set. The reference may veto, never serve."""

    def __init__(self, workshop, interface, spec, report, folder=None, *, fixed=None):
        self.workshop = workshop
        self.resident = workshop.bind_rules(interface, spec)
        self.program = build(interface, spec)
        self.learner = Bandit("decisions", report, folder)
        self.fixed = fixed
        if fixed is not None:
            if fixed not in DECISIONS:
                raise ValueError("Unknown fixed implementation")
            self.learner.active = fixed
        self.caches = {"memo": OrderedDict(), "advisor": OrderedDict()}
        self.native = 0
        self.tests = []
        fields = set()
        for left, op, right, action in spec:
            i = interface.inputs.index(left)
            fields.add(i)
            j = None
            if type(right) is not int:
                j = interface.inputs.index(right)
                fields.add(j)
            self.tests.append((i, OPS[op], j, right, interface.actions.index(action)))
        self.fields = sorted(fields)

    def reference(self, values):
        for i, test, j, right, answer in self.tests:
            if test(values[i], values[j] if j is not None else right):
                return answer
        return 0

    def __call__(self, sample):
        start, cpu = time.monotonic_ns(), time.thread_time_ns()
        key = tuple(sample.values[i] for i in self.fields)
        profile = self.learner.active
        spin, entries = self.learner.settings
        cache = self.caches.get(profile)
        hit = bool(entries and key in cache)
        if hit:
            answer = cache[key]
            cache.move_to_end(key)
        elif profile == "fresh":
            self.native += 1
            answer = evaluate(self.workshop, self.program, sample)
        else:
            words = [len(sample.values), *(x & MASK for x in sample.values)]
            self.native += 1
            try:
                answer = check(self.resident(words, spin * 1000), sample)
            except Failure:
                return self.retry(sample)
        if answer != self.reference(sample.values) or not sample.allowed & (1 << answer):
            if profile == "fresh":
                raise Failure("Rule and executable disagree")
            return self.retry(sample)
        if entries and not hit:
            cache[key] = answer
            if len(cache) > entries:
                cache.popitem(last=False)
        if self.fixed is None:
            self.learner.record(key, start, cpu, hit)
        return answer

    def retry(self, sample):
        if self.fixed is not None:
            raise Failure("Fixed implementation failed")
        for cache in self.caches.values():
            cache.clear()
        self.learner.reject()
        return self(sample)
