"""Closed-loop control of two simulated inputs. There is no physical mode."""

import argparse
import json
import math
import select
import subprocess
import tempfile
from collections import Counter
from contextlib import contextmanager
from itertools import product
from pathlib import Path

from bench.operator import pointing
from harness.motion import Motion, Reach, Reading, Report, Unreachable, View

ARCHIVE = pointing.ARCHIVE.with_name("goals.json")
ROUTES = ("mouse", "touchpad")
SIZES = ((5, 7), (7, 5), (4, 6), (6, 4))
ORDERS = ((0, 1), (1, 0))
CASES = (
    "normal",
    "fast absent",
    "slow absent",
    "miss view",
    "miss report",
    "delay",
    "no view",
    "no report",
    "other input",
    "counter reset",
    "reattach",
    "old view",
)
FIELDS = (
    "request",
    "mouse",
    "touchpad",
    "offset",
    "commits",
    "cancellations",
    "armed",
    "selection",
    "pixel_offset",
    "ink",
    "panel",
)
POLICIES = ("learned", "given", "fastest only")
TRAIN = (0, 0, 1, 1)


def require(value, reason):
    if not value:
        raise ValueError(reason)


@contextmanager
def fixture(exe, payload):
    """One fresh native dashboard per controlled trial."""
    with subprocess.Popen(
        [exe, "--feedback"],
        cwd=exe.parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            proc.stdin.write(payload)

            def transfer(request):
                proc.stdin.write(bytes(request))
                proc.stdin.flush()
                if not select.select([proc.stdout], [], [], 5)[0]:
                    raise TimeoutError("No dashboard observation")
                row = json.loads(proc.stdout.readline(2048))
                report, view = row["link"], row["view"]
                return [
                    request,
                    report["mouse"],
                    report["touchpad"],
                    report["offset"],
                    report["commits"],
                    report["cancellations"],
                    report["armed"],
                    report["selection"],
                    view["offset"],
                    view["ink"],
                    view["panel"],
                ]

            yield transfer
            proc.stdin.close()
            require(proc.wait(timeout=5) == 0, "Dashboard failed")
        finally:
            if proc.poll() is None:
                proc.kill()


def observation(n, row, channels):
    _, mouse, pad, offset, commits, cancels, armed, selection, pixels, ink, panel = row
    stamps = tuple(tuple((mouse, pad)[i]) for i in channels)
    report = Report(tuple(offset), stamps, (commits, cancels, armed, *selection))
    return Reading(
        n, report, View(tuple(pixels) if pixels is not None else None, ink, panel)
    )


def run(transfer, sizes, order, case, policy="learned", channels=ROUTES):
    """Only the apparatus knows the schedule. The controller sees two slots."""
    directory = tuple(ROUTES.index(name) for name in channels)
    rows = []

    def take(route=None, change=0, amount=None):
        request = (
            [0, 1, 0] if route is None else [route + 1, amount or sizes[route], change]
        )
        row = transfer(request)
        rows.append(row)
        return observation(len(rows) - 1, row, directory)

    initial = take()
    examples = [(slot, take(order[slot])) for slot in TRAIN]
    start = examples[-1][1]
    if policy == "given":
        control = Reach(
            start, tuple(Motion(directory.index(i), sizes[i]) for i in order)
        )
    else:
        control = Reach.learn(initial, examples)
    quickest = max(range(2), key=lambda s: control.effects[s].step)
    offered = (quickest,) if policy == "fastest only" else range(2)
    wanted = start.report.position[0] + math.lcm(*sizes)
    moves, waits, decisions = 0, 0, []

    def finish(result):
        return {
            "result": result,
            "goal": wanted,
            "moves": moves,
            "waits": waits,
            "pending": control.pending is not None,
            "decisions": decisions,
            "rows": rows,
        }

    # This deadline belongs to the simulator only. No outside work can be
    # queued after the one follow-up observation.
    limit = wanted - start.report.position[0]
    while moves < 12:
        try:
            forecast = control.issue(wanted, offered)
        except Unreachable:
            return finish("unreachable")
        if forecast is None:
            return finish("arrived")
        moves += 1
        slot = forecast.slot
        predicted = forecast.expected.report.position[0]
        route = order[slot]
        incident = case if moves == 1 else "normal"
        missing = (case == "fast absent" and sizes[route] == max(sizes)) or (
            case == "slow absent" and sizes[route] == min(sizes)
        )
        if missing or incident == "delay":
            reading = take()
        elif incident == "other input":
            reading = take(1 - route, amount=sizes[route])
        else:
            reading = take(route, {"counter reset": 1, "reattach": 2}.get(incident, 0))

        def mask(sample, phase):
            report = None if phase in ("miss report", "no report") else sample.report
            view = None if phase in ("miss view", "no view") else sample.view
            if phase == "old view":
                view = start.view
            return Reading(sample.sequence, report, view)

        outcome = control.observe(mask(reading, incident))
        decisions.append([slot, predicted, outcome])
        if outcome == "conflict":
            return finish("conflict")
        if control.pending:
            waits += 1
            reading = take(route if incident == "delay" else None)
            phase = incident if incident in ("no report", "no view") else "normal"
            outcome = control.observe(mask(reading, phase), settled=True)
            decisions.append([None, predicted, outcome])
            if control.pending:
                return finish(outcome if outcome == "conflict" else "unresolved")
        require(0 <= predicted - start.report.position[0] <= limit, "Unsafe prediction")
    raise ValueError("Motion limit")


def provenance(info):
    return info | {
        "attempt": "a decision precedes each post-calibration request, null waits",
        "request": "[0 idle, 1 mouse, 2 touchpad], logical step, [0 normal, 1 reset count, 2 new epoch]",
        "order": "physical route per control slot, 0 mouse, 1 touchpad",
        "decisions": "control slot or null, expected horizontal offset, observed outcome",
        "rows": "lab readings before withholding or delaying any witness",
    }


def collect():
    with tempfile.TemporaryDirectory() as tmp:
        exe, payload, info = pointing.build(tmp)
        trials = []
        for sizes, order, case in product(SIZES, ORDERS, CASES):
            with fixture(exe, payload) as transfer:
                measured = run(transfer, sizes, order, case)
                trials.append(
                    {"sizes": sizes, "order": order, "case": case, **measured}
                )
    return json.loads(
        json.dumps(
            {
                "format": "reach-v1",
                "provenance": provenance(info),
                "columns": FIELDS,
                "trials": trials,
            }
        )
    )


def expected_rows(sizes, order, case):
    """Check the apparatus independently of the learner, including withheld data."""
    fast = sizes.index(max(sizes))
    distance = math.lcm(*sizes)
    # The goal can always be reached in whole steps on either path.
    quiet = [0, 1, 0]
    small = [2 - fast, min(sizes), 0]
    big = [fast + 1, max(sizes), 0]
    moves = [big] * (distance // max(sizes))
    if case == "fast absent":
        moves = [quiet, quiet] + [small] * (distance // min(sizes))
    elif case in ("miss view", "miss report"):
        moves.insert(1, quiet)
    elif case == "delay":
        moves.insert(0, quiet)
    elif case in ("no report", "no view"):
        moves = [big, quiet]
    elif case in ("other input", "counter reset", "reattach", "old view"):
        override = {
            "other input": [2 - fast, big[1], 0],
            "counter reset": [*big[:2], 1],
            "reattach": [*big[:2], 2],
            "old view": big,
        }
        moves = [override[case]]
    requests = [quiet] + [
        [i + 1, sizes[i], 0] for i in (order[0], order[0], order[1], order[1])
    ]
    epochs, counters, x = [1, 1], [0, 1], 0
    for event, delta, change in requests + moves:
        if event:
            device = event - 1
            epochs[device] += int(change == 2)
            counters[device] = 1 if change == 1 else counters[device] + 1
            x += delta
        yield [
            [event, delta, change],
            [epochs[0], counters[0]],
            [epochs[1], counters[1]],
            [x, 0],
            1,
            0,
            False,
            [2, 0, 0],
            [x, 0],
            "white",
            "814474c0",
        ]


def replay(rows, sizes, order, case, policy, channels):
    """Counterfactuals can use a prefix of a recorded trial, never extrapolate."""
    samples = iter(rows)

    def transfer(request):
        row = next(samples, None)
        require(row and row[0] == request, "No observation for this choice")
        return row

    return run(transfer, sizes, order, case, policy, channels)


def score(data):
    fixed = json.loads(pointing.ARCHIVE.read_bytes())
    pointing.replay(fixed)
    require(
        set(data) == {"format", "provenance", "columns", "trials"}, "Unexpected fields"
    )
    require(
        data["format"] == "reach-v1" and data["columns"] == list(FIELDS), "Wrong format"
    )
    pointing._expect(data["provenance"], provenance(fixed["provenance"]), "apparatus")
    totals = {policy: Counter() for policy in POLICIES}
    cases = product(SIZES, ORDERS, CASES)
    for trial, (sizes, order, case) in zip(data["trials"], cases, strict=True):
        origin = {"sizes": sizes, "order": order, "case": case}
        detail = str(origin)
        rows = trial["rows"]
        pointing._expect(
            rows, list(expected_rows(sizes, order, case)), "observations " + detail
        )
        expected = {
            "no report": "unresolved",
            "no view": "unresolved",
            "other input": "conflict",
            "reattach": "conflict",
            "counter reset": "conflict",
            "old view": "conflict",
        }.get(case, "arrived")
        target = 2 * sum(sizes) + math.lcm(*sizes)
        for policy in POLICIES:
            result = replay(rows, sizes, order, case, policy, ROUTES)
            if policy == "learned":
                pointing._expect(trial, {**origin, **result}, "recording " + detail)
            swapped = replay(rows, sizes, order, case, policy, ROUTES[::-1])
            pointing._expect(swapped, result, "counter label dependence")
            disabled = policy == "fastest only" and case == "fast absent"
            verdict = "unreachable" if disabled else expected
            require(result["result"] == verdict and result["goal"] == target, detail)
            require(
                result["pending"] == (verdict in ("conflict", "unresolved")), detail
            )
            observed = result["rows"]
            if verdict == "arrived":
                require(
                    observed[-1][3][0] == observed[-1][8][0] == target,
                    "Unverified arrival",
                )
            if verdict != "arrived":
                require(result["moves"] == 1, "Repeated unresolved operation")
            after = observed[5:]
            require(
                len(after) == result["moves"] + result["waits"], "Unaccounted action"
            )
            require(
                result["waits"]
                == int(
                    case
                    in (
                        "fast absent",
                        "delay",
                        "miss view",
                        "miss report",
                        "no view",
                        "no report",
                    )
                ),
                "Wrong observation count",
            )
            totals[policy].update(
                {
                    verdict: 1,
                    "moves": result["moves"],
                    "waits": result["waits"],
                    "delivered": sum(r[0][0] != 0 for r in after),
                    "overshoots": sum(r[3][0] > target for r in after),
                    "selection_changes": sum(r[4:8] != observed[0][4:8] for r in after),
                }
            )
    return {name: dict(counts) for name, counts in totals.items()}


def encode(record):
    head = {k: v for k, v in record.items() if k != "trials"}
    rows = ",\n".join(
        "    " + json.dumps(row, separators=(",", ":")) for row in record["trials"]
    )
    return json.dumps(head, indent=2)[:-2] + ',\n  "trials": [\n' + rows + "\n  ]\n}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--record", type=Path, help="record a new trial in an unused file"
    )
    mode.add_argument(
        "--replay", type=Path, help="verify the evidence without a compiler"
    )
    args = parser.parse_args()
    if args.record:
        data = collect()
        summary = score(data)
        args.record.parent.mkdir(parents=True, exist_ok=True)
        with args.record.open("x", encoding="utf8") as out:
            out.write(encode(data))
    else:
        data = json.loads((args.replay or ARCHIVE).read_bytes())
        summary = score(data)
        if not args.replay:
            pointing._expect(collect(), data, "live controller reproduction")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
