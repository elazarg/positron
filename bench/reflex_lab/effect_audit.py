"""Independent search for the intervention trial. See EFFECTS.md."""

from functools import cache
from itertools import combinations, product

from .feedback import FAMILY, probe

BUDGET = 4
ANSWERS = tuple(tuple(probe(m, q) for m in FAMILY) for q in range(64))
TABLES = range(4096)
ALL = (1 << len(TABLES)) - 1
# Bit n denotes policy n. At input k it acts if bit k of n is set.
READ = tuple((ALL // ((1 << (1 << k)) + 1)) << (1 << k) for k in range(12))


@cache
def safe_policies(slot, slack):
    """Work backwards from failures, on all effective policies at once.

    An effective policy maps phase, true previous outcome and arrival to
    an action. We substitute the controller's wire function below.
    """
    bad = dict.fromkeys(product(range(2), range(3), range(2)), 0)
    while True:
        old = bad.copy()
        for key in old:
            phase, outcome, waiting = key
            for new in (0, 1):
                size = waiting + new
                if slot and size > 1:
                    bad[key] = ALL
                    break
                # A read empties the buffer, but can lead to later failure.
                after_read = old[1 - phase, 1 + bool(size), 0]
                after_skip = (
                    ALL if waiting or (new and not slack) else old[1 - phase, 0, new]
                )
                read = READ[phase * 6 + outcome * 2 + new]
                bad[key] |= (read & after_read) | (~read & after_skip)
        if bad == old:
            return ALL ^ (bad[0, 0, 0] | bad[1, 0, 0])


# Pack 512 distinct short streams into bit columns. The low half starts
# at even phase and the high half at odd phase.
STREAMS = (1 << 512) - 1
EVEN = (1 << 256) - 1
TRAFFIC = (
    (0,) * 3
    + tuple(sum(1 << n for n in range(512) if n & (1 << t)) for t in range(8))
    + (0, 0)
)


@cache
def services(policy):
    """Count requests, including both priming ticks, on the short streams."""
    empty = nonempty = pending = total = 0
    phase = EVEN
    for new in TRAFFIC:
        take = 0
        for k, group in enumerate((STREAMS ^ (empty | nonempty), empty, nonempty)):
            for first, half in ((0, phase), (6, STREAMS ^ phase)):
                if policy & (1 << (first + 2 * k)):
                    take |= group & half & ~new
                if policy & (1 << (first + 2 * k + 1)):
                    take |= group & half & new
        total += take.bit_count()
        full = pending | new
        empty, nonempty, pending = take & ~full, take & full, full & ~take
        phase ^= STREAMS
    return total


@cache
def legal(m, slack, feedback):
    # Learn the six wire truth values independently by clocking the host
    # device with no service, an empty service and a nonempty one.
    inputs = []
    for previous, scenario in enumerate((0, 32, 33)):
        for arrival in (0, 4):
            bit = ANSWERS[scenario | arrival][m]
            seen = previous if feedback else int(previous > 0)
            inputs.append(seen * 2 + bit)
    # Collapse the public interface into actions in the actual environment.
    # Apply the same six substitutions independently to each phase.
    half = [sum(((v >> k) & 1) << i for i, k in enumerate(inputs)) for v in range(64)]
    safe = safe_policies(m >= 64, slack)
    result = {}
    for table in TABLES:
        policy = half[table & 63] | (half[table >> 6] << 6)
        if safe & (1 << policy):
            result[table] = services(policy)
    return result


@cache
def best(group, slack, feedback):
    rows = [legal(m, slack, feedback) for m in group]
    allowed = set(min(rows, key=len))
    allowed.intersection_update(*rows)
    return min((sum(row[t] for row in rows), t) for t in allowed)


def reads(q):
    return (q >> 4).bit_count()


def partition(group, questions):
    bins = {}
    for m in group:
        key = tuple(ANSWERS[q][m] for q in questions)
        bins.setdefault(key, []).append(m)
    return tuple(tuple(g) for g in bins.values())


@cache
def questions(intervene):
    # Group equivalent partitions, independent of the numerical replies.
    options = sorted(range(64 if intervene else 32), key=lambda q: (reads(q), q))
    unique = {}
    for q in options:
        groups = partition(FAMILY, (q,))
        if len(groups) > 1:
            unique.setdefault(groups, q)
    return sorted(unique.values())


@cache
def choose(group, slack, feedback, intervene, left):
    winner = (best(group, slack, feedback)[0], 0, 0, 64)
    if left:
        for q in questions(intervene):
            parts = partition(group, (q,))
            if len(parts) == 1:
                continue
            cs = [choose(g, slack, feedback, intervene, left - 1) for g in parts]
            winner = min(
                winner,
                (
                    sum(c[0] for c in cs),
                    len(group) + sum(c[1] for c in cs),
                    len(group) * reads(q) + sum(c[2] for c in cs),
                    q,
                ),
            )
    return winner


def fixed(slack, feedback, intervene, budget):
    options = []
    for size in range(budget + 1):
        for qs in combinations(questions(intervene), size):
            groups = partition(FAMILY, qs)
            cost = sum(best(g, slack, feedback)[0] for g in groups)
            options.append((cost, size, sum(map(reads, qs)), qs))
    cost, _, _, qs = min(options)
    return {"services": cost, "questions": list(qs)}


def describe(group):
    varying = 0
    for m in group:
        varying |= m ^ group[0]
    known = 127 ^ varying
    return known, group[0] & known


def witness(group):
    for q in range(16):
        pairs = {(ANSWERS[q][m], ANSWERS[32 + q][m]) for m in group}
        if len(pairs) == 1:
            a, b = pairs.pop()
            if a != b:
                return [q, a, b]
    return None


def select(model, slack, feedback, intervene, budget=BUDGET):
    group = FAMILY
    probes = []
    for left in range(budget, 0, -1):
        q = choose(group, slack, feedback, intervene, left)[3]
        if q == 64:
            break
        actual = probe(model, q)
        probes.append([q, actual, *describe(group)])
        group = tuple(m for m in group if ANSWERS[q][m] == actual)
        if not group:
            return {"probes": probes, "withheld": True}
    cost, table = best(group, slack, feedback)
    known, value = describe(group)
    return {
        "probes": probes,
        "known": known,
        "value": value,
        "services": cost,
        "table": table,
        "witness": witness(group),
    }


def sweep():
    curves, controls = [], []
    for slack, feedback in product(range(2), repeat=2):
        for intervene, budget in product(range(2), range(8)):
            cost, count, actions, q = choose(FAMILY, slack, feedback, intervene, budget)
            curves.append(
                {
                    "slack": slack,
                    "feedback": feedback,
                    "intervene": intervene,
                    "budget": budget,
                    "services": cost,
                    "observations": count,
                    "reads": actions,
                    "first": q,
                    "fixed": fixed(slack, feedback, intervene, budget),
                }
            )
        controls.append(
            {
                "slack": slack,
                "feedback": feedback,
                "oracle": sum(best((m,), slack, feedback)[0] for m in FAMILY),
                "unprobed": best(FAMILY, slack, feedback)[0],
                "always": sum(legal(m, slack, feedback)[4095] for m in FAMILY),
                # Following the wire directly uses each model's six bits
                # as its effective policy for both phases, even on a failure.
                "wire": sum(services((m & 63) * 65) for m in FAMILY),
                "wire_unsafe": [
                    m for m in FAMILY if 0xAAA not in legal(m, slack, feedback)
                ],
            }
        )
    return {"curves": curves, "controls": controls}
