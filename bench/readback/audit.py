"""Independent reference. Enumerate replies, and try a fixed depth at a time."""

from functools import cache

BLOCK = 512
QUESTIONS = (1, 2, 4, 8)
ALL = 511
REJECT, QUIET, CHARGED, UNKNOWN = range(4)


def rounded(size, unit):
    width = BLOCK * unit
    return ((size + width - 1) // width) * width


def predict(index, blocks):
    if index == 8 or blocks % QUESTIONS[index % 4]:
        return REJECT
    return CHARGED if index < 4 else QUIET


def models(mask):
    return [i for i in range(9) if mask & (1 << i)]


def narrow(mask, blocks, reply):
    return sum(1 << i for i in models(mask) if predict(i, blocks) == reply)


def actions(mask, size):
    return {rounded(size, QUESTIONS[i]) if i < 4 else 0 for i in models(mask)}


@cache
def _search(mask, size, depth):
    if len(actions(mask, size)) == 1:
        return (0, 0, 0)
    if not depth:
        return None
    candidates = []
    for q in QUESTIONS:
        groups = {narrow(mask, q, reply) for reply in range(3)} - {0}
        if len(groups) < 2:
            continue
        children = [_search(group, size, depth - 1) for group in groups]
        if None not in children:
            total = mask.bit_count()
            probes = total + sum(c[0] for c in children)
            blocks = q * total + sum(c[1] for c in children)
            candidates.append((probes, blocks, q))
    return min(candidates, default=None)


def question(mask, size):
    for depth in range(5):
        # Within one 512-byte interval all sizes have the same decisions.
        result = _search(mask, rounded(size, 1), depth)
        if result is not None:
            return result[2]
    raise ValueError("No question can settle this read")
