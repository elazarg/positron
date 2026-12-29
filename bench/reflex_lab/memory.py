"""Challenge an earlier proposal by varying the older service outcome."""

from collections import Counter

from . import effects, feedback, guest
from . import memory_audit as audit
from .controllers import TICKS
from .guest import require
from .memory_model import EXAMPLES, EXTRA, MAPS, QUESTIONS, Slot, probe

PAIR = (27, 255)
MODES = ((0, 4), (1, 9))


def learn(resident, revise, budget, answer):
    choice, code = resident.search(
        16 * revise + budget, answer, budget, QUESTIONS, len(MAPS)
    )
    if code is not None:
        extra = choice.pop("extra")
        choice["original"] = extra & 4095
        choice["counterexample"] = extra >> 12
    return choice, code


def control(model, table):
    """Host-only replay. Never send the earlier, unchecked proposal to hart 2."""
    transitions = [[table >> k & 1] * 2 for k in range(12)]
    return {
        "fixture": feedback.replay(model, 0, 1, transitions, TICKS, 16, factory=Slot),
        "replay": feedback.patterns(model, 0, 1, transitions, factory=Slot),
    }


def trial(resident, exe, programs, model, revise, budget):
    choice, code = learn(resident, revise, budget, lambda q: probe(model, q))
    require(
        choice == audit.select(model, revise, budget), f"Search disagreement on {model}"
    )
    row = {"model": model, "revise": revise, "budget": budget, "selection": choice}
    effects.execute(resident.port, exe, programs, row, code, 0, 1, Slot)
    if revise:
        row["legacy"] = control(model, choice["original"])
    return row


def run(port, image, exe, *, pair=False):
    checker = guest.load_checker(port, image)
    resident = effects.Resident(port, image)
    refusals = {}
    for reason, reply in (("missing", 255), ("impossible", 2)):
        # The one-step proposal already exists when this check fails.
        answers = iter((1, 1, 1, reply))
        result, code = learn(resident, 1, 9, lambda q, values=answers: next(values))
        require(code is None and len(result["probes"]) == 4, "Expected refusal")
        refusals[reason] = result
    programs = {}
    trials = [
        trial(resident, exe, programs, model, revise, budget)
        for model in (PAIR if pair else (*MAPS, EXTRA))
        for revise, budget in MODES
    ]
    return {
        "checker": checker,
        "refusals": refusals,
        "trials": trials,
        "programs": programs,
        "stack_changed_bytes_from_top": guest.stack_depth(port),
        "audit": audit.sweep(),
    }


def conflict(choice):
    """Return the first pair of observed signals that rules out one-step memory."""
    first = {}
    for q, reply, _, _ in choice["probes"]:
        _, last = audit.HISTORIES[q]
        previous, bit = first.setdefault(last, (q, reply))
        if bit != reply:
            return previous, q
    return None


def compare(run):
    for revise, budget in MODES:
        totals = Counter()
        for r in run["trials"]:
            if r["model"] == EXTRA or r["revise"] != revise:
                continue
            s = r["selection"]
            n = r["native"]
            totals.update(
                trials=1,
                observations=len(s["probes"]),
                reads=sum(audit.reads(p[0]) for p in s["probes"]),
                contradictions=int(conflict(s) is not None),
                polling=int(s["table"] == 4095),
                fixture_services=n["services"],
                fixture_failed=int(not n["ok"] or not n["intact"]),
            )
            totals.update(
                {
                    k: r["replay"][k]
                    for k in ("streams", "services", "failed", "missed", "late")
                }
            )
        yield {"revise": revise, "budget": budget, **totals}


def explain(result, trace):
    print(
        f"{result['checker']['bytes']} planner bytes, {len(result['programs'])} distinct 64-byte handlers"
    )
    print("RV64 trials on slots with a low idle wire")
    for t in compare(result):
        label = "Revise" if t["revise"] else "Plan"
        print(
            f"  {label} at {t['budget']}, {t['trials']} slots, {t['observations']} probes, "
            f"{t['contradictions']} with a contradiction, {t['fixture_services']} requests, "
            f"{t['fixture_failed']} fixture and {t['failed']} replay failures"
        )
    names = ("skip", "empty", "data")
    for row in result["trials"]:
        m = row["model"]
        if m != EXTRA and (not trace or m not in EXAMPLES):
            continue
        s = row["selection"]
        n = row["native"]
        label = "Revise" if row["revise"] else "Plan"
        print(f"  {EXAMPLES.get(m, m)}, {label} at {row['budget']}")
        pair = conflict(s)
        if "legacy" in row:
            missed = row["legacy"]["fixture"]["missed"]
            print(f"    Earlier proposal missed sources {missed} on host replay")
        for q, answer, known, _ in s["probes"]:
            older, last = audit.HISTORIES[q]
            mark = f"  contradicts {pair[0]}" if pair and q == pair[1] else ""
            print(
                f"    {512 >> known.bit_count():3} arrival maps, question {q:3}, "
                f"{names[older]} then {names[last]}, wire {answer}{mark}"
            )
        if s["counterexample"]:
            print(
                f"    Original handler would skip a ready packet on question {s['counterexample']}"
            )
        original = f"original {s['original']:#05x}, " if s["original"] else ""
        remaining = 512 >> s["known"].bit_count()
        noun = "map" if remaining == 1 else "maps"
        print(
            f"    {remaining} arrival {noun}, {original}final {s['table']:#05x}, {n['services']} requests, "
            f"{len(n['delivered'])} delivered, {row['replay']['failed']} failed replays"
        )
