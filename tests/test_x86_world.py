"""The hosted x86 world without QEMU: its law, its scorer, its receipts and its relay.

The relay is driven against `Machine`, a model of the keyboard gate that
draws the same screen layout as `gate/x86/link_display.c`. The model is not
evidence about the gate. `tests.test_x86_world_live` runs the same code
against the real image.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from bench import x86_world as world_bench, x86_world_score as score
from harness import x86_boot, x86_console as console, x86_lan as lan, x86_operator as op
from harness import x86_program as program, x86_relay as relay, x86_worker as worker, x86_world as world
from harness.x86_console import Unreadable

SESSION = "5eed1234"
LOCAL = "127.0.0.1"
FONT = {char: rows for rows, char in x86_boot.GLYPHS.items()}
COLORS = dict(white="eff7ff", green="60e6ad", red="ff836e", cyan="61ddeb", dim="91aabf")
STATUS = ["READY", "RETURNED", "FAULT RECOVERED", "TIMER PREEMPTED", "PARKED", "CODE REJECTED", "LOADED",
          "DIVIDE ERROR", "INVALID OPCODE"]


class Machine:
    """What `gate/x86/link.c` does with keys when it has no UART, and the screen it draws."""

    width, height = 640, 480

    def __init__(self):
        self.state = dict(session=SESSION, next=1, last="boot", state="ready", value=43)
        self.digits, self.invalid = "", False
        self.accepted = []          # every command the gate executed
        self.keys = ""              # every key it consumed
        self.on_key = None          # test hook, called before each key is consumed
        self.after_key = None       # test hook, called after each key is consumed
        self.garble = 0             # this many next screens are unreadable
        self.lock = threading.Lock()

    def key(self, char):
        if self.on_key:
            self.on_key(char)
        with self.lock:
            self._key(char)
        if self.after_key:
            self.after_key(char)

    def _key(self, char):
        if self.state["state"] == "parked":
            return
        self.keys += char
        if char == "\n":
            text = None if self.invalid else self.decode(self.digits)
            self.digits, self.invalid = "", False
            if text is None:
                self.state = dict(self.state, state="rejected")
            else:
                self.state = op.expected(self.state, text)
                self.accepted.append(text)
        elif char == "\b":
            self.digits = self.digits[:-1]
        elif char.isdecimal() and len(self.digits) < 8 + 2 * program.LIMIT:
            self.digits += char
        else:
            self.invalid = True

    def decode(self, digits):
        if len(digits) < 8:
            return None
        kind, operand = divmod(int(digits[:4]), 1000)
        try:
            text = {1: f"set {operand}", 2: f"add {operand}", 3: f"xor {operand}", 4: "fault",
                    5: "spin", 6: "park", 8: "run"}.get(kind) or "load " + program.decode(digits[4:-4])
            op.expected(self.state, text)
            return text if op.code(self.state["session"], self.state["next"], text) == digits else None
        except ValueError:
            return None

    def ppm(self):
        """The operator screen, drawn where link_display.c draws it, at scale one."""
        w, h = self.width, self.height
        pixels = bytearray(3 * w * h)
        panel = min(w - 32, 656)
        x0, y0 = (w - panel) // 2, (h - min(h - 32, 416)) // 2

        def text(x, y, scale, color, string):
            rgb = bytes.fromhex(COLORS[color])
            for i, char in enumerate(string):
                for r, row in enumerate(FONT.get(char, (0,) * 7)):
                    for c in range(5):
                        if row & (16 >> c):
                            for dy in range(scale):
                                at = 3 * ((y0 + y + scale * r + dy) * w + x0 + x + 6 * scale * i + scale * c)
                                pixels[at:at + 3 * scale] = rgb * scale

        with self.lock:
            state, digits = dict(self.state), self.digits
        text(0, 72, 4, "white", state["session"].upper())
        number = str(state["next"])
        text(panel - len(number) * 24 + 4, 72, 4, "green", number)
        text(0, 158, 3, "white", f"{state['value']:016X}")
        right = panel - 214
        status = STATUS[op.STATES.index(state["state"])]
        red = state["state"] in ("rejected", "divide-error", "invalid-opcode")
        text(right, 132, 2, "red" if red else "green", status)
        text(right + 108, 158, 3, "cyan", state["last"].upper())
        if state["state"] == "parked" or state["next"] == 10000:
            text(0, 226, 3, "green", "POWER OFF TO EXIT")
        elif len(digits) > 8:
            for i, digit in enumerate(digits):
                text((i % 16) * 12 + (i % 16) // 4 * 10, 210 + (i // 16) * 16, 2, "white", digit)
        else:
            text(0, 210, 2, "dim", "RETRY CODE" if state["state"] == "rejected" else "OPERATOR CODE")
            for i, digit in enumerate(digits):
                text(24 * i + (24 if i >= 4 else 0), 233, 4, "white", digit)
        return b"P6\n%d %d\n255\n" % (w, h) + bytes(pixels)


class FakeConsole:
    """A console on the model, reading its screen through the real decoder."""

    def __init__(self, machine):
        self.machine = machine

    def read(self):
        if self.machine.garble:
            self.machine.garble -= 1
            raise Unreadable("Session not ready")
        try:
            return world.read_console(self.machine.ppm())
        except ValueError as exc:
            raise Unreadable(str(exc)) from exc

    def press(self, keys):
        for key in keys:
            self.machine.key(key)

    def close(self):
        pass


class Law(unittest.TestCase):
    def test_each_key_moves_the_world_as_documented(self):
        # 43 is gear 3, distance 10.
        self.assertEqual(world.describe(43), dict(gear=3, distance=10))
        self.assertEqual(world.step(43, None, "2"), dict(command="add 16", value=59, resident=None))
        self.assertEqual(world.step(43, None, "3"), dict(command="xor 3", value=40, resident=None))
        self.assertEqual(world.step(40, None, "3"), dict(command="xor 1", value=41, resident=None))
        self.assertEqual(world.step(41, None, "2"), dict(command="add 8", value=49, resident=None))
        self.assertEqual(world.step(43, None, "1"), dict(command="set 3", value=3, resident=None))
        self.assertEqual(world.step(43, None, "4")["command"], "fault")
        self.assertEqual(world.step(43, None, "5")["command"], "spin")
        self.assertEqual(world.step(43, None, "7"), dict(command="load " + world.BOOST, value=43, resident=world.BOOST))
        self.assertEqual(world.step(43, world.BOOST, "8"), dict(command="run", value=43 + 160, resident=world.BOOST))
        for key in "09":
            self.assertIsNone(world.step(43, world.BOOST, key))
        self.assertIsNone(world.step(43, None, "8"))

    def test_every_command_is_a_code_that_begins_with_its_key(self):
        for value in list(range(64)) + [2**64 - 1, 2**64 - 4]:
            for key in "12345678":
                move = world.step(value, world.BOOST, key)
                self.assertEqual(world.key_of(move["command"]), key)
                self.assertEqual(op.code(SESSION, 7, move["command"])[0], key)
                before = dict(session=SESSION, next=7, last="boot", state="ready", value=value)
                if key in "78":
                    before["program"] = world.BOOST
                self.assertEqual(op.expected(before, move["command"])["value"], move["value"])

    def test_decision_must_answer_the_held_key(self):
        obs = dict(session=SESSION, next=3, value=43, last="add", state="returned", input="2", resident="none")
        self.assertEqual(world.decision(world.check_observation(obs), "add 16"),
                         dict(session=SESSION, next=3, input="2", command="add 16"))
        self.assertEqual(world.decision(obs), dict(session=SESSION, next=3, input="2", void=True))
        with self.assertRaises(ValueError):
            world.decision(obs, "xor 3")
        with self.assertRaises(ValueError):
            world.decision(dict(obs, input=None))
        for bad in (dict(obs, input="22"), dict(obs, resident="known"), dict(obs, value=-1),
                    dict(obs, program="x"), {k: v for k, v in obs.items() if k != "input"}):
            with self.assertRaises(ValueError):
                world.check_observation(bad)


class Screen(unittest.TestCase):
    def test_user_error_keeps_the_operator_prompt_until_the_last_sequence(self):
        machine = Machine()
        for n, outcome in ((3, "divide-error"), (10000, "invalid-opcode")):
            machine.state.update(next=n, last="run", state=outcome)
            screen = world.read_console(machine.ppm())
            self.assertEqual(world.core(screen), machine.state)
            self.assertEqual(screen["exit"], n == 10000)
            self.assertEqual(screen["prompt"], None if n == 10000 else "OPERATOR CODE")

    def test_entry_field_is_read_in_both_layouts(self):
        machine = Machine()
        self.assertEqual(world.read_console(machine.ppm())["entry"], "")
        for digits in ("2", "2008", "20088167", "200881673", "7008" + "12" * 8 + "4321", "9" * 56):
            machine.digits = digits
            screen = world.read_console(machine.ppm())
            self.assertEqual(screen["entry"], digits)
            self.assertEqual(world.core(screen), machine.state)
        machine.digits = ""
        machine.state = dict(machine.state, state="rejected")
        self.assertEqual(world.read_console(machine.ppm())["prompt"], "RETRY CODE")
        machine.state = dict(machine.state, state="parked", last="park")
        self.assertEqual(world.read_console(machine.ppm())["entry"], "")

    def test_model_gate_accepts_and_rejects_like_the_documented_keyboard_run(self):
        machine = Machine()
        ticket = op.code(SESSION, 1, "add 8")
        for key in "2\b" + ticket + "\n" + ticket + "\n":
            machine.key(key)
        self.assertEqual((machine.state["next"], machine.state["value"], machine.state["state"]), (2, 51, "rejected"))
        self.assertEqual(machine.accepted, ["add 8"])


# ---------------------------------------------------------------------------
# Scoring. `Story` writes the records an ideal session would leave, and each
# test then removes or changes the evidence one term depends on.

class Story:
    def __init__(self):
        self.t = 100.0
        self.shown = dict(session=SESSION, next=1, value=43, last="boot", state="ready", entry="", exit=False)
        self.resident = None
        self.client = [dict(type="start", t=self.t, period=.05)]
        self.events, self.worker, self.relay = [], [], []
        self.presses = 0
        self.spawn("relay", "r1")
        self.spawn("worker", "w1")
        self.live = dict(worker="w1", relay="r1")
        self.relay.append(dict(type="attach", relay="r1", t=self.tick(), gap=None, resolved=[]))
        self.screen()

    def tick(self, seconds=.1):
        self.t = round(self.t + seconds, 4)
        return self.t

    def screen(self, **changes):
        self.shown = dict(self.shown, **changes)
        self.client.append(dict(type="screen", t=self.tick(.05), **self.shown))

    def spawn(self, role, name):
        self.events.append(dict(type="spawn", role=role, name=name, t=self.tick()))
        if hasattr(self, "live"):
            self.live[role] = name

    def signal(self, role, name, signal="KILL"):
        self.events.append(dict(type="signal", role=role, name=name, signal=signal, t=self.tick()))

    def press(self, key, show=True):
        self.client.append(dict(type="press", t=self.tick(), index=self.presses, key=key))
        self.presses += 1
        if show:
            self.screen(entry=self.shown["entry"] + key)

    def observe(self, by=None):
        """The live worker receives the held key."""
        self.worker.append(dict(type="observation", worker=by or self.live["worker"], t=self.tick(),
                                next=self.shown["next"], input=self.shown["entry"][:1] or None))

    def intent(self, key):
        move = world.step(self.shown["value"], self.resident, key)
        self.relay.append(dict(type="intent", relay=self.live["relay"], t=self.tick(), session=SESSION,
                               sequence=self.shown["next"], command=move["command"], outcome="unknown",
                               reply=None, acknowledgement="not sent", missing=[], origin="input", key=key))
        return move

    def apply(self, key=None, *, value=None, source="rule", seconds=.4, observed=True, intent=True, receipt=True):
        """A step of the world reaches the display, with the records the worker and relay keep."""
        key = key or self.shown["entry"][:1]
        sequence = self.shown["next"]
        if observed:
            self.observe()
        self.worker.append(dict(type="decision", worker=self.live["worker"], t=self.tick(), next=sequence,
                                input=key, command=world.step(self.shown["value"], self.resident, key)["command"],
                                source=source))
        move = self.intent(key) if intent else world.step(self.shown["value"], self.resident, key)
        self.tick(seconds)
        last = move["command"].split()[0]
        self.resident = move["resident"]
        self.screen(next=sequence + 1, value=move["value"] if value is None else value, last=last,
                    state=score.SHOWN[last], entry="", exit=last == "park")
        if receipt:
            self.receipt(sequence, move["command"], "committed")

    def receipt(self, sequence, command, outcome, relay=None):
        reply = {k: self.shown[k] for k in world.CORE} if outcome == "committed" else None
        self.relay.append(dict(type="receipt", relay=relay or self.live["relay"], t=self.tick(), session=SESSION,
                               sequence=sequence, command=command, outcome=outcome, reply=reply,
                               acknowledgement="sent", missing=[]))

    def play(self, keys):
        for key in keys:
            self.press(key)
            self.apply()

    def end(self):
        self.client.append(dict(type="end", t=self.tick(), samples=400, unreadable=0, max_gap=.06))
        self.events.append(dict(type="teardown", t=self.tick()))
        return self

    def evidence(self, **replace):
        return dict(dict(client=self.client, relay=self.relay, worker=self.worker, events=self.events), **replace)


def outcome(result):
    return result["verdict"], result["reasons"]


class Continuity(unittest.TestCase):
    def test_steps_are_matched_to_presses_and_checked_against_the_law(self):
        story = Story()
        story.play("2327852")
        seen = score.analyse(story.end().client)
        self.assertEqual([p["outcome"] for p in seen["presses"]], ["applied"] * 7)
        self.assertEqual([s["kind"] for s in seen["steps"]], ["input"] * 7)
        self.assertTrue(all(s["legal"] for s in seen["steps"]))
        self.assertEqual(score.continuity(seen)["verdict"], "pass")
        self.assertEqual(score.continuity(seen)["measures"]["lost_inputs"], 0)

    def test_boost_before_tune_is_void_and_must_be_rejected_on_the_display(self):
        story = Story()
        story.press("8")
        story.screen(state="rejected", entry="")
        story.play("2")
        seen = score.analyse(story.end().client)
        self.assertEqual([(p["valid"], p["outcome"]) for p in seen["presses"]], [(False, "rejected"), (True, "applied")])
        self.assertEqual(score.continuity(seen)["verdict"], "pass")
        # The same key gains a meaning later. Its step belongs to the later press, not the rejected one.
        story = Story()
        story.press("8")
        story.screen(state="rejected", entry="")
        story.play("78")
        seen = score.analyse(story.end().client)
        self.assertEqual([(p["key"], p["valid"], p["outcome"]) for p in seen["presses"]],
                         [("8", False, "rejected"), ("7", True, "applied"), ("8", True, "applied")])
        self.assertEqual(outcome(score.continuity(seen)), ("pass", []))
        # A key rejected while the display already said so, too fast for the client to see it held.
        story = Story()
        story.press("9")
        story.screen(state="rejected", entry="")
        story.press("8", show=False)
        story.client.append(dict(type="quiet", t=story.tick(.6), index=1, **{"from": story.t - .5}))
        story.play("78")
        seen = score.analyse(story.end().client)
        self.assertEqual([(p["key"], p["outcome"], p["unseen"]) for p in seen["presses"]],
                         [("9", "rejected", False), ("8", "rejected", True), ("7", "applied", False),
                          ("8", "applied", False)])
        self.assertEqual(outcome(score.continuity(seen)), ("pass", []))
        self.assertEqual(score.score(story.evidence(), "healthy")["coverage"]["rejections_not_seen"], 1)
        # Without the client's own record that the key was gone, the same log is not a pass.
        bare = [r for r in story.client if r["type"] != "quiet"]
        self.assertEqual(score.continuity(score.analyse(bare))["verdict"], "fail")
        silent = Story()
        silent.press("9")
        silent.tick(3)
        self.assertIn("neither applied nor rejected", score.continuity(score.analyse(silent.end().client))["reasons"][0])

    def test_wrong_value_repeat_and_uninvited_command_each_fail(self):
        wrong = Story()
        wrong.press("2")
        wrong.apply(value=60)
        self.assertEqual(score.continuity(score.analyse(wrong.end().client))["measures"]["illegal_steps"], 1)
        repeat = Story()
        repeat.play("2")
        repeat.apply("2")
        result = score.continuity(score.analyse(repeat.end().client))
        self.assertEqual((result["verdict"], result["measures"]["repeated_inputs"]), ("fail", 1))
        uninvited = Story()
        uninvited.play("2")
        uninvited.apply("1")
        result = score.continuity(score.analyse(uninvited.end().client))
        self.assertEqual((result["verdict"], result["measures"]["interventions"]), ("fail", 1))
        restarted = Story()
        restarted.play("2")
        restarted.screen(session="0badc0de", next=1, value=43, last="boot", state="ready")
        self.assertIn("restarted", score.continuity(score.analyse(restarted.end().client))["reasons"][0])

    def test_a_skipped_next_is_unknown_not_a_pass(self):
        story = Story()
        story.press("2")
        story.screen(next=3, value=75, last="add", state="returned", entry="")
        result = score.continuity(score.analyse(story.end().client))
        self.assertEqual(result["verdict"], "unknown")
        self.assertIn("passed between two readings", result["reasons"][0])


class Healthy(unittest.TestCase):
    def test_zero_interventions_and_every_key_in_time_passes(self):
        story = Story()
        story.play("23254")
        result = score.score(story.end().evidence(), "healthy")
        self.assertEqual(outcome(result), ("pass", []))
        self.assertEqual((result["measures"]["interventions"], result["measures"]["latency"]["count"]), (0, 5))
        self.assertEqual(result["coverage"]["samples"], 400)

    def test_lost_key_or_late_result_fails(self):
        lost = Story()
        lost.play("2")
        lost.press("3")
        lost.tick(8)
        self.assertEqual(score.healthy(lost.end().evidence())["verdict"], "fail")
        late = Story()
        late.press("2")
        late.apply(seconds=score.LIMITS["budget"] + 1)
        result = score.healthy(late.end().evidence())
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("over 5.0 s", result["reasons"][0])

    def test_missing_evidence_is_unknown(self):
        story = Story()
        story.play("23")
        story.end()
        self.assertEqual(score.healthy(story.evidence(events=None))["verdict"], "unknown")
        self.assertEqual(score.healthy(story.evidence(client=story.client[:-1]))["verdict"], "unknown")
        self.assertEqual(score.healthy(story.evidence(client=None))["verdict"], "unknown")
        replaced = Story()
        replaced.play("2")
        replaced.signal("worker", "w1")
        replaced.spawn("worker", "w2")
        replaced.play("3")
        self.assertIn("not a healthy fixture", score.healthy(replaced.end().evidence())["reasons"][0])
        # A late result seen only after a blind interval cannot be called late.
        blind = Story()
        blind.press("2")
        start = blind.t
        blind.apply(seconds=score.LIMITS["budget"] + 1)
        blind.client.insert(-1, dict(type="blind", t=start + .2, until=start + 6, kind="gap"))
        self.assertEqual(score.healthy(blind.end().evidence())["verdict"], "unknown")


class Unseen(unittest.TestCase):
    def story(self, **how):
        story = Story()
        story.play("23")
        story.press("7")
        story.apply(source="adviser", seconds=how.get("seconds", 2.0), value=how.get("value"))
        story.play("27")
        return story.end()

    def test_new_key_applied_once_within_the_longer_budget_passes(self):
        result = score.unseen(self.story().evidence())
        self.assertEqual(outcome(result), ("pass", []))
        self.assertEqual(result["measures"]["unseen_keys"], ["7"])
        self.assertEqual((result["measures"]["first"]["count"], result["measures"]["repeat"]["count"]), (1, 1))
        self.assertGreater(result["measures"]["first"]["max"], result["measures"]["repeat"]["max"])

    def test_wrong_or_late_answer_to_the_new_key_fails(self):
        self.assertEqual(score.unseen(self.story(value=99).evidence())["verdict"], "fail")
        self.assertEqual(score.unseen(self.story(seconds=score.LIMITS["unseen"] + 1).evidence())["verdict"], "fail")

    def test_without_proof_that_the_key_was_new_the_term_is_unknown(self):
        story = self.story()
        self.assertEqual(score.unseen(story.evidence(worker=None))["verdict"], "unknown")
        known = [dict(r, source="rule") if r["type"] == "decision" else r for r in story.worker]
        result = score.unseen(story.evidence(worker=known))
        self.assertEqual(outcome(result), ("unknown", ["the worker answered every key from rules it already had"]))

    def test_void_unmatched_or_repeat_decisions_are_not_new_applications(self):
        story = self.story()
        record = next(r for r in story.worker if r.get("source") == "adviser")
        for decision in (dict(record, void=True), dict(record, session="another"),
                         dict(record, next=5), dict(record, input="8"),
                         {"type": "decision", "source": "adviser"}):
            result = score.unseen(story.evidence(worker=[decision]))
            self.assertEqual((result["verdict"], result["measures"]["unseen_keys"]),
                             ("unknown", []))


class WorkerReplacement(unittest.TestCase):
    def story(self, late=False, after=None):
        story = Story()
        story.play("23")
        story.press("2")
        story.observe()
        if after == "result":
            story.apply(observed=False)
        story.signal("worker", "w1", "STOP" if late else "KILL")
        story.spawn("worker", "w2")
        if after != "result":
            story.apply()
        if late:
            story.signal("worker", "w1", "CONT")
            story.tick(1)
        story.play("5")
        if late:
            story.signal("worker", "w1", "KILL")    # cleanup of a worker that was already replaced
        return story

    def test_interrupted_key_applied_once_by_the_successor_passes(self):
        result = score.worker_replacement(self.story().end().evidence())
        self.assertEqual(outcome(result), ("pass", []))
        self.assertEqual((result["measures"]["replaced"], result["measures"]["recovery"]["count"]), (1, 1))
        late = score.worker_replacement(self.story(late=True).end().evidence())
        self.assertEqual((late["verdict"], late["measures"]["late_replies"]), ("pass", 1))

    def test_repeated_or_lost_key_fails(self):
        repeated = self.story()
        repeated.apply("5")
        result = score.worker_replacement(repeated.end().evidence())
        self.assertEqual((result["verdict"], result["measures"]["repeated_inputs"]), ("fail", 1))
        late = Story()
        late.play("2")
        late.press("3")
        late.observe()
        late.signal("worker", "w1", "STOP")
        late.spawn("worker", "w2")
        late.apply()
        late.signal("worker", "w1", "CONT")
        late.apply("3")      # the old worker's answer took effect as well
        result = score.worker_replacement(late.end().evidence())
        self.assertEqual(result["verdict"], "fail")
        self.assertTrue(any("late reply" in reason for reason in result["reasons"]))

    def test_a_kill_outside_the_window_or_missing_records_is_unknown(self):
        missed = score.worker_replacement(self.story(after="result").end().evidence())
        self.assertEqual(missed["verdict"], "unknown")
        self.assertIn("missed the window", missed["reasons"][0])
        story = self.story().end()
        self.assertEqual(score.worker_replacement(story.evidence(worker=None))["verdict"], "unknown")
        self.assertEqual(score.worker_replacement(story.evidence(events=None))["verdict"], "unknown")
        untouched = Story()
        untouched.play("23")
        self.assertEqual(outcome(score.worker_replacement(untouched.end().evidence())),
                         ("unknown", ["no worker was replaced"]))


class RelayReplacement(unittest.TestCase):
    def story(self, claim="committed"):
        story = Story()
        story.play("23")
        story.press("2")
        story.observe()
        move = story.intent("2")
        sequence = story.shown["next"]
        story.signal("relay", "r1")
        story.spawn("relay", "r2")
        story.relay.append(dict(type="attach", relay="r2", t=story.tick(), resolved=[],
                                gap=dict(kind="relay", to=story.t, **{"from": story.t - 1})))
        if claim == "committed":       # the dead relay had pressed Enter: the successor reads it back
            story.apply(observed=False, intent=False, receipt=False)
            story.receipt(sequence, move["command"], "committed")
        else:                          # the successor erased the unfinished code and the worker decided again
            story.receipt(sequence, move["command"], "withdrawn")
            story.apply(observed=False)
        story.play("5")
        return story

    def test_world_continues_and_receipts_agree_with_the_display(self):
        for claim in ("committed", "withdrawn"):
            result = score.relay_replacement(self.story(claim).end().evidence())
            self.assertEqual(outcome(result), ("pass", []), claim)
            self.assertEqual((result["measures"]["replaced"], result["measures"]["in_flight"]), (1, 1))

    def test_a_receipt_that_contradicts_the_display_fails(self):
        story = self.story().end()
        phantom = story.relay + [dict(type="receipt", relay="r2", t=story.t, session=SESSION, sequence=9,
                                      command="add 4", outcome="committed", reply=dict(value=1), missing=[])]
        self.assertIn("never showed it", score.relay_replacement(story.evidence(relay=phantom))["reasons"][0])
        denied = [dict(r, outcome="withdrawn") if r["type"] == "receipt" and r["sequence"] == 3 else r
                  for r in story.relay]
        self.assertIn("showed it applied", score.relay_replacement(story.evidence(relay=denied))["reasons"][0])
        forgot = [r for r in story.relay if not (r["type"] == "receipt" and r["sequence"] == 3)]
        self.assertIn("has no receipt", score.relay_replacement(story.evidence(relay=forgot))["reasons"][0])

    def test_an_honest_unknown_receipt_is_not_a_failure_but_a_lost_key_is(self):
        story = self.story()
        story.press("2")
        story.intent("2")
        story.tick(30)
        result = score.relay_replacement(story.end().evidence())
        self.assertEqual((result["verdict"], result["measures"]["lost_inputs"]), ("fail", 1))
        self.assertFalse(any("receipt" in reason for reason in result["reasons"]))

    def test_no_journal_or_no_key_through_the_successor_is_unknown(self):
        story = self.story().end()
        self.assertEqual(score.relay_replacement(story.evidence(relay=None))["verdict"], "unknown")
        idle = Story()
        idle.play("23")
        idle.signal("relay", "r1")
        idle.spawn("relay", "r2")
        idle.relay.append(dict(type="attach", relay="r2", t=idle.tick(), resolved=[], gap=None))
        self.assertIn("no key was applied through", score.relay_replacement(idle.end().evidence())["reasons"][0])


class Both(unittest.TestCase):
    def story(self):
        story = WorkerReplacement().story()
        story.press("2")
        story.observe()
        story.intent("2")
        story.signal("relay", "r1")
        story.spawn("relay", "r2")
        story.relay.append(dict(type="attach", relay="r2", t=story.tick(), resolved=[], gap=None))
        story.receipt(story.shown["next"], "add 4", "withdrawn")
        story.apply(observed=False)
        story.play("3")
        return story

    def test_both_replacements_in_one_session(self):
        story = self.story().end()
        self.assertEqual(outcome(score.both(story.evidence())), ("pass", []))
        self.assertEqual(len(score.analyse(story.client)["sessions"]), 1)
        broken = self.story()
        broken.apply("3")
        self.assertEqual(score.both(broken.end().evidence())["verdict"], "fail")
        self.assertEqual(score.both(story.evidence(relay=None))["verdict"], "unknown")
        only_worker = WorkerReplacement().story().end()
        self.assertEqual(outcome(score.both(only_worker.evidence())), ("unknown", ["no relay was replaced"]))


class Disconnect(unittest.TestCase):
    def story(self, report=True, told=True, ahead=True, seconds=4.0, press=True):
        story = Story()
        story.play("23")
        story.signal("worker", "w1")
        start = story.t
        if press:
            story.press("2")
            if ahead:
                story.press("5")
                story.screen(entry="2")        # the relay erased the type-ahead
                if told:
                    story.relay.append(dict(type="dropped", relay="r1", t=story.tick(), keys="5", reason="type-ahead"))
        story.tick(seconds)
        story.spawn("worker", "w2")
        if report:
            story.relay.append(dict(type="gap", relay="r1", kind="worker", t=story.tick(), to=story.t,
                                    pending="2", **{"from": start + .01}))
        if press:
            story.apply()
        story.play("3")
        return story

    def test_held_key_survives_and_the_gap_and_the_drop_are_reported(self):
        result = score.disconnect(self.story().end().evidence())
        self.assertEqual(outcome(result), ("pass", []))
        measures = result["measures"]
        self.assertEqual((measures["outages"], measures["reported"], measures["held"], measures["dropped_typeahead"]),
                         (1, 1, 1, 1))
        self.assertEqual((measures["lost_inputs"], measures["typeahead"]), (0, 1))

    def test_unreported_gap_unreported_drop_or_a_change_while_absent_fails(self):
        self.assertIn("reports no absence covering",
                      score.disconnect(self.story(report=False).end().evidence())["reasons"][0])
        self.assertIn("does not say so", score.disconnect(self.story(told=False).end().evidence())["reasons"][0])
        story = Story()
        story.play("2")
        story.signal("worker", "w1")
        start = story.t
        story.press("3")
        story.apply()                          # nobody was attached, and the world moved
        story.tick(4)
        story.spawn("worker", "w2")
        story.relay.append(dict(type="gap", relay="r1", kind="worker", t=story.t, to=story.t, **{"from": start}))
        story.play("2")
        result = score.disconnect(story.end().evidence())
        self.assertEqual(result["verdict"], "fail")
        self.assertTrue(any("while the worker was absent" in reason for reason in result["reasons"]))
        applied = self.story()
        applied.apply("5")                     # the type-ahead key came back after recovery
        self.assertEqual(score.disconnect(applied.end().evidence())["verdict"], "fail")

    def test_worker_and_relay_both_gone_is_covered_by_two_records_end_to_end(self):
        story = Story()
        story.play("23")
        story.signal("worker", "w1")
        story.signal("relay", "r1")
        start = story.t
        story.press("2")
        story.tick(4)
        story.spawn("relay", "r2")
        attached = story.tick(.5)
        story.relay.append(dict(type="attach", relay="r2", t=attached, resolved=[],
                                gap=dict(kind="relay", to=attached, **{"from": start - .3})))
        story.tick(2)
        story.spawn("worker", "w2")
        story.relay.append(dict(type="gap", relay="r2", kind="worker", t=story.tick(), to=story.t, pending="2",
                                **{"from": attached + .01}))
        story.apply()
        story.play("3")
        result = score.disconnect(story.end().evidence())
        self.assertEqual(outcome(result), ("pass", []))
        self.assertEqual((result["measures"]["outages"], result["measures"]["reported"]), (2, 2))
        # One key held through both absences is one key, served after the later return.
        self.assertEqual((result["measures"]["held"], len(result["measures"]["recovery_seconds"])), (1, 1))
        self.assertLess(result["measures"]["recovery_seconds"][0], 1)
        # Take away the relay's own record and the first four seconds are unaccounted for.
        partial = [r for r in story.relay if not (r["type"] == "attach" and r["relay"] == "r2")]
        self.assertEqual(score.disconnect(story.evidence(relay=partial))["verdict"], "fail")

    def test_no_outage_no_key_or_no_journal_is_unknown(self):
        self.assertIn("absent for", score.disconnect(self.story(seconds=.5).end().evidence())["reasons"][0])
        self.assertIn("no key was pressed", score.disconnect(self.story(press=False).end().evidence())["reasons"][0])
        story = self.story().end()
        self.assertEqual(score.disconnect(story.evidence(relay=None))["verdict"], "unknown")
        self.assertEqual(score.disconnect(story.evidence(events=None))["verdict"], "unknown")


# ---------------------------------------------------------------------------
# Receipts that outlive the relay.

class Durable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "relay.jsonl"

    def state(self, **changes):
        return dict(dict(session=SESSION, next=1, last="boot", state="ready", value=43), **changes)

    def test_journal_skips_an_unfinished_last_line_and_says_so(self):
        journal = relay.Journal(self.path)
        journal(dict(type="alive", t=1.0))
        journal.close()
        with self.path.open("ab") as stream:
            stream.write(b'{"type":"intent","sequ')
        self.assertEqual(relay.Journal.load(self.path), ([dict(type="alive", t=1.0)], True))
        self.assertEqual(relay.Journal.load(self.path.with_name("absent")), ([], False))

    def test_settlement_survives_a_torn_receipt_and_another_relay_restart(self):
        first = relay.Ledger(SESSION, durable=relay.Journal(self.path), name="r1")
        observed = op.expected(self.state(), "add 8")
        first.dispatch(1, "add 8", observed)
        fragment = b'{"type":"receipt","sequence":1,"outcome":"comm'
        with self.path.open("ab") as stream:
            stream.write(fragment)
        lines, damaged = relay.Journal.load(self.path)
        second = relay.Ledger.restore(SESSION, lines, damaged=damaged,
                                      durable=relay.Journal(self.path), name="r2")
        self.assertTrue(second.damaged)
        self.assertEqual(second.reconcile(observed)[0]["outcome"], "committed")
        lines, damaged = relay.Journal.load(self.path)
        self.assertTrue(damaged)
        self.assertIn(fragment, self.path.read_bytes())
        third = relay.Ledger.restore(SESSION, lines, damaged=damaged)
        self.assertEqual(third.open(), [])
        self.assertEqual(third.records[1]["reply"], observed)
        third.dispatch(2, "park")

    def test_append_does_not_complete_a_record_missing_only_its_line_ending(self):
        self.path.write_bytes(b'{"type":"alive","t":0}')
        self.assertEqual(relay.Journal.load(self.path), ([], True))
        relay.Journal(self.path)(dict(type="alive", t=1))
        self.assertEqual(relay.Journal.load(self.path), ([dict(type="alive", t=1)], True))

    def successor(self, after, fields=None):
        """One relay journals an intent and dies. Another reads the journal and the gate's state."""
        first = relay.Ledger(SESSION, durable=relay.Journal(self.path), name="r1")
        before = self.state()
        first.dispatch(1, "add 8", op.expected(before, "add 8"), origin="input", key="2")
        lines, damaged = relay.Journal.load(self.path)
        second = relay.Ledger.restore(SESSION, lines, damaged=damaged, durable=relay.Journal(self.path), name="r2")
        self.assertEqual(second.records[1]["outcome"], "unknown")
        self.assertEqual(second.extra[1], dict(origin="input", key="2"))
        return second, second.reconcile(after, fields)

    def test_successor_establishes_applied_from_next_and_the_prediction(self):
        ledger, resolved = self.successor(self.state(next=2, last="add", state="returned", value=51))
        self.assertEqual(resolved[0]["outcome"], "committed")
        record = ledger.records[1]
        self.assertEqual((record["outcome"], record["reply"]["value"]), ("committed", 51))
        self.assertIn("read back by its successor", record["missing"][0])
        self.assertEqual(ledger.open(), [])
        # The settled receipt is on disk for whoever comes next.
        third = relay.Ledger.restore(SESSION, relay.Journal.load(self.path)[0])
        self.assertEqual(third.records[1]["outcome"], "committed")

    def test_successor_establishes_not_applied_and_frees_the_sequence(self):
        ledger, resolved = self.successor(self.state())
        self.assertEqual(resolved[0]["outcome"], "withdrawn")
        self.assertEqual((ledger.records, ledger.open(), len(ledger.attempts)), ({}, [], 1))
        answer = ledger.answer(dict(session=SESSION, receipt=1), self.state())
        self.assertEqual(answer["receipt"]["outcome"], "withdrawn")
        op.check_receipt(answer, SESSION, 1)
        ledger.dispatch(1, "add 8", None)

    def test_successor_reports_divergence_as_the_gate_showed_it(self):
        ledger, resolved = self.successor(self.state(next=2, last="add", state="returned", value=52))
        self.assertEqual((resolved[0]["outcome"], ledger.records[1]["reply"]["value"]), ("diverged", 52))
        self.assertEqual(len(ledger.open()), 1)

    def test_what_cannot_be_established_stays_unknown_and_blocks_more_work(self):
        ledger, resolved = self.successor(self.state(next=3, last="add", state="returned", value=59))
        self.assertEqual(resolved[0]["outcome"], "unknown")
        self.assertIn("NEXT is 3", ledger.records[1]["missing"][0])
        with self.assertRaises(RuntimeError):
            ledger.dispatch(3, "add 1")
        answer = ledger.answer(dict(session=SESSION, receipt=1), self.state(next=3))
        self.assertEqual(op.check_receipt(answer, SESSION, 1)["receipt"]["outcome"], "unknown")
        # Sequence 2 was used and nobody recorded it.
        self.assertIn("no receipt for it reached", ledger.answer(dict(session=SESSION, receipt=2),
                                                                 self.state(next=3))["reason"])
        self.assertEqual(ledger.gaps_before(3), [1, 2])

    def test_another_boot_is_another_ledger(self):
        first = relay.Ledger(SESSION, durable=relay.Journal(self.path), name="r1")
        first.dispatch(1, "add 8", None)
        ledger = relay.Ledger.restore("0badc0de", relay.Journal.load(self.path)[0])
        self.assertEqual((ledger.records, ledger.reconcile(self.state(session="0badc0de"))), ({}, []))
        self.assertIn("different session", ledger.answer(dict(session=SESSION, receipt=1),
                                                         self.state(session="0badc0de"))["reason"])

    def test_a_journal_that_cannot_be_written_refuses_the_command_before_dispatch(self):
        def full(record):
            raise OSError("disk full")

        ledger = relay.Ledger(SESSION, durable=full)
        with self.assertRaises(OSError):
            ledger.dispatch(1, "add 8", None)
        self.assertEqual(ledger.records, {})


