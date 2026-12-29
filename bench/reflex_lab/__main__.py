"""Rehearse a touchpad reflex in one POSITRON cell and try it in another."""

import argparse
import json
import tempfile
from hashlib import sha256
from pathlib import Path

from harness.elf import read_image
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.transcript.replay import validate
from harness.transcript.writer import Transcript
from harness.verbs.transcribe import TranscribingRig

from . import device, discovery, effects, guest, memory, pending, screen
from .guest import require

LAYOUTS = {
    "immediate": "packed",
    "sleep": "thinkpad",
    "stages": "predator",
    "reversal": "packed",
    "timeout": "thinkpad",
    "broken": "predator",
    "drift": "thinkpad",
    "unstable": "predator",
    "spot": "thinkpad",
    "boundaries": "thinkpad",
    "notch": "thinkpad",
}


NEXT_GAP = 5
SEARCHES = {"discover": discovery, "effects": effects, "memory": memory}


def trial(port, states, report, layout, exe, stream=None):
    guest.install(port, report)
    controller = device.Controller(states)
    rows = []
    delivered = bytearray()
    for i, (packet, fault) in enumerate(device.frames(layout)):
        gap = (11 * i + NEXT_GAP) % 16
        controller.interrupt(gap)
        delay = guest.invoke(port, 0, bytes([gap]))
        require(delay == report["delays"][gap], "Timer disagrees with rehearsal")
        if not controller.wait(delay):
            if stream is None:
                return {"actions": rows, "blocked": [gap, delay]}
            retry, delay = stream.resume(controller, gap, delay)
            if not retry:
                return {"actions": rows, "expired": [gap, delay]}
        reply = controller.transfer(packet, fault)
        action = guest.invoke(port, 1, bytes([gap]) + reply[:5])
        require(action == (9 if fault else 8), "Wrong native disposition")
        rows.append([gap, delay, fault, action])
        if action == 8:
            delivered += reply[2:]
            if stream:
                stream.forward(reply[2:])
    digest = sha256(delivered).hexdigest()
    events = stream.finish() if stream else device.consume(exe, delivered)
    require(events == device.expected_events(layout), "Unexpected class events")
    return {
        "actions": rows,
        "forwarded_sha256": digest,
        "events": events,
        "multi_contact": "cancelled by class driver",
    }


def train(port, image, name, split):
    layout = LAYOUTS[name]
    states = device.PROFILES[name]
    changes = iter(device.CHANGES.get(name, []))

    def sample(gap, tick):
        return device.sample(states, gap, tick)

    def capture(gap, tick):
        return device.capture(
            layout, states, gap, tick, "short" if name == "broken" else None
        )

    def review(report, mask):
        nonlocal states
        states = next(changes, states)
        guest.install(port, report)
        samples = []
        feedback = 0
        for gap in range(16):
            if not (mask >> gap) & 1:
                continue
            delay = guest.invoke(port, 0, bytes([gap]))
            require(
                delay == report["delays"][gap], "Trial timer disagrees with rehearsal"
            )
            for tick in range(max(0, delay - 1), delay + 1):
                ready = int(sample(gap, tick))
                samples.append([gap, tick, ready])
                feedback |= ready << (gap if tick == delay else gap + 16)
        guest.withdraw(port)
        report["review"] = samples
        return feedback

    rounds, status = guest.learn(
        port,
        image,
        sample,
        capture,
        review,
        split=split,
        boundaries=name != "spot",
        next_gap=NEXT_GAP,
    )
    return rounds, status, states


