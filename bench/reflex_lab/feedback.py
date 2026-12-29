"""Clocked controller with read effects. All scoring packets stay here."""

from . import controllers

FAMILY = tuple(range(128))
EXTRAS = ("stretch", "streak")
PAIR = (106, 74)  # ordinary slot and the previous trial's muted slot


class History(controllers.Controller):
    """Single-tick pipeline with the last two actual service outcomes."""

    def __init__(self, buffer):
        super().__init__(controllers.Spec(1, buffer, 12))
        self.previous = self.last = 0

    def signal(self, ready):
        raise NotImplementedError

    def tick(self, tag):
        ready = super().tick(tag)
        wire = self.signal(ready)
        self.previous, self.last = self.last, 0
        return int(wire)

    def service(self):
        batch = super().service()
        self.last = 2 if batch else 1
        return batch


class Peer(History):
    def __init__(self, model):
        if model in EXTRAS:
            buffer = "latest"
        elif model in FAMILY:
            buffer = "queue" if model < 64 else "latest"
        else:
            raise ValueError("Unknown controller")
        # The original adapter provides storage and a one-tick pipeline.
        # Its ready indication stays private to this device.
        super().__init__(buffer)
        self.model = model

    def signal(self, ready):
        recent = (self.previous == 2, self.last == 2)
        if self.model == "stretch":
            wire = ready and not any(recent)
        elif self.model == "streak":
            wire = ready and not all(recent)
        else:
            function = (self.model >> (2 * self.last)) & 3
            wire = (function >> ready) & 1
        return wire


def probe(model, q):
    if q not in range(64):
        raise ValueError("Invalid experiment")
    peer = Peer(model)
    for t in range(4):
        bit = peer.tick(t + 1 if q & (1 << t) else None)
        if t == 2 and q & 32:
            peer.service()  # This result never goes to the planner.
    if q & 16:
        batch = peer.service()
        return batch[0] if batch else 0
    return bit


def episode(
    model, slack, feedback, sources, length, phase, decide, *, factory=Peer, **kwargs
):
    peer = factory(model)
    completions = []

    def callback(wire, clock):
        completed = int(feedback and peer.previous == 2)
        completions.append(completed)
        return decide(wire, clock, completed)

    row = controllers.drive(peer, slack, sources, length, phase, callback, **kwargs)
    row["completions"] = "".join(map(str, completions))
    # Here even a priming request can affect a later signal. Charge it.
    row["services"] = row["requests"].count("1")
    return row


def replay(
    model, slack, feedback, transitions, sources, length, phase=0, *, factory=Peer
):
    previous = 0

    def decide(wire, clock, completed):
        nonlocal previous
        key = 6 * clock + 2 * (previous + completed) + wire
        action, previous = transitions[key]
        return action

    return episode(
        model, slack, feedback, sources, length, phase, decide, factory=factory
    )


def patterns(model, slack, feedback, transitions, *, factory=Peer):
    return controllers.all_patterns(
        lambda sources, phase: replay(
            model, slack, feedback, transitions, sources, 8, phase, factory=factory
        )
    )
