"""Independent exhaustive check of the longer-history experiment."""

from functools import cache
from itertools import combinations, product

from .memory_model import MAPS, QUESTIONS, experiment, probe

START = (1 << 512) - 1
SEED = (4, 36, 37)
STOP = 127
# Keep sets of arrival maps, without the resident's compression by outcome.
YES = {q: sum(1 << m for m in MAPS if probe(m, q)) for q in QUESTIONS}
OPTIONS = sorted(
    min(q for q in QUESTIONS if YES[q] == answers) for answers in set(YES.values())
)
HISTORIES = {q: experiment(q, 0)[0] for q in OPTIONS}


def reads(q):
    return (q >> 5).bit_count()


def compatible(table):
    group = START
    for q, (_, last) in HISTORIES.items():
        if not (table >> (2 * last) & 1):
            group &= YES[q]
        if not (table >> (2 * last + 1) & 1):
            group &= ~YES[q]
    return group


# All 27 possible phase-independent tables with at least one read
# for each last outcome. No other table covers an arrival everywhere.
COVER = {
    half * 65: compatible(half)
    for half in range(64)
    if all((half >> s) & 3 for s in (0, 2, 4))
}

# Parallel simulation. Bit 256*m + n follows quiet map m on source
# pattern n. Phase-independent handlers have identical traces at both
# initial phases. Simulate one and double the counts.
FULL = (1 << (256 * 512)) - 1
QUIET = tuple((FULL // ((1 << (256 << i)) + 1)) << (256 << i) for i in range(9))
TRAFFIC = (
    (0,) * 3
    + tuple((FULL // ((1 << (1 << i)) + 1)) << (1 << i) for i in range(8))
    + (0, 0)
)


def simulate(table, model):
    """One arrival map, all quiet maps. Keep failures of the old driver."""
    states = [FULL] + [0] * 8
    requests = pending = failed = 0
    for new in TRAFFIC:
        after = [0] * 9
        full = pending | new
        take = 0
        for h, group in enumerate(states):
            if not group:
                continue
            high = (QUIET[h] & ~new) | (new if model & (1 << h) else 0)
            last = h % 3
            rule = (table >> (last * 2)) & 3
            read = group & (0, ~high, high, FULL)[rule]
            after[3 * last] |= group ^ read
            after[3 * last + 1] |= read & ~full
            after[3 * last + 2] |= read & full
            take |= read
        requests += take.bit_count()
        failed |= new & ~take
        pending = full & ~take
        states = after
    return 2 * requests, 2 * failed.bit_count()


@cache
def cost(table):
    # Every compatible model services each arrival immediately.
    # Choose an actual member and simulate all quiet inputs explicitly.
    member = (COVER[table] & -COVER[table]).bit_length() - 1
    total, failed = simulate(table, member)
    if failed:
        raise ValueError("Inconsistent table")
    return total


@cache
def best(group):
    count = group.bit_count()
    return min(
        (cost(t) * count, t) for t, valid in COVER.items() if group & valid == group
    )


def split(group, q):
    return group & ~YES[q], group & YES[q]


@cache
def choose(group, left, forced=()):
    count = group.bit_count()
    winner = None if forced else (best(group)[0], 0, 0, STOP)
    if left:
        for q in forced[:1] or OPTIONS:
            parts = split(group, q)
            if not all(parts):
                continue
            a, b = (choose(g, left - 1, forced[1:]) for g in parts)
            trial = (
                a[0] + b[0],
                a[1] + b[1] + count,
                a[2] + b[2] + reads(q) * count,
                q,
            )
            if winner is None or trial < winner:
                winner = trial
    return winner


@cache
def describe(group):
    known = value = 0
    for q, (older, last) in HISTORIES.items():
        no, yes = split(group, q)
        if not no or not yes:
            bit = 1 << (3 * older + last)
            known |= bit
            if yes:
                value |= bit
    return known, value


def original(model):
    return 65 * sum(1 << (2 * i + probe(model, q)) for i, q in enumerate(SEED))


def select(model, revise, budget):
    probes = []
    group = START
    for step in range(budget):
        q = choose(group, budget - step, SEED[step:] if revise else ())[3]
        if q == STOP:
            break
        answer = probe(model, q)
        probes.append([q, answer, *describe(group)])
        group = split(group, q)[answer]
    services, table = best(group)
    known, value = describe(group)
    counterexample = 0
    if revise:
        for q, answer, _, _ in probes[3:]:
            _, last = HISTORIES[q]
            if answer != probes[last][1]:
                counterexample = q
                break
    return {
        "probes": probes,
        "known": known,
        "value": value,
        "table": table,
        "services": services,
        "original": original(model) if revise else 0,
        "counterexample": counterexample,
    }


def fixed_sets():
    winner = None
    result = []
    for size in range(10):
        for qs in combinations(OPTIONS, size):
            bins = [START]
            for q in qs:
                bins = [part for group in bins for part in split(group, q)]
            item = sum(best(g)[0] for g in bins), size, sum(map(reads, qs)), qs
            if winner is None or item < winner:
                winner = item
        result.append({"services": winner[0], "questions": list(winner[-1])})
    return result


@cache
def sweep():
    fixed = fixed_sets()
    curves = []
    for revise, budget in product((0, 1), range(10)):
        if revise and budget < 3:
            continue
        services, observations, actions, q = choose(
            START, budget, SEED if revise else ()
        )
        curves.append(
            {
                "revise": revise,
                "budget": budget,
                "services": services,
                "observations": observations,
                "reads": actions,
                "first": q,
            }
        )
    counts = [simulate(original(m), m) for m in MAPS]
    return {
        "curves": curves,
        "fixed": fixed,
        "legacy": {
            "services": sum(v for v, _ in counts),
            "failed": sum(f for _, f in counts),
        },
        "always": cost(4095) * 512,
    }
