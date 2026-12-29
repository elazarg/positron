"""Clocked slot, two hidden service outcomes, one visible completion bit."""

from .feedback import History

MAPS = range(512)
EXTRA = "three"
# Ordinary, muted, stretch and streak from the read experiment.
EXAMPLES = {511: "ordinary", 219: "muted", 27: "stretch", 255: "streak"}
QUESTIONS = tuple(q for q in range(128) if q & 28 == 4)


class Slot(History):
    def __init__(self, model, quiet=0):
        super().__init__("latest")
        self.arrival = model
        self.quiet = quiet
        self.third = 0

    def signal(self, ready):
        if self.arrival == EXTRA:
            bit = ready and not self.third == self.previous == self.last == 2
        else:
            mapping = self.arrival if ready else self.quiet
            bit = mapping >> (self.previous * 3 + self.last) & 1
        self.third = self.previous
        return bit


def experiment(q, model, quiet=0):
    if q not in QUESTIONS:
        raise ValueError("Unknown experiment")
    slot = Slot(model, quiet)
    for t in range(3):
        slot.tick(t if q & (1 << t) else None)
        if (t == 1 and q & 64) or (t == 2 and q & 32):
            slot.service()
    history = slot.previous, slot.last
    return history, slot.tick(None)


def probe(model, q):
    return experiment(q, model)[1]