def run(port, image, profiles, consumers):
    result = {"cases": {}}
    for name in profiles:
        layout = LAYOUTS[name]
        rounds, status, states = train(port, image, name, False)
        split, other, _ = train(port, image, name, True)
        require(
            status == other == {"timeout": 1, "broken": 3, "unstable": 4}.get(name, 0),
            "Unexpected final decision",
        )
        versions = [device.PROFILES[name], *device.CHANGES.get(name, [])]
        require(
            len(rounds) == (2 if name in ("drift", "unstable", "boundaries") else 1),
            "Incorrect retry count",
        )
        for i, (row, contrast) in enumerate(zip(rounds, split, strict=True)):
            reference, row["controls"] = device.controls(versions[i])
            for key in (
                "delays",
                "repairs",
                "code",
                "instructions",
                "edges",
                "forks",
                "sample",
                "decision",
                "review",
            ):
                require(row.get(key) == contrast.get(key), "Nonrepeatable proposal")
            if row["decision"] == "try":
                require(row["delays"] == reference, "Wrong calibration")
            row.update(
                split_probes=contrast["probes"], split_revision=contrast["revision"]
            )
        case = {
            "layout": layout,
            "rounds": rounds,
            "result": {0: "validated", 1: "timeout", 3: "framing", 4: "unstable"}[
                status
            ],
        }
        if status == 0:
            case["native"] = trial(port, states, rounds[-1], layout, consumers[layout])
            guest.withdraw(port)
            stopped = case["native"].get("blocked")
            require(
                stopped == ([11, 3] if name in ("spot", "notch") else None),
                "Unexpected read refusal",
            )
            if stopped:
                case["result"] = "missed change"
        for row in rounds:
            code = row.pop("code")
            if code is not None:
                row["code_sha256"] = sha256(bytes.fromhex(code)).hexdigest()
        result["cases"][name] = case
    result["stack_changed_bytes_from_top"] = guest.stack_depth(port)
    return result


def experiment(folder, profiles=(), *, checker=None, mutations=True, pair=False):
    require(checker in (None, "screen", "pending", *SEARCHES), "Unknown checker")
    check_image = guest.build_checker(checker) if checker else None
    layouts = {LAYOUTS[p] for p in profiles}
    if checker:
        layouts = set() if checker == "screen" else {"thinkpad"}
    with (
        tempfile.TemporaryDirectory() as tmp,
        Transcript(
            str(folder / "gate.jsonl"),
            meta={
                "experiment": f"reflex-{checker or 'lab'}",
                "backend": GatePortRig.name,
            },
        ) as log,
    ):
        consumers = {
            layout: device.consumer(Path(tmp), layout) for layout in sorted(layouts)
        }
        raw = GatePortRig(GatePortConfig(kernel=str(guest.GATE)))
        port = TranscribingRig(raw, log)
        try:
            lab, hz, cells = guest.prepare(port)
            if checker in SEARCHES:
                result = SEARCHES[checker].run(
                    port, check_image, consumers["thinkpad"], pair=pair
                )
            elif checker:
                rounds, status, states = train(
                    port, lab, "notch" if checker == "pending" else "sleep", False
                )
                require(status == 0 and len(rounds) == 1, "Expected one calibration")
                if checker == "pending":
                    result = pending.run(
                        port,
                        check_image,
                        rounds[0],
                        states,
                        consumers["thinkpad"],
                        trial,
                        mutations=mutations,
                    )
                else:
                    result = screen.run(port, check_image, rounds[0], states)
            else:
                result = run(port, lab, profiles, consumers)
        finally:
            port.close()
    problems = validate(str(folder / "gate.jsonl"))
    require(not problems, f"Transcript failure {problems[:2]}")
    result.update(timebase_hz=hz, pmp=cells)
    for key, path in [("gate", guest.GATE), ("lab", guest.IMAGE)]:
        data = read_image(path.with_suffix(".bin"))
        result[key] = {"bytes": len(data), "sha256": sha256(data).hexdigest()}
    return result


def compare(result, recorded):
    """Check deterministic observations and readbacks. Never load archived code."""
    for key in ("lab", "gate", "timebase_hz", "pmp"):
        require(result[key] == recorded[key], f"Changed {key}")
    for name, case in result["cases"].items():
        old = recorded["cases"][name]
        compare_rounds = [
            dict(saved, ticks=live["ticks"])
            for saved, live in zip(old["rounds"], case["rounds"], strict=True)
        ]
        require(
            {**old, "rounds": compare_rounds} == case, f"{name} differs from recording"
        )