class UartSuccessor(unittest.TestCase):
    """The UART relay attaches to a gate that is already running."""

    def setUp(self):
        from tests.test_x86_relay import FakeGate
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "relay.jsonl"
        self.fake = FakeGate()
        self.fake.start()
        self.addCleanup(self.fake.port.close)
        self.addCleanup(self.fake._wire.close)
        self.first = relay.Gate(self.fake.port, durable=relay.Journal(self.path), name="r1")

    def attach(self):
        lines, damaged = relay.Journal.load(self.path)
        return relay.Gate.attach(self.fake.port, lines, damaged=damaged, durable=relay.Journal(self.path), name="r2",
                                 patience=2)

    def test_successor_continues_from_the_gate_and_the_journal(self):
        self.first.submit("set 5")
        self.first.submit("load x 2 mul")
        second = self.attach()
        self.assertEqual((second.state["next"], second.state["value"], second.state["program"]), (3, 5, "x 2 mul"))
        self.assertEqual((second.resolved, second.ledger.open()), ([], []))
        self.assertEqual(second.ledger.records[1]["reply"]["value"], 5)
        self.assertEqual(second.submit("run")["reply"]["value"], 10)

    def test_command_whose_reply_the_dead_relay_never_read_is_settled_from_the_gate(self):
        self.fake.mute = {"add 7"}
        self.first.timeout = .3
        with self.assertRaises(TimeoutError):
            self.first.submit("add 7")
        second = self.attach()
        self.assertEqual([r["outcome"] for r in second.resolved], ["committed"])
        self.assertEqual((self.fake.accepted, second.state["value"]), (["add 7"], 50))
        self.assertEqual(second.submit("add 1")["reply"]["value"], 51)
        self.assertEqual(self.fake.accepted, ["add 7", "add 1"])

    def test_half_sent_code_is_discarded_by_the_gate_and_reported_withdrawn(self):
        self.first.ledger.dispatch(1, "add 7", op.expected(self.first.state, "add 7"))
        self.fake.port.sendall(b"!2007")          # the relay died here
        second = self.attach()
        self.assertEqual([r["outcome"] for r in second.resolved], ["withdrawn"])
        self.assertEqual((self.fake.accepted, second.state["next"]), ([], 1))
        self.assertEqual(second.submit("add 7")["reply"]["value"], 50)

    def test_a_gate_that_does_not_answer_leaves_the_receipt_unknown(self):
        self.first.submit("park")
        lines, _ = relay.Journal.load(self.path)
        with self.assertRaises(TimeoutError):
            relay.Gate.attach(self.fake.port, lines, patience=.3)


