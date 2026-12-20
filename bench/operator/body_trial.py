"""Learn from the actual dashboard in a disposable guest. No physical mode."""

import argparse
import asyncio
import json
import tempfile
from itertools import product
from pathlib import Path

from bench.cockpit_focus import GREEN
from bench.cockpit_witness import WHITE, observe, reader
from bench.touch_observer import dashboard
from bench.x86_ble import check
from harness.cockpit import render
from harness.sensorimotor import Body, Sample

WIRING = {"kvm": [2, 4, 0, 1, 3], "tcg": [3, 0, 4, 2, 1]}
SLOTS = range(5)
STATES = tuple(product(range(2), repeat=3))
TRAIN = STATES[::7]
HELD = STATES[1:-1]
WORDS = ("ZERO", "ONE")
VIEWS = ("map", "performance")


def settled(binding, row):
    """Only a complete current observation can support another command."""
    panel, radio = row["pixels"], row["runtime"]
    if panel is None or radio is None:
        return None
    view, now, later, pin = panel
    sequence, flips, edits, reported_view, reported_pin = radio
    if (view, pin) != (reported_view, reported_pin):
        return None
    return Sample(binding, sequence, (view, now, later), (flips, edits), (pin,))


def pixels(frame):
    read = reader(frame)
    view = observe(frame, "HANDOFF 000000")["view"]
    return [
        VIEWS.index(view),
        WORDS.index(read(660, 85, 4, WHITE, 2)),
        WORDS.index(read(660, 178, 4, WHITE, 2)),
        int(read(454, 406, 1, GREEN)),
    ]


