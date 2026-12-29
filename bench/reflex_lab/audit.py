"""Host check of every possible table and experiment tree in DISCOVERY.md."""

from functools import cache
from itertools import combinations

from .controllers import FAMILY, Controller, probe

LIMIT = 4
START = tuple(range(len(FAMILY)))
ANSWERS = tuple(tuple(probe(spec, q) for spec in FAMILY) for q in range(32))
# Retain the lowest numbered representative for identical predictions.
QUESTIONS = tuple(ANSWERS.index(row) for row in dict.fromkeys(ANSWERS))

# Bit n denotes table n. For input k, tables alternate in blocks of 2**k
# between skipping and requesting service. Evaluate all 65,536 at once.
ALL = (1 << 65536) - 1
ON = tuple((ALL // ((1 << (1 << k)) + 1)) << (1 << k) for k in range(16))


@cache
def screen(index):
    """Clock six source ticks and flush. Track requests still due from t-1."""
    spec = FAMILY[index]
    strict = relaxed = ALL
    weights = [0] * 16
    for mask in range(64):
        for phase in (0, 1):
            device = Controller(spec)
            history = pending = 0
            for t in range(-2, 9):
                tag = t if 0 <= t < 6 and mask & (1 << t) else None
                history = (history * 2 + device.tick(tag)) % 8
                key = ((t + phase) % 2) * 8 + history
                if t == 4:
                    weights[key] += 1
                # In this family a service cannot change a later wire.
                # Drain the reference queue to detect each new arrival.
                ready = bool(device.service())
                served = ON[key]
                if ready:
                    strict &= served
                    if spec.buffer == "latest":
                        relaxed &= ~pending
                relaxed &= ~pending | served
                pending = ALL ^ served if ready else 0
    return (strict, relaxed), weights


def cost(weights, table):
    return sum(w for i, w in enumerate(weights) if table & (1 << i))


@cache
def best(group, slack):
    valid = ALL
    weights = [0] * 16
    for index in group:
        legal, counts = screen(index)
        valid &= legal[slack]
        weights = [a + b for a, b in zip(weights, counts, strict=True)]
    # More requests can never break a deadline in these 64 machines.
    # Discard a valid table if clearing any one bit is also valid. That
    # can only lower the cost or improve the unsigned tie break.
    candidates = valid
    for key, on in enumerate(ON):
        candidates &= ~((valid << (1 << key)) & on)
    winner = None
    while candidates:
        bit = candidates & -candidates
        table = bit.bit_length() - 1
        pair = (cost(weights, table), table)
        if winner is None or pair < winner:
            winner = pair
        candidates ^= bit
    if winner is None:
        raise ValueError("Even continuous service failed")
    return winner


def partition(group, questions):
    bins = {}
    for index in group:
        observations = tuple(ANSWERS[q][index] for q in questions)
        bins.setdefault(observations, []).append(index)
    return [tuple(g) for g in bins.values()]


@cache
def choose(group, slack, budget, policy):
    """Return total services, probes and first question (or None)."""
    stop = best(group, slack)[0], 0, None
    if not budget or len(group) == 1:
        return stop

    splits = [(q, partition(group, (q,))) for q in QUESTIONS]
    splits = [(q, groups) for q, groups in splits if len(groups) > 1]
    if not splits:
        return stop
    if policy == "identify":
        splits = [min(splits, key=lambda s: sum(len(g) ** 2 for g in s[1]))]
    elif policy != "task":
        raise ValueError(policy)

    choices = []
    for q, children in splits:
        sub = [choose(g, slack, budget - 1, policy) for g in children]
        services = sum(c[0] for c in sub)
        probes = len(group) + sum(c[1] for c in sub)
        choices.append((services, probes, q))
    choice = min(choices)
    return min(stop, choice) if policy == "task" else choice


def select(spec, slack, budget, policy):
    group = START
    probes = []
    for left in range(budget, 0, -1):
        q = choose(group, slack, left, policy)[2]
        if q is None:
            break
        answer = probe(spec, q)
        probes.append([q, answer, bits(group)])
        group = tuple(i for i in group if ANSWERS[q][i] == answer)
        if not group:
            return {"probes": probes, "withheld": True}
    services, table = best(group, slack)
    return {"probes": probes, "live": bits(group), "services": services, "table": table}


def bits(group):
    return sum(1 << i for i in group)


def fixed(slack, budget):
    options = []
    for size in range(budget + 1):
        for qs in combinations(QUESTIONS, size):
            groups = partition(START, qs)
            services = sum(best(g, slack)[0] for g in groups)
            options.append((services, size, qs))
    return list(min(options)[2])


def sweep():
    """The host-only budget sweep. Guest measurements are kept separately."""
    curves = []
    controls = []
    for slack in (0, 1):
        for budget in range(LIMIT + 1):
            for policy in ("task", "identify"):
                services, probes, _ = choose(START, slack, budget, policy)
                live = [
                    select(s, slack, budget, policy)["live"].bit_count() for s in FAMILY
                ]
                curves.append(
                    {
                        "slack": slack,
                        "budget": budget,
                        "policy": policy,
                        "probes": probes,
                        "services": services,
                        "ambiguous": sum(n > 1 for n in live),
                        "survivors": sum(live),
                    }
                )
            qs = fixed(slack, budget)
            groups = partition(START, qs)
            curves.append(
                {
                    "slack": slack,
                    "budget": budget,
                    "policy": "fixed",
                    "questions": qs,
                    "probes": len(qs) * len(FAMILY),
                    "services": sum(best(g, slack)[0] for g in groups),
                    "ambiguous": sum(len(g) for g in groups if len(g) > 1),
                    "survivors": sum(len(g) ** 2 for g in groups),
                }
            )
        for name, table in (("always", 0xFFFF), ("wire", 0xAAAA)):
            controls.append(
                {
                    "slack": slack,
                    "policy": name,
                    "table": table,
                    "services": sum(cost(screen(i)[1], table) for i in START),
                    "unsafe": [
                        i for i in START if not screen(i)[0][slack] & (1 << table)
                    ],
                }
            )
        controls.append(
            {
                "slack": slack,
                "policy": "oracle",
                "services": sum(best((i,), slack)[0] for i in START),
            }
        )
    return {"curves": curves, "controls": controls}