def explain(row):
    fields = [
        "delay",
        "status",
        "received length",
        "length low",
        "length high",
        "report ID",
    ]
    if row["revision"]:
        gap, age, ready = row["probes"][row["revision"] - 1]
        print(
            f"    Probe {row['revision']} contradicted increasing waits at gap {gap}, "
            f"tick {age} (ready={ready})."
        )
    for gap, field, actual, expected in row["repairs"]:
        if field:
            print(f"    Accepted bad {fields[field]}. Add a comparison and replay.")
        else:
            print(
                f"    After {gap} idle ticks, change delay from {actual} to {expected}."
            )
    if "review" in row:
        print(
            f"    {row['forks']} internal branches, {row['instructions']} instructions, "
            f"{len(row['review'])} external status checks."
        )
        for gap, age, ready in row["review"]:
            if ready != (row["delays"][gap] == age):
                print(f"    Prediction failed at gap {gap}, tick {age}. Withdraw.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--profile", choices=device.PROFILES)
    mode.add_argument(
        "--screen",
        dest="checker",
        action="store_const",
        const="screen",
        help="Compare proposal checks at fixed calibration",
    )
    mode.add_argument(
        "--discover",
        dest="checker",
        action="store_const",
        const="discover",
        help="Choose probes and a service rule for an unfamiliar controller",
    )
    mode.add_argument(
        "--effects",
        dest="checker",
        action="store_const",
        const="effects",
        help="Learn how a read changes the next notification",
    )
    mode.add_argument(
        "--memory",
        dest="checker",
        action="store_const",
        const="memory",
        help="Challenge a short controller model by varying an earlier read",
    )
    mode.add_argument(
        "--pending",
        dest="checker",
        action="store_const",
        const="pending",
        help="Keep a late report pending and check all single-entry table edits",
    )
    parser.add_argument(
        "--pair",
        action="store_true",
        help="Run just the two example controllers with --discover, --effects or --memory",
    )
    parser.add_argument(
        "--trace", action="store_true", help="Show probes, counterexamples and repairs"
    )
    parser.add_argument(
        "--check", type=Path, help="Compare fresh observations with an archived run"
    )
    parser.add_argument(
        "--out", type=Path, help="Save a fresh gate transcript and summary"
    )
    args = parser.parse_args()
    if args.pair and args.checker not in SEARCHES:
        parser.error("--pair requires --discover, --effects or --memory")
    profiles = [args.profile] if args.profile else list(device.PROFILES)
    if args.out:
        args.out.mkdir(parents=True)
        result = experiment(args.out, profiles, checker=args.checker, pair=args.pair)
        (args.out / "run.json").write_text(json.dumps(result) + "\n")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            result = experiment(
                Path(tmp), profiles, checker=args.checker, pair=args.pair
            )
    if args.checker:
        if args.check:
            recorded = json.loads(args.check.read_text())
            if args.checker in SEARCHES:
                recorded["stack_changed_bytes_from_top"] = result[
                    "stack_changed_bytes_from_top"
                ]
            require(result == recorded, "Changed checker results")
        if args.checker in SEARCHES:
            SEARCHES[args.checker].explain(result, args.trace)
            return
        if args.checker == "pending":
            pending.explain(result, args.trace)
            return
        for name, admitted, wrong, steps in screen.score(result):
            print(
                f"{name:10} {admitted} admitted, {wrong} failed independent trials, {steps} simulated instructions"
            )
        if args.trace:
            for name, row in result["proposals"].items():
                print(f"  {name:16} {screen.explain(row)}")
        return
    if args.check:
        compare(result, json.loads(args.check.read_text()))
    print(f"Resident image {result['lab']['bytes']} bytes")
    for name, case in result["cases"].items():
        print(f"{name:10} {case['result']}")
        for row in case["rounds"]:
            print(
                f"  {len(row['probes'])} probes, {len(row['split_probes'])} by splitting, "
                f"{row['controls']['previous']} by direct tracking, "
                f"{len(row['repairs'])} repairs"
            )
            if args.trace:
                explain(row)
        if "native" in case:
            if "blocked" in case["native"]:
                gap, age = case["native"]["blocked"]
                print(f"  Still pending at gap {gap}, tick {age}. Read blocked.")
            elif args.trace:
                print(
                    f"  {case['layout']} decoded both strokes, tap and button. "
                    "Multiple contacts cancelled."
                )


if __name__ == "__main__":
    main()
