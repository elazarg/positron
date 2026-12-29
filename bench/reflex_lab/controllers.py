"""Disposable calibration devices and fresh, clocked scoring devices."""

from collections import deque
from typing import NamedTuple


class Spec(NamedTuple):
    lag: int
    buffer: str
    wire: int
    mute: bool = False


FAMILY = tuple(
    Spec(lag, buffer, wire)
    for buffer in ("queue", "latest")
    for lag in (1, 2)
    for wire in range(16)
)
CHALLENGES = {"two": Spec(1, "two", 12), "mute": Spec(1, "latest", 12, True)}
TICKS = (0, 1, 3, 4, 5, 7, 9, 10, 12, 14, 15)


class Controller:
    def __init__(self, spec):
        self.spec = spec
        self.pipeline = deque([None] * spec.lag)
        self.queue = []
        self.suppress = False

    def tick(self, tag):
        self.pipeline.append(tag)
        ready = self.pipeline.popleft()
        if ready is not None:
            if self.spec.buffer == "latest":
                self.queue.clear()
            if self.spec.buffer != "two" or len(self.queue) < 2:
                self.queue.append(ready)
        state = (tag is not None) + 2 * (ready is not None)
        bit = 0 if self.suppress else (self.spec.wire >> state) & 1
        self.suppress = False
        return bit

    def service(self):
        batch, self.queue = self.queue, []
        self.suppress = self.spec.mute and bool(batch)
        return batch


def probe(spec, question):
    """One observation at the end of a four-tick disposable experiment."""
    if question not in range(32):
        raise ValueError("Invalid experiment")
    peer = Controller(spec)
    for tick in range(4):
        wire = peer.tick(tick + 1 if question & (1 << tick) else None)
    if question < 16:
        return wire
    tags = peer.service()
    return tags[0] if tags else 0


def episode(spec, slack, sources, length, phase, decide, **kwargs):
    return drive(Controller(spec), slack, sources, length, phase, decide, **kwargs)


def drive(peer, slack, sources, length, phase, decide, *, packets=None, forward=None):
    """Prime two quiet ticks. Score through maximum lag plus one tick."""
    spec = peer.spec
    wires, requests, deliveries = [], [], []
    for tick in range(-2, length + 3):
        item = (tick, packets[tick] if packets else None) if tick in sources else None
        bit = peer.tick(item)
        action = decide(bit, (tick + phase) & 1)
        wires.append(bit)
        requests.append(action)
        if action:
            for tag, packet in peer.service():
                deliveries.append([tag, tick])
                if forward is not None:
                    forward(packet)
    tags = [tag for tag, _ in deliveries]
    missed = sorted(set(sources) - set(tags))
    late = [tag for tag, t in deliveries if t - tag > spec.lag + slack]
    early = [tag for tag, t in deliveries if t - tag < spec.lag]
    return {
        "wire": "".join(map(str, wires)),
        "requests": "".join(map(str, requests)),
        "services": sum(requests[2:]),
        "delivered": deliveries,
        "missed": missed,
        "late": late,
        "early": early,
        "ok": tags == list(sources) and not late and not early,
    }


def replay(spec, slack, transitions, sources, length, phase=0):
    """Drive an episode using the measured (decision, new history) pairs."""
    history = 0

    def decide(bit, clock):
        nonlocal history
        action, history = transitions[clock * 8 + history * 2 + bit]
        return action

    return episode(spec, slack, sources, length, phase, decide)


def patterns(spec, slack, transitions):
    return all_patterns(
        lambda sources, phase: replay(spec, slack, transitions, sources, 8, phase)
    )


def all_patterns(play):
    """Use the same streams and failure accounting across experiments."""
    totals = {
        "streams": 0,
        "failed": 0,
        "services": 0,
        "missed": 0,
        "late": 0,
        "first_failure": None,
    }
    for mask in range(256):
        sources = tuple(t for t in range(8) if mask & (1 << t))
        for phase in (0, 1):
            row = play(sources, phase)
            totals["streams"] += 1
            totals["services"] += row["services"]
            totals["missed"] += len(row["missed"])
            totals["late"] += len(row["late"])
            if not row["ok"]:
                totals["failed"] += 1
                if not totals["first_failure"]:
                    totals["first_failure"] = dict(row, mask=mask, phase=phase)
    return totals