class Fixture:
    """Test adapter. Only this side can see commands, pixels and test inputs."""

    def __init__(self, vm, accel):
        self.radio, self.op, self.capture, self.press, meta, _, _ = vm
        self.wiring = WIRING[accel]
        self.binding = f"{accel}/{meta['source']}/{meta['sha256']}"
        self.count = 0

    async def read(self, *, online=True):
        panel = pixels(self.capture())
        wire = None
        if online:
            states = []
            for sensor in (render.status, render.details, render.focus):
                states.append(await sensor(self.op))
                if len(states) == 1:
                    sequence, receipt = self.op.state.next, self.op.state.receipt
                check(
                    (self.op.state.next, self.op.state.receipt) == (sequence, receipt),
                    "Concurrent command during observation",
                )
            status, detail, focus = states
            wire = [
                sequence,
                detail["flips"],
                status["edits"],
                status["performance"],
                focus["pin"],
            ]
        return {"pixels": panel, "runtime": wire}

    async def start(self, state, pin):
        view, now, later = state
        # Fixture setup belongs to the experimenter. No setup row trains the learner.
        actual = (await render.status(self.op))["performance"]
        if actual != view:
            await self.op.request(12, 14)
        await render.text(
            self.op, render.update(now=WORDS[now], next_step=WORDS[later])
        )
        before = await self.read()
        sample = settled(self.binding, before)
        check(
            sample and sample.features == state and sample.protected == (pin,),
            "Setup failed",
        )
        return before

    async def send(self, slot):
        code = self.wiring[slot]
        if code:
            field = "NOW" if code < 3 else "NEXT"
            data = render.field(field, WORDS[(code - 1) % 2])
            await self.op.request(12, 9, data)
        else:
            await self.op.request(12, 14)
        self.count += 1
        # The wire operator checked the reply tag and identity of the action.
        # Keep only the result of the comparison in the public record.
        ack = self.op.state
        after = await self.read()
        matched = (ack.next, ack.receipt) == (self.op.state.next, self.op.state.receipt)
        check(matched, "Action receipt changed")
        return {"slot": slot, "matched": matched, "after": after}

    async def collect(self):
        model = Body(self.binding)
        self.press("2")
        calibration = []
        for state, slot in product(TRAIN, SLOTS):
            before = await self.start(state, 2)
            step = await self.send(slot)
            model.calibrate(
                slot,
                settled(self.binding, before),
                settled(self.binding, step["after"]),
                matched=step["matched"],
            )
            calibration.append({"before": before, **step})

        self.press("6")
        test = []
        for state, slot in product(HELD, SLOTS):
            before = await self.start(state, 6)
            expected = model.predict(slot, settled(self.binding, before))
            step = await self.send(slot)
            test.append({"before": before, **step, "prediction": encode(expected)})

        runs = []
        for start, goal in product(HELD, STATES):
            before = await self.start(start, 6)
            model.observe(settled(self.binding, before))
            steps = []
            for _ in range(len(STATES)):
                attempt = model.issue(goal, SLOTS)
                if attempt is None:
                    break
                step = await self.send(attempt.slot)
                outcome = model.observe(
                    settled(self.binding, step["after"]), matched=step["matched"]
                )
                steps.append(
                    {**step, "prediction": encode(attempt.expected), "outcome": outcome}
                )
                if outcome != "verified":
                    break
            runs.append({"before": before, "goal": list(goal), "steps": steps})
        disturbances = await self.disturb(model)
        return {
            "schema": 1,
            "binding": self.binding,
            "slots": self.wiring,
            "calibration": calibration,
            "held_out": test,
            "goals": runs,
            "disturbances": disturbances,
            "commands": self.count,
            "transport_retries": self.op.retries,
        }

    async def disturb(self, model):
        before = await self.start(STATES[0], 6)
        model.observe(settled(self.binding, before))
        self.press("tab")
        changed = await self.read()
        idle = model.observe(settled(self.binding, changed))
        check(idle == "external change", "Claimed an unsolicited action")

        self.radio.disconnect()
        offline = await self.read(online=False)
        check(
            model.observe(settled(self.binding, offline)) == "unobserved",
            "Offline input trusted",
        )
        ensure_blocked(model)
        self.op.transport.connect()
        restored = await self.read()
        model.observe(settled(self.binding, restored))
        cases = []
        for case in ("missing frame", "old frame", "hidden receipt"):
            prior = await self.read()
            start = settled(self.binding, prior)
            goal = (1 - start.features[0], *start.features[1:])
            attempt = model.issue(goal, SLOTS)
            step = await self.send(attempt.slot)
            first = step["after"].copy()
            if case == "missing frame":
                first["pixels"] = None
            elif case == "old frame":
                first["pixels"] = prior["pixels"]
            early = model.observe(
                settled(self.binding, first), matched=case != "hidden receipt"
            )
            ensure_blocked(model)
            # Re-read from the guest. No new effect, including after a hidden acknowledgement.
            receipt = self.op.state.receipt
            final = await self.read()
            recovered = model.observe(
                settled(self.binding, final), matched=self.op.state.receipt == receipt
            )
            check(
                recovered == "verified" and model.issue(goal, SLOTS) is None,
                "Lost a pending action",
            )
            cases.append(
                {
                    "case": case,
                    "before": prior,
                    **step,
                    "initial": first,
                    "early": early,
                    "fresh": final,
                    "outcome": recovered,
                }
            )
        return {
            "before": before,
            "external": changed,
            "idle": idle,
            "offline": offline,
            "restored": restored,
            "cases": cases,
        }


def ensure_blocked(model):
    try:
        model.issue(STATES[0], SLOTS)
    except ValueError:
        return
    raise ValueError("Unsettled evidence accepted")


def encode(prediction):
    if prediction is None:
        return None
    return [
        *prediction.features,
        *prediction.protected,
        prediction.sequence,
        *prediction.counters,
    ]


async def run(accel):
    with tempfile.TemporaryDirectory() as directory:
        async with dashboard(Path(directory), accel, 13) as vm:
            return await Fixture(vm, accel).collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=tuple(WIRING), required=True)
    print(json.dumps(asyncio.run(run(parser.parse_args().accel)), indent=2))