# ---------------------------------------------------------------------------
# The keyboard-and-display relay on the model.

class Bench:
    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "relay.jsonl"
        self.machine = Machine()
        self.test = test

    def gate(self, name="r1"):
        lines, damaged = relay.Journal.load(self.path)
        gate = console.ScreenGate(FakeConsole(self.machine), lines, damaged=damaged,
                                  durable=relay.Journal(self.path), name=name, patience=2)
        gate.settle = 2
        return gate

    def lines(self, kind=None):
        return [line for line in relay.Journal.load(self.path)[0] if kind in (None, line["type"])]


class ScreenRelay(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.machine = self.bench.machine

    def test_held_key_is_completed_and_never_retyped(self):
        gate = self.bench.gate()
        self.machine.key("2")
        gate.refresh()
        self.assertEqual(gate.observation(), dict(session=SESSION, next=1, last="boot", state="ready", value=43,
                                                  input="2", resident="none"))
        record = gate.submit("add 16", "input")
        self.assertEqual((record["outcome"], record["reply"]["value"]), ("committed", 59))
        self.assertEqual(self.machine.keys, op.code(SESSION, 1, "add 16") + "\n")
        self.assertEqual(self.machine.keys.count("2"), op.code(SESSION, 1, "add 16").count("2"))
        self.assertEqual([line["type"] for line in self.bench.lines()], ["intent", "receipt"])
        self.assertEqual(self.bench.lines("intent")[0]["key"], "2")

    def test_refusals_happen_before_anything_is_typed_or_journaled(self):
        gate = self.bench.gate()
        self.machine.key("2")
        for text, origin in (("xor 3", "input"), ("add 16", "worker"), ("run", "input"), ("jump", "input")):
            with self.assertRaises(ValueError):
                gate.submit(text, origin)
        self.assertEqual((self.machine.keys, self.bench.lines()), ("2", []))
        self.machine.key("\b")
        with self.assertRaises(ValueError):
            gate.submit("add 16", "input")

    def test_worker_command_with_no_key_held_types_the_whole_code(self):
        gate = self.bench.gate()
        record = gate.submit("load " + world.BOOST, "worker")
        self.assertEqual((record["outcome"], gate.resident, gate.program), ("committed", "known", world.BOOST))
        self.machine.key("8")
        self.assertEqual(gate.submit("run", "input")["reply"]["value"], 43 + 160)

    def test_type_ahead_is_erased_first_key_wins_and_the_drop_is_named(self):
        gate = self.bench.gate()
        for key in "235":
            self.machine.key(key)
        gate.refresh()
        self.assertEqual(gate.tidy(), "35")
        self.assertEqual((gate.entry, gate.dropped), ("2", [("35", "type-ahead: a key was already held")]))
        self.assertEqual(gate.submit("add 16", "input")["outcome"], "committed")

    def test_key_pressed_while_the_code_is_typed_is_dropped_and_the_held_key_still_applies(self):
        gate = self.bench.gate()
        self.machine.key("2")
        count = []

        def race(char):
            count.append(char)
            if len(count) == 4:
                self.machine.on_key = None
                self.machine.key("9")
                self.machine.on_key = race

        self.machine.on_key = race
        record = gate.submit("add 16", "input")
        self.assertEqual((record["outcome"], self.machine.accepted), ("committed", ["add 16"]))
        self.assertEqual(gate.dropped[0][0], "9")

    def test_rejected_code_is_a_receipt_that_says_nothing_was_applied(self):
        gate = self.bench.gate()
        self.machine.key("2")

        def race(char):
            if char == "\n":            # after the relay checked the entry and before its Enter
                self.machine.on_key = None
                self.machine.key("9")

        self.machine.on_key = race
        record = gate.submit("add 16", "input")
        self.assertEqual((record["outcome"], self.machine.accepted, gate.state["next"]), ("rejected", [], 1))
        self.assertEqual((gate.ledger.records, len(gate.ledger.attempts)), ({}, 1))
        self.assertIn("rejected the code", gate.dropped[0][1])
        self.machine.key("2")
        self.assertEqual(gate.submit("add 16", "input")["outcome"], "committed")

    def test_void_ends_an_entry_with_no_meaning(self):
        gate = self.bench.gate()
        self.machine.key("9")
        self.assertEqual(gate.void(), "9")
        self.assertEqual((gate.state["state"], gate.entry, self.machine.accepted), ("rejected", "", []))
        with self.assertRaises(ValueError):
            gate.void()

    def next_key_right_after_enter(self, key):
        """The person presses `key` the moment the gate has consumed the relay's Enter."""
        def race(char):
            if char == "\n":
                self.machine.after_key = None
                self.machine.key(key)
        self.machine.after_key = race

    def test_a_key_pressed_before_the_relay_looks_again_does_not_hide_a_rejection(self):
        # Found on the real image: the relay waited for an empty entry it never got to see.
        gate = self.bench.gate()
        self.machine.key("9")
        self.next_key_right_after_enter("2")
        self.assertEqual(gate.void(), "9")
        self.assertEqual((gate.state["state"], gate.entry), ("rejected", "2"))
        self.assertEqual(gate.submit("add 16", "input")["outcome"], "committed")
        # The same after a whole code that the gate rejects.
        self.machine.key("2")

        def spoil(char):
            if char == "\n":
                self.machine.on_key = None
                self.machine.key("9")
        self.machine.on_key = spoil
        self.next_key_right_after_enter("3")
        record = gate.submit("add 16", "input")
        self.assertEqual((record["outcome"], gate.entry, gate.state["next"]), ("rejected", "3", 2))

    def test_a_rejection_that_cannot_be_told_from_no_rejection_is_not_claimed(self):
        gate = self.bench.gate()
        self.machine.key("9")
        self.assertEqual(gate.void(), "9")            # the display now says rejected
        self.machine.key("9")
        self.next_key_right_after_enter("9")          # the same key again, before the relay looks
        with self.assertRaises(TimeoutError):
            gate.void()                               # rejected and "9" before, rejected and "9" after
        self.assertEqual(gate.void(), "9")            # asked again, it sees the entry empty
        self.assertEqual((gate.entry, self.machine.accepted), ("", []))

    def test_display_that_shows_no_result_leaves_the_receipt_unknown(self):
        gate = self.bench.gate()
        gate.settle = .3
        self.machine.key("2")

        def swallow(char):
            if char == "\n":
                self.machine.garble = 10 ** 6
        self.machine.on_key = swallow
        with self.assertRaises(TimeoutError):
            gate.submit("add 16", "input")
        self.assertEqual(gate.ledger.records[1]["outcome"], "unknown")
        self.assertIn("gate display", gate.ledger.records[1]["missing"][0])
        self.assertEqual(self.bench.lines("receipt")[0]["outcome"], "unknown")

    # -- a successor process ------------------------------------------------

    def die_after(self, keys):
        """A relay that is killed after the gate consumed this many of its keys."""
        class Killed(Exception):
            pass

        seen = []

        def stop(char):
            seen.append(char)
            if len(seen) == keys:
                raise Killed

        gate = self.bench.gate("r1")
        self.machine.key("2")
        self.machine.after_key = stop
        with self.assertRaises(Killed):
            gate.submit("add 16", "input")
        self.machine.after_key = None
        return gate

    def test_successor_finds_a_half_typed_code_keeps_the_held_key_and_reports_withdrawn(self):
        self.die_after(4)
        self.assertEqual(len(self.machine.digits), 5)
        second = self.bench.gate("r2")
        self.assertEqual([r["outcome"] for r in second.resolved], ["withdrawn"])
        self.assertEqual((self.machine.digits, second.entry, second.observation()["input"]), ("2", "2", "2"))
        self.assertEqual(second.dropped, [])
        self.assertEqual(second.submit("add 16", "input")["outcome"], "committed")
        self.assertEqual(self.machine.accepted, ["add 16"])

    def test_successor_finds_the_whole_code_without_enter_and_does_not_assume_it_ran(self):
        self.die_after(7)
        self.assertEqual(len(self.machine.digits), 8)
        second = self.bench.gate("r2")
        self.assertEqual([r["outcome"] for r in second.resolved], ["withdrawn"])
        self.assertEqual((self.machine.accepted, self.machine.digits), ([], "2"))

    def test_successor_finds_the_command_applied_and_does_not_repeat_it(self):
        self.die_after(8)                      # Enter was consumed; the relay never read the result
        self.assertEqual(self.machine.accepted, ["add 16"])
        second = self.bench.gate("r2")
        self.assertEqual([r["outcome"] for r in second.resolved], ["committed"])
        self.assertEqual((second.state["value"], second.observation()["input"]), (59, None))
        answer = second.ledger.answer(dict(session=SESSION, receipt=1), second.state)
        self.assertIn("read back by its successor", op.check_receipt(answer, SESSION, 1)["receipt"]["missing"][0])
        self.assertEqual(self.machine.accepted, ["add 16"])

    def test_successor_reports_a_foreign_key_it_erased_with_the_unfinished_code(self):
        self.die_after(3)
        self.machine.key("7")                  # the person pressed again while nobody was attached
        second = self.bench.gate("r2")
        self.assertEqual((self.machine.digits, [keys for keys, _ in second.dropped]), ("2", ["7"]))

    def test_successor_without_the_journal_cannot_know_the_program_and_refuses_run(self):
        first = self.bench.gate("r1")
        first.submit("load " + world.BOOST, "worker")
        self.bench.path.unlink()
        second = self.bench.gate("r2")
        self.assertEqual((second.resident, second.ledger.gaps_before(second.state["next"])), ("unknown", [1]))
        self.assertNotIn("program", second.observation())
        self.machine.key("8")
        with self.assertRaises(ValueError):
            second.submit("run", "input")
        self.assertEqual(second.void(), "8")
        # A fresh load makes it known again, and VALUE was never touched.
        second.submit("load " + world.BOOST, "worker")
        self.assertEqual((second.resident, second.state["value"]), ("known", 43))

    def test_successor_with_the_journal_knows_the_program_the_display_never_showed(self):
        first = self.bench.gate("r1")
        first.submit("load " + world.BOOST, "worker")
        second = self.bench.gate("r2")
        self.assertEqual((second.resident, second.program), ("known", world.BOOST))
        self.machine.key("8")
        self.assertEqual(second.submit("run", "input")["reply"]["value"], 203)


class ServiceRig:
    """A relay thread serving the model on a loopback port."""

    def setUp(self):
        self.bench = Bench(self)
        self.machine = self.bench.machine
        self.key = os.urandom(32)
        self.stop = threading.Event()
        self.addCleanup(self.stop.set)
        self.start("r1")

    def start(self, name):
        gate = self.bench.gate(name)
        journal = relay.Journal(self.bench.path)
        listener = lan.listen(LOCAL, 0)
        self.addCleanup(listener.close)
        self.endpoint = listener.getsockname()
        stop = self.stop = threading.Event()
        self.addCleanup(stop.set)
        thread = threading.Thread(target=console.serve, args=(listener, self.key, gate, journal, stop),
                                  kwargs=dict(name=name, tick=.01, beat=.2), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)     # before the journal's directory is removed
        self.addCleanup(stop.set)
        self.thread = thread
        return gate

    def connect(self, generation=1):
        channel = lan.connect(*self.endpoint, self.key, 5)
        self.addCleanup(channel.close)
        channel.send(dict(worker=f"w{generation}", generation=generation))
        frame = channel.recv()
        self.assertEqual(frame["hello"]["policy"], console.POLICY)
        return channel, world.check_observation(frame["observation"])

    def until(self, channel, wanted):
        """Read frames until one has the wanted key."""
        while True:
            frame = channel.recv()
            if wanted in frame:
                return frame


class Service(ServiceRig, unittest.TestCase):
    """The relay's conversation with workers, on the model."""

    def test_key_is_pushed_decided_and_applied_once(self):
        channel, obs = self.connect()
        self.assertIsNone(obs["input"])
        self.machine.key("3")
        obs = self.until(channel, "observation")["observation"]
        self.assertEqual(obs["input"], "3")
        channel.send(world.decision(obs, world.step(obs["value"], None, "3")["command"]))
        frame = self.until(channel, "result")
        self.assertEqual((frame["result"]["outcome"], frame["observation"]["value"], frame["observation"]["input"]),
                         ("committed", 40, None))
        self.assertEqual(self.machine.accepted, ["xor 3"])
        channel.send(dict(session=SESSION, receipt=1))
        answer = op.check_receipt(self.until(channel, "record"), SESSION, 1)
        self.assertEqual(answer["receipt"]["acknowledgement"], "sent")

    def test_invalid_queries_and_empty_void_leave_the_relay_available(self):
        channel, obs = self.connect()
        for request in (dict(session=SESSION, receipt=True), dict(confirm=0),
                        dict(session=SESSION, next=1, input=None, void=True),
                        dict(session=SESSION, next=True, input=None, command="add 1")):
            channel.send(request)
            self.assertIn("refused", self.until(channel, "refused"))
        self.assertEqual(self.machine.accepted, [])
        self.assertEqual(self.bench.lines("intent"), [])
        channel.send(world.decision(obs, "add 8"))
        self.assertEqual(self.until(channel, "result")["result"]["outcome"], "committed")
        self.assertEqual(self.machine.accepted, ["add 8"])

    def test_stale_and_malformed_decisions_are_refused_and_change_nothing(self):
        channel, obs = self.connect()
        self.machine.key("2")
        obs = self.until(channel, "observation")["observation"]
        for bad in (dict(world.decision(obs, "add 16"), next=obs["next"] + 1),
                    dict(world.decision(obs, "add 16"), input=None),
                    dict(session=SESSION, next=1, input="2", command="add 16", extra=1),
                    dict(session=SESSION, next=1, input="2", command="xor 3"),
                    dict(session=SESSION, next=1, input="2", void=False)):
            channel.send(bad)
            self.assertIn("refused", self.until(channel, "refused"))
        self.assertEqual((self.machine.accepted, self.machine.digits), ([], "2"))
        self.assertEqual(len(self.bench.lines("refused")), 5)
        self.assertEqual(self.bench.lines("intent"), [])
        channel.send(world.decision(obs, "add 16"))
        self.assertEqual(self.until(channel, "result")["result"]["outcome"], "committed")

    def test_new_worker_replaces_the_old_one_whose_late_answer_has_no_effect(self):
        old, obs = self.connect()
        self.machine.key("2")
        held = self.until(old, "observation")["observation"]
        new, seen = self.connect(2)
        self.assertEqual(seen["input"], "2")        # the successor is told the key the machine still holds
        new.send(world.decision(seen, "add 16"))
        self.assertEqual(self.until(new, "result")["result"]["outcome"], "committed")
        with self.assertRaises((OSError, ValueError)):
            old.send(world.decision(held, "add 16"))
            old.recv()
        time.sleep(.1)
        self.assertEqual(self.machine.accepted, ["add 16"])
        events = [line["event"] for line in self.bench.lines("worker")]
        self.assertEqual(events, ["attached", "superseded", "attached"])
        # The replaced worker reconnects. Its generation is behind, so it is turned away.
        again = lan.connect(*self.endpoint, self.key, 5)
        self.addCleanup(again.close)
        again.send(dict(worker="w1", generation=1))
        self.assertEqual(again.recv()["fenced"]["generation"], 2)
        self.assertIn("Stale worker generation 1", self.bench.lines("refused")[-1]["reason"])
        self.machine.key("5")
        while self.until(new, "observation")["observation"]["input"] != "5":
            pass                                    # the newer worker still has the machine

    def test_type_ahead_and_absence_are_reported_to_the_next_worker(self):
        first, _ = self.connect()
        first.close()
        time.sleep(.2)
        for key in "25":
            self.machine.key(key)
        time.sleep(.3)
        self.assertEqual(self.machine.digits, "2")   # erased with nobody attached: the queue is one key
        channel, obs = self.connect()
        self.assertEqual(obs["input"], "2")
        gaps = self.bench.lines("gap")
        self.assertEqual((gaps[-1]["kind"], gaps[-1]["pending"]), ("worker", "2"))
        self.assertGreater(gaps[-1]["to"] - gaps[-1]["from"], .4)
        self.assertEqual([(line["keys"], line["reason"][:10]) for line in self.bench.lines("dropped")],
                         [("5", "type-ahead")])

    def test_void_decision_rejects_a_key_with_no_meaning(self):
        channel, _ = self.connect()
        self.machine.key("9")
        obs = self.until(channel, "observation")["observation"]
        channel.send(world.decision(obs))
        frame = self.until(channel, "voided")
        self.assertEqual((frame["voided"], frame["observation"]["state"]), ("9", "rejected"))
        self.assertEqual(self.bench.lines("void")[0]["keys"], "9")

    def test_worker_always_gets_an_answer_even_when_the_relay_could_not_confirm_its_void(self):
        # Found on the real image: the relay journaled its trouble and told the worker nothing,
        # so the worker waited for ever and the next key was never served.
        channel, _ = self.connect()
        self.machine.key("9")
        channel.send(world.decision(self.until(channel, "observation")["observation"]))
        self.until(channel, "voided")
        self.machine.key("9")
        obs = self.held(channel, "9")
        self.assertEqual(obs["state"], "rejected")

        def again(char):
            if char == "\n":
                self.machine.after_key = None
                self.machine.key("9")
        self.machine.after_key = again
        channel.send(world.decision(obs))
        frame = self.until(channel, "refused")
        self.assertIn("Not established", frame["refused"])
        self.assertEqual(frame["observation"]["input"], "9")
        channel.send(world.decision(frame["observation"]))
        self.assertEqual(self.until(channel, "voided")["voided"], "9")
        self.machine.key("2")
        channel.send(world.decision(self.held(channel, "2"), "add 16"))
        self.assertEqual(self.until(channel, "result")["result"]["outcome"], "committed")
        self.assertEqual(len(self.bench.lines("trouble")), 1)

    def held(self, channel, key):
        while True:
            obs = self.until(channel, "observation")["observation"]
            if obs["input"] == key:
                return obs

    def test_whole_code_typed_at_the_keyboard_is_journaled_as_not_the_relays(self):
        channel, _ = self.connect()
        with self.machine.lock:                     # faster than the relay looks: it sees only the result.
            for key in op.code(SESSION, 1, "set 7") + "\n":
                self.machine._key(key)              # physical presence admits a command without the relay
        while True:
            obs = self.until(channel, "observation")["observation"]
            if obs["next"] == 2:
                break
        self.assertEqual((obs["value"], obs["last"]), (7, "set"))
        end = time.monotonic() + 2
        while not self.bench.lines("external") and time.monotonic() < end:
            time.sleep(.01)
        self.assertEqual(self.bench.lines("external")[0]["state"]["value"], 7)
        self.assertEqual(self.bench.lines("receipt"), [])
        # The relay has no receipt for NEXT 1 and says so; it does not invent one.
        channel.send(dict(session=SESSION, receipt=1))
        self.assertEqual(self.until(channel, "record")["record"], "none")

    def test_second_relay_process_serves_the_same_world_and_reports_its_own_gap(self):
        channel, _ = self.connect()
        self.machine.key("2")
        obs = self.until(channel, "observation")["observation"]
        channel.send(world.decision(obs, "add 16"))
        self.until(channel, "result")
        self.stop.set()
        self.thread.join(2)
        time.sleep(.3)
        self.machine.key("3")                       # pressed while no relay is attached
        lines, damaged = relay.Journal.load(self.bench.path)
        self.assertFalse(damaged)
        self.start("r2")
        channel, obs = self.connect()
        self.assertEqual((obs["next"], obs["value"], obs["input"]), (2, 59, "3"))
        channel.send(dict(session=SESSION, receipt=1))
        self.assertEqual(self.until(channel, "record")["receipt"]["outcome"], "committed")
        channel.send(world.decision(obs, "xor 3"))
        self.assertEqual(self.until(channel, "result")["observation"]["value"], 56)
        self.assertEqual(self.machine.accepted, ["add 16", "xor 3"])
        self.assertEqual(sorted({line["relay"] for line in self.bench.lines("alive")}), ["r1", "r2"])


class WorkerRules(unittest.TestCase):
    def test_rules_written_as_operand_programs_agree_with_the_law(self):
        for value in list(range(40)) + [43, 999, 2**64 - 1, 2**64 - 3]:
            for resident, text in (("none", None), ("known", world.BOOST)):
                obs = dict(session=SESSION, next=1, value=value, last="boot", state="ready", resident=resident)
                for key in world.KEYS:
                    move = world.step(value, text, key)
                    command = worker.apply(worker.RULES[key], dict(obs, input=key))
                    self.assertEqual(command, move and move["command"], (value, key, resident))

    def test_a_rule_must_begin_with_its_key_and_stay_in_the_bounded_language(self):
        for key, rule in worker.RULES.items():
            self.assertEqual(worker.check_rule(key, rule), rule)
        for key, rule in (("2", worker.RULES["3"]), ("2", dict(command="add", operand="x 99")),
                          ("2", dict(command="add")), ("7", dict(command="load", program="")),
                          ("4", dict(command="fault", operand="x")), ("2", dict(command="shell")), ("2", None)):
            with self.assertRaises(ValueError):
                worker.check_rule(key, rule)
        with self.assertRaises(ValueError):       # an operand the gate cannot take is not sent
            worker.apply(dict(command="add", operand="x 70 mul"), dict(value=43))

    def test_the_stand_in_adviser_answers_one_rule_per_line(self):
        import io
        out = io.StringIO()
        obs = dict(session=SESSION, next=1, value=43, last="boot", state="ready", resident="none", input="7")
        worker.advise(0, io.StringIO(json.dumps(dict(observation=obs)) + "\n"), out)
        self.assertEqual(json.loads(out.getvalue()), dict(rule=worker.RULES["7"]))


class WorkerProcess(ServiceRig, unittest.TestCase):
    """A real worker against the relay on the model, with the adviser as a separate process."""

    def worker(self, name, generation, **options):
        import sys
        path = Path(self.bench.tmp.name) / "worker.jsonl"
        adviser = worker.Adviser([sys.executable, "-m", "harness.x86_worker", "--advise", "--delay", "0"])
        self.addCleanup(adviser.close)
        instance = worker.Worker(name, generation, path, adviser=adviser, **options)
        done = threading.Event()
        thread = threading.Thread(target=instance.run, args=(*self.endpoint, self.key, 3, done), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)     # runs after the relay below has stopped and closed its channel
        self.addCleanup(self.stop.set)
        self.addCleanup(done.set)
        return thread

    def records(self, kind=None):
        lines = relay.Journal.load(Path(self.bench.tmp.name) / "worker.jsonl")[0]
        return [line for line in lines if kind in (None, line["type"])]

    def press(self, keys):
        for key in keys:
            before = len(self.machine.keys.split("\n"))
            self.machine.key(key)
            end = time.monotonic() + 5
            while len(self.machine.keys.split("\n")) == before and time.monotonic() < end:
                time.sleep(.01)
            time.sleep(.05)

    def test_new_key_goes_to_the_adviser_once_and_a_successor_inherits_the_rule(self):
        first = self.worker("w1", 1, knows="023569")
        self.press("2378")
        self.assertEqual(self.machine.accepted, ["add 16", "xor 3", "load " + world.BOOST, "run"])
        self.assertEqual([(r["input"], r["source"]) for r in self.records("decision")],
                         [("2", "rule"), ("3", "rule"), ("7", "adviser"), ("8", "adviser")])
        self.press("7")
        self.assertEqual(self.records("decision")[-1]["source"], "rule")      # asked once, then its own
        second = self.worker("w2", 2, knows="023569")
        end = time.monotonic() + 5      # until then the first worker may still answer, and may
        while not any(line.get("generation") == 2 for line in self.bench.lines("worker")):
            self.assertLess(time.monotonic(), end, "the relay never served the second worker")
            time.sleep(.01)
        self.press("81")
        self.assertEqual([(r["worker"], r["input"], r["source"]) for r in self.records("decision")[-2:]],
                         [("w2", "8", "inherited"), ("w2", "1", "adviser")])
        self.assertEqual(self.records("start")[-1]["inherited"], ["7", "8"])
        first.join(3)
        self.assertFalse(first.is_alive())
        self.assertEqual(self.records("fenced")[0]["worker"], "w1")           # the older worker stood down
        # The journal alone reproduces every decision, and shows one that was altered.
        self.assertEqual(worker.replay(self.records()), [])
        forged = [dict(r, command="add 4") if r["type"] == "decision" and r["next"] == 1 else r
                  for r in self.records()]
        self.assertEqual([r["next"] for r in worker.replay(forged)], [1])
        self.press("6")
        second.join(3)
        self.assertEqual(self.records()[-1]["type"], "parked")

    def test_keys_with_no_meaning_are_voided_not_left_held(self):
        self.worker("w1", 1, knows="0123456789")
        self.press("98")
        self.assertEqual((self.machine.accepted, self.machine.digits, self.machine.state["state"]), ([], "", "rejected"))
        self.assertEqual([r.get("void") for r in self.records("decision")], [True, True])
        self.assertEqual([line["keys"] for line in self.bench.lines("void")], ["9", "8"])


class ClientOnModel(unittest.TestCase):
    """The independent client's own code, reading the model's screen."""

    def test_key_rejected_between_two_readings_is_recorded_as_gone_and_scored_from_that_record(self):
        # Found on the real image: the client waited thirty seconds for a change it could not see.
        from bench.x86_world_client import Client
        machine = Machine()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "client.jsonl"
        client = Client(None, log, period=.02, console=FakeConsole(machine))
        self.addCleanup(client.close)
        client.press("9")
        machine.key("\n")                           # a relay voids it; the client sees CODE REJECTED
        self.assertTrue(client.settle(5)["settled"])

        def vanish(char):                           # the next void lands before the client reads again
            machine.after_key = None
            machine.key("\n")
        machine.after_key = vanish
        started = time.monotonic()
        client.press("8")
        reply = client.settle(10)
        self.assertTrue(reply["settled"])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((reply["screen"]["state"], reply["screen"]["entry"]), ("rejected", ""))
        records = relay.Journal.load(log)[0]
        self.assertEqual([r["index"] for r in records if r["type"] == "quiet"], [1])
        seen = score.analyse(records)
        self.assertEqual([(p["key"], p["outcome"], p["unseen"]) for p in seen["presses"]],
                         [("9", "rejected", False), ("8", "rejected", True)])
        # A key that is simply held is never taken for gone.
        client.press("2")
        self.assertFalse(client.settle(1.2)["settled"])
        self.assertEqual(client.latest["entry"], "2")


class FinalReceipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.session = object.__new__(world_bench.Session)
        self.session.out = Path(tmp.name)
        self.relay = Mock()
        self.relay.poll.return_value = None
        self.session.processes = {"r2": ("relay", self.relay), "w": ("worker", Mock())}
        self.log = relay.Journal(self.session.out / "relay.jsonl")
        self.intent = dict(type="intent", session=SESSION, sequence=5)
        self.receipt = dict(self.intent, type="receipt")

    def test_wait_for_the_current_attempt_even_if_the_sequence_was_reused(self):
        self.log(self.intent)
        self.log(dict(self.receipt, outcome="withdrawn"))
        self.log(self.intent)
        self.log(dict(self.receipt, session="another"))
        self.log(dict(self.receipt, sequence=4))
        with patch.object(world_bench.time, "sleep", side_effect=lambda _: self.log(self.receipt)) as wait:
            self.assertIsNone(self.session.finish_receipt())
            wait.assert_called_once()
        with patch.object(world_bench.time, "sleep") as wait:
            self.assertIsNone(self.session.finish_receipt())
            wait.assert_not_called()

    def test_dead_or_overdue_relay_leaves_its_receipt_missing(self):
        self.assertIsNone(self.session.finish_receipt())
        self.log(self.intent)
        with patch.object(world_bench.time, "sleep") as wait:
            with patch.object(world_bench.time, "monotonic", side_effect=[10, 10, 16]):
                self.assertEqual(self.session.finish_receipt(), (SESSION, 5))
            wait.assert_called_once()
            self.relay.poll.return_value = -9
            self.assertEqual(self.session.finish_receipt(), (SESSION, 5))
            wait.assert_called_once()
        self.assertEqual(relay.Journal.load(self.log.path)[0], [self.intent])


ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/x86-world"


@unittest.skipUnless(ARCHIVE.is_dir(), "bench/results/x86-world is not in this checkout")
class Archive(unittest.TestCase):
    """The published runs, scored again here from their raw records. Nothing is booted."""

    def first(self, accel, scenario):
        return world_bench.evidence(ARCHIVE / accel / f"{accel}-{scenario}-0")

    def test_delayed_receipt_and_the_end_of_observation(self):
        study = json.loads((ARCHIVE / "receipt-delay.json").read_text())
        self.assertCountEqual([r["build"] for r in study["trials"]], ["before"] * 3 + ["after"] * 5)
        for r in study["trials"]:
            screen = r["client"]
            self.assertEqual((screen["next"], screen["value"]), (6, 61))
            self.assertLess(screen["t"], r["teardown"]["t"])
            elapsed = r["teardown"]["t"] - r["before_pause"]
            applied = r["build"] == "after"
            self.assertEqual(elapsed >= study["pause_ms"] / 1000, applied)
            self.assertEqual(r["relay"][0]["type"], "intent")
            receipts = score.receipts(r["relay"])
            if applied:
                self.assertEqual(receipts[screen["session"], 5]["reply"]["value"], screen["value"])
                self.assertEqual(r["verdict"], "pass")
            else:
                self.assertEqual(receipts, {})
                self.assertEqual(r["verdict"], "fail")
                self.assertIn("has no receipt", r["reasons"][0])

    def test_every_published_verdict_follows_from_its_raw_records(self):
        for accel in ("tcg", "kvm"):
            summary = json.loads((ARCHIVE / accel / "summary.json").read_text())
            reports, differences = world_bench.rescore(ARCHIVE / accel)
            self.assertEqual(differences, [])
            self.assertEqual(sorted((r["scenario"], r["repetition"], r["verdict"]) for r in summary["trials"]),
                             sorted((r["scenario"], r["repetition"], r["verdict"]) for r in reports))
            self.assertEqual({r["scenario"] for r in reports}, set(world_bench.SCENARIOS))

    def test_no_key_and_no_screenshot_was_published(self):
        names = {path.name for path in ARCHIVE.rglob("*") if path.is_file()}
        self.assertLessEqual({name.rsplit(".", 1)[-1] for name in names}, {"json", "jsonl", "stderr"})
        self.assertNotIn("key", names)

    def test_void_worker_alone_cannot_explain_an_archived_client_run(self):
        folders = sorted(ARCHIVE.glob("*/*-unseen-*"))
        self.assertEqual(len(folders), 10)
        for folder in folders:
            evidence = world_bench.evidence(folder)
            intact = score.unseen(evidence)
            self.assertEqual(intact["verdict"], "pass", folder)
            self.assertEqual(len(intact["measures"]["unseen_keys"]), 3)
            void = {"type": "decision", "next": 1, "source": "adviser", "void": True}
            partial = score.unseen({**evidence, "worker": [void]})
            self.assertEqual(partial["verdict"], "unknown", folder)
            self.assertEqual(partial["measures"]["unseen_keys"], [])

    def test_real_records_with_evidence_removed_score_unknown(self):
        for accel in ("tcg", "kvm"):
            for scenario, part in (("healthy", "client"), ("healthy", "events"), ("unseen", "worker"),
                                   ("worker", "events"), ("worker", "worker"), ("relay", "relay"),
                                   ("both", "relay"), ("disconnect-worker", "relay"), ("disconnect-both", "events")):
                records = dict(self.first(accel, scenario), **{part: None})
                term = world_bench.SCENARIOS[scenario][1]
                self.assertEqual(score.score(records, term)["verdict"], "unknown", (accel, scenario, part))

    def test_real_records_altered_in_one_place_fail(self):
        def wrong_value(records):
            screens = [r for r in records["client"] if r["type"] == "screen"]
            first = next(b for a, b in zip(screens, screens[1:]) if b["next"] == a["next"] + 1)
            return dict(records, client=[dict(r, value=r["value"] + 4) if r is first else r
                                         for r in records["client"]])

        def false_receipt(records):
            last = [r for r in records["relay"] if r["type"] == "receipt" and r["outcome"] == "committed"][-1]
            return dict(records, relay=[dict(r, outcome="withdrawn", reply=None) if r is last else r
                                        for r in records["relay"]])

        def silent_gap(records):
            return dict(records, relay=[dict(r, gap=None) if r["type"] == "attach" else r
                                        for r in records["relay"] if r["type"] != "gap"])

        def silent_drop(records):
            return dict(records, relay=[r for r in records["relay"] if r["type"] != "dropped"])

        for accel in ("tcg", "kvm"):
            for scenario, change in (("healthy", wrong_value), ("unseen", wrong_value), ("worker", wrong_value),
                                     ("relay", false_receipt), ("both", false_receipt),
                                     ("disconnect-worker", silent_gap), ("disconnect-relay", silent_gap),
                                     ("disconnect-both", silent_drop)):
                term = world_bench.SCENARIOS[scenario][1]
                records = self.first(accel, scenario)
                self.assertEqual(score.score(records, term)["verdict"], "pass", (accel, scenario))
                self.assertEqual(score.score(change(records), term)["verdict"], "fail", (accel, scenario))


if __name__ == "__main__":
    unittest.main()
