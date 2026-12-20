"""Keyboard qualification against a screen-and-keyboard double, and on the real image."""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

from bench import x86_link, x86_writes
from harness import x86_boot, x86_operator as op, x86_program as program
from tools import build_x86

SESSION = "5eed1234"
FONT = {symbol: rows for rows, symbol in x86_boot.GLYPHS.items()}
STATUS = {state: text for text, state in x86_link.STATUS.items()}
FIELDS = ("wr_operations", "wr_bytes", "failed_wr_operations", "invalid_wr_operations",
          "unmap_operations", "failed_unmap_operations", "invalid_unmap_operations")


def render(state, *, exit_line=None, prompt=True, status=True, entry=""):
    """Draw the fields of the gate's operator screen that the bench reads, at 640 by 480."""
    pixels = bytearray(640*480*3)

    def text(x, y, size, color, string):
        for i, char in enumerate(string):
            for r, row in enumerate(FONT.get(char, (0,)*7)):
                for c in range(5):
                    if row & (16 >> c):
                        offset = 3 * ((y+size*r+32)*640 + x+size*(6*i+c)+16)
                        pixels[offset:offset+3] = bytes.fromhex(color)

    parked = state["state"] == "parked" or state["next"] == 10000
    text(0, 72, 4, "eff7ff", state["session"].upper())
    number = str(state["next"])
    text(608 - len(number)*24 + 4, 72, 4, "60e6ad", number)
    text(0, 158, 3, "eff7ff", f"{state['value']:016X}")
    if status:
        red = state["state"] in ("rejected", "divide-error", "invalid-opcode")
        text(394, 132, 2, "ff836e" if red else "60e6ad", STATUS[state["state"]])
        text(502, 158, 3, "61ddeb", state["last"].upper())
    if parked if exit_line is None else exit_line:
        text(0, 226, 3, "60e6ad", "POWER OFF TO EXIT")
    elif len(entry) > 8:
        for i, digit in enumerate(entry):
            row, column = divmod(i, 16)
            text(column*12 + column//4*10, 210 + row*16, 2, "eff7ff", digit)
    elif prompt:
        text(0, 210, 2, "91aabf", "RETRY CODE" if state["state"] == "rejected" else "OPERATOR CODE")
    return b"P6\n640 480\n255\n" + bytes(pixels)


def decode(state, digits):
    """The command a typed code stands for in this state, or None when the gate would reject it."""
    if len(digits) < 8 or not digits.isdecimal() or state["state"] == "parked":
        return None
    kind, operand = divmod(int(digits[:4]), 1000)
    try:
        text = {1: f"set {operand}", 2: f"add {operand}", 3: f"xor {operand}", 4: "fault",
                5: "spin", 6: "park", 8: "run"}.get(kind) or "load " + program.decode(digits[4:-4])
        op.expected(state, text)
        return text if op.code(state["session"], state["next"], text) == digits else None
    except ValueError:
        return None


class Double:
    """A QMP monitor in front of a model gate: keys go in, screen dumps and disk counters come out.

    `substitute` runs a different command than the one typed. The other
    switches each break one promise the qualification is meant to check.
    """

    def __init__(self, work, *, substitute=None, display=None, xor_adds=False, accept_stale=False, alive_after_park=False,
                 reject_adds=0, blank=False, no_status=False, no_exit_line=False, writes=0, devices=("stick", "internal")):
        self.work = Path(work)
        (self.work/"vars.fd").write_bytes(b"variables")
        self.state = dict(session=SESSION, next=1, last="boot", state="ready", value=43)
        self.substitute = substitute or {}
        self.display, self.xor_adds = display, xor_adds
        self.accept_stale, self.alive_after_park, self.reject_adds = accept_stale, alive_after_park, reject_adds
        self.blank, self.no_status, self.no_exit_line = blank, no_status, no_exit_line
        self.typed, self.executed, self.keys, self.stopped = "", [], 0, False
        self.stats = [dict(device=name, stats=dict({field: 0 for field in FIELDS}, rd_bytes=4096))
                      for name in devices]
        if writes:
            self.stats[-1]["stats"].update(wr_operations=writes, wr_bytes=512*writes)

    def execute(self, command, **args):
        if command == "screendump":
            entry = self.typed
            if self.display is not None and len(entry) > 8:
                entry = op.code(SESSION, self.state["next"], self.display) if self.display else entry[:-1]
            frame = b"P6\n640 480\n255\n" + bytes(640*480*3) if self.blank else render(
                self.state, status=not self.no_status, exit_line=False if self.no_exit_line else None, entry=entry)
            (self.work/args["filename"]).write_bytes(frame)
        elif command == "send-key":
            self.key(args["keys"][0]["data"])
        elif command == "query-blockstats":
            return self.stats
        elif command == "stop":
            self.stopped = True
        else:
            raise AssertionError(f"Unexpected monitor command {command}")

    def key(self, name):
        self.keys += 1
        if self.state["state"] == "parked" and not self.alive_after_park:
            return
        if name != "ret":
            self.typed += name
            return
        digits, self.typed = self.typed, ""
        model = dict(self.state, state="returned") if self.state["state"] == "parked" else self.state
        text = decode(model, digits)
        if text is None and self.accept_stale and len(digits) == 8 and digits[0] in "123":
            text = f"{('set', 'add', 'xor')[int(digits[0])-1]} {int(digits[1:4])}"
        if text is None:
            self.state = dict(self.state, state="rejected", value=self.state["value"] + self.reject_adds)
            return
        self.executed.append(text)
        self.state = op.expected(model, self.substitute.get(text, text))
        if self.xor_adds and text == "xor 1":
            self.state["value"] = model["value"] + 1
        if self.alive_after_park and text == "park":
            self.state = dict(self.state, state="parked")


# The double from the review: arithmetic that keeps VALUE stands in for each of the three.
ARITHMETIC = {"fault": "add 0", "spin": "xor 0", "park": "add 0"}


class Qualification(unittest.TestCase):
    def test_linux_qemu_tracks_parent(self):
        args = ["qemu-system-x86_64", "-nodefaults"]
        with patch.object(x86_writes.sys, "platform", "linux"):
            python, helper, pid, *command = x86_writes._with_parent(args)
        self.assertEqual(python, x86_writes.sys.executable)
        self.assertTrue(Path(helper).is_file())
        self.assertTrue(helper.endswith("/harness/rig/with_parent.py"))
        self.assertEqual((pid, command), (str(os.getpid()), args))
        with patch.object(x86_writes.sys, "platform", "darwin"):
            self.assertEqual(x86_writes._with_parent(args), args)

    def run_double(self, **faults):
        work = self.enterContext(tempfile.TemporaryDirectory())
        double = Double(work, **faults)
        behaviour, storage = x86_writes.commands(Path(work), double, pause=0, boot=.3, patience=.3, settle=.05)
        return double, behaviour, storage

    def test_control_honest_gate_passes_both_results(self):
        double, behaviour, storage = self.run_double()
        self.assertEqual((behaviour["passed"], behaviour["failure"]), (True, None))
        self.assertEqual((storage["passed"], storage["failure"]), (True, None))
        self.assertEqual(double.executed, list(x86_writes.ACTIONS))
        self.assertTrue(double.stopped)
        kinds = [step["check"] for step in behaviour["steps"]]
        self.assertEqual(kinds[0], "boot")
        self.assertEqual(kinds.count("command"), len(x86_writes.ACTIONS))
        entries = [s["observed"]["entry"] for s in behaviour["steps"] if s["check"] == "entry"]
        self.assertEqual(entries, ["x dup mul 3 add", "x 8 lt x 1 add x if"])
        self.assertNotIn(SESSION, str(behaviour))
        self.assertEqual(kinds.count("rejection"), 2)
        self.assertEqual(kinds[-1], "terminal")
        self.assertTrue(all(step["passed"] and step["observed"] == step["expected"] for step in behaviour["steps"]))
        shown = {(step["observed"]["last"], step["observed"]["state"]) for step in behaviour["steps"]}
        self.assertLessEqual({("fault", "fault"), ("spin", "preempted"), ("park", "parked"),
                              ("boot", "rejected"), ("load", "loaded"), ("run", "returned")}, shown)

    def test_december_20_keyboard_recordings(self):
        runs = Path(__file__).resolve().parents[1] / "bench/results/x86-link/keyboard-e1018d1"
        _, expected, _ = self.run_double()
        self.assertEqual(len(expected["steps"]), 26)
        for accel in ("kvm", "tcg"):
            with self.subTest(accel=accel):
                report = json.loads((runs / f"{accel}.json").read_text())
                self.assertEqual(report["accel"], accel)
                self.assertFalse(report["radio_files"])
                self.assertEqual(x86_writes.verdict(report), [])
                self.assertEqual(report["behaviour"], expected)
                disks = report["storage"]
                self.assertEqual(set(disks["before"]), {"usb.img", "internal.img"})
                self.assertEqual(disks["before"], disks["after"])
                for name in ("ready", "parked"):
                    point = disks[name]
                    self.assertEqual(set(point["writes"]), {"stick", "internal"})
                    self.assertEqual(set(point["reads"]), {"stick", "internal"})
                    for counts in point["writes"].values():
                        self.assertEqual(counts, dict.fromkeys(FIELDS, 0))
                self.assertTrue(x86_writes.storage(disks["ready"], disks["parked"])["passed"])

    def test_value_preserving_arithmetic_in_place_of_fault_spin_and_park_fails(self):
        double, behaviour, storage = self.run_double(substitute=ARITHMETIC)
        self.assertFalse(behaviour["passed"])
        self.assertIn("fault", behaviour["failure"])
        failed = behaviour["steps"][-1]
        self.assertEqual((failed["command"], failed["passed"]), ("fault", False))
        # Session, NEXT and VALUE are exactly what the earlier check accepted.
        self.assertTrue(failed["same_session"])
        for field in ("next", "value"):
            self.assertEqual(failed["observed"][field], failed["expected"][field])
        self.assertEqual((failed["expected"]["last"], failed["expected"]["state"]), ("fault", "fault"))
        self.assertEqual((failed["observed"]["last"], failed["observed"]["state"]), ("add", "returned"))
        # The disk result is still measured and still reported on its own.
        self.assertTrue(storage["passed"])
        for one in ("fault", "spin", "park"):
            with self.subTest(only=one):
                _, behaviour, _ = self.run_double(substitute={one: ARITHMETIC[one]})
                self.assertFalse(behaviour["passed"])
                self.assertEqual(behaviour["steps"][-1]["command"], one)

    def test_same_kind_with_a_wrong_value_still_fails(self):
        _, behaviour, _ = self.run_double(substitute={"add 1": "add 2"})
        self.assertFalse(behaviour["passed"])
        self.assertEqual(behaviour["steps"][-1]["command"], "add 1")

    def test_mismatched_or_truncated_program_refuses_to_submit(self):
        for display in ("load x 3 add", ""):
            with self.subTest(display=display):
                double, behaviour, storage = self.run_double(display=display)
                self.assertFalse(behaviour["passed"])
                self.assertTrue(storage["passed"])
                self.assertEqual(double.executed, [])
                entry = behaviour["steps"][-1]
                self.assertEqual(entry["check"], "entry")
                if display:
                    self.assertEqual(entry["observed"]["entry"], "x 3 add")
                else:
                    self.assertIsNone(entry["observed"])

    def test_different_threshold_after_correct_entry_fails_at_boundary(self):
        for threshold in (7, 9, 13):
            with self.subTest(threshold=threshold):
                changed = {"load x 8 lt x 1 add x if": f"load x {threshold} lt x 1 add x if"}
                double, behaviour, _ = self.run_double(substitute=changed)
                self.assertFalse(behaviour["passed"])
                self.assertEqual(double.executed[-2:], ["set 7" if threshold == 7 else "set 8", "run"])
                self.assertEqual(behaviour["steps"][-1]["expected"]["value"], 8)

    def test_xor_which_claims_xor_but_adds_fails_on_an_odd_number(self):
        double, behaviour, _ = self.run_double(xor_adds=True)
        self.assertFalse(behaviour["passed"])
        self.assertEqual(double.executed[-2:], ["xor 1", "xor 1"])
        self.assertEqual(behaviour["steps"][-1]["observed"]["value"], 102)
        self.assertEqual(behaviour["steps"][-1]["expected"]["value"], 100)

    def test_invalid_code_must_be_rejected_and_change_nothing(self):
        double, behaviour, _ = self.run_double(accept_stale=True)
        self.assertFalse(behaviour["passed"])
        self.assertEqual((behaviour["steps"][-1]["check"], behaviour["steps"][-1]["passed"]), ("rejection", False))
        self.assertIn("rejected", behaviour["failure"])
        _, behaviour, _ = self.run_double(reject_adds=1)
        self.assertFalse(behaviour["passed"])
        self.assertEqual(behaviour["steps"][-1]["check"], "rejection")
        self.assertEqual(behaviour["steps"][-1]["observed"]["state"], "rejected")
        self.assertEqual(behaviour["steps"][-1]["observed"]["value"], 44)

    def test_parked_gate_must_ignore_further_input(self):
        double, behaviour, _ = self.run_double(alive_after_park=True)
        self.assertFalse(behaviour["passed"])
        self.assertEqual((behaviour["steps"][-1]["check"], behaviour["steps"][-1]["passed"]), ("terminal", False))
        self.assertEqual(double.executed[-2:], ["park", "add 1"])
        _, behaviour, _ = self.run_double(no_exit_line=True)
        self.assertFalse(behaviour["passed"])
        self.assertEqual(behaviour["steps"][-1]["command"], "park")

    def test_unreadable_screen_is_missing_evidence_not_success(self):
        double, behaviour, storage = self.run_double(blank=True)
        self.assertFalse(behaviour["passed"])
        self.assertIn("No readable screen", behaviour["failure"])
        self.assertEqual((behaviour["steps"], double.executed), ([], []))
        # No command ran, yet the disks were still measured: two separate answers.
        self.assertTrue(storage["passed"])
        _, behaviour, _ = self.run_double(no_status=True)
        self.assertFalse(behaviour["passed"])
        self.assertIn("No readable screen", behaviour["failure"])

    def test_disk_activity_fails_storage_and_leaves_behaviour_standing(self):
        _, behaviour, storage = self.run_double(writes=1)
        self.assertTrue(behaviour["passed"])
        self.assertFalse(storage["passed"])
        self.assertIn("internal", storage["failure"])
        self.assertEqual(storage["parked"]["writes"]["internal"]["wr_operations"], 1)

    def test_missing_disk_counters_fail_storage(self):
        _, behaviour, storage = self.run_double(devices=("stick",))
        self.assertTrue(behaviour["passed"])
        self.assertFalse(storage["passed"])
        self.assertIn("No counters", storage["failure"])
        self.assertIsNone(storage["ready"])

    def test_verdict_needs_both_results(self):
        good, bad = dict(passed=True, failure=None), dict(passed=False, failure="x")
        self.assertEqual(x86_writes.verdict(dict(behaviour=good, storage=good)), [])
        self.assertEqual(len(x86_writes.verdict(dict(behaviour=bad, storage=good))), 1)
        self.assertEqual(len(x86_writes.verdict(dict(behaviour=good, storage=bad))), 1)
        self.assertEqual(len(x86_writes.verdict(dict(behaviour=bad, storage=bad))), 2)
        self.assertEqual(len(x86_writes.verdict(dict(behaviour=good))), 1)


class ScreenReader(unittest.TestCase):
    def test_python_font_is_the_gate_font(self):
        source = (build_x86.SOURCE/"draw.h").read_text()
        table = source[source.index("static const u8 font"):source.index("};", source.index("static const u8 font"))]
        # x86-link only compiles the shared part of the table.
        table, marker, extra = table.partition("#ifdef BLE_BOOT")
        self.assertTrue(marker)
        font = {char: tuple(map(int, rows.split(","))) for char, rows in re.findall(r"\['(.)'\] = \{([0-9,]+)\}", table)}
        self.assertEqual(len(font), 38)
        self.assertEqual(font, FONT)
        self.assertEqual(len(x86_boot.GLYPHS), 38)
        glyphs = re.findall(r"\[('(\\.|.)')\] = \{([0-9,]+)\}", extra)
        for literal, _, rows in glyphs:
            char = ast.literal_eval(literal)
            self.assertNotIn(char, font)
            font[char] = tuple(map(int, rows.split(",")))
        self.assertEqual(set(font), {chr(i) for i in range(33, 127)})
        for rows in font.values():
            self.assertEqual(len(rows), 7)
            self.assertTrue(any(rows) and all(0 <= row < 32 for row in rows))

    def test_every_status_and_operation_round_trips(self):
        states = [dict(session="0a1b2c3d", next=n, value=v, last=last, state=state)
                  for n, v, last, state in ((1, 43, "boot", "ready"), (2, 2**64-1, "set", "returned"),
                                            (10, 0, "add", "returned"), (999, 7, "xor", "rejected"),
                                            (9999, 51, "fault", "fault"), (4, 51, "spin", "preempted"),
                                            (5, 51, "load", "loaded"), (6, 2601, "run", "returned"),
                                            (7, 2601, "run", "divide-error"), (8, 2601, "run", "invalid-opcode"),
                                            (10000, 2601, "run", "invalid-opcode"),
                                            (10000, 2601, "park", "parked"))]
        self.assertEqual({s["state"] for s in states}, set(op.STATES))
        self.assertEqual({s["last"] for s in states}, set(op.OPS))
        for state in states:
            with self.subTest(state=state):
                screen = x86_link.read_screen(render(state))
                self.assertEqual(screen, x86_link.shown(state))
                self.assertEqual(x86_link.read_display(render(state)), (state["session"], state["next"], state["value"]))

    def test_screens_that_do_not_say_what_was_done_are_refused(self):
        state = dict(session=SESSION, next=3, value=51, last="fault", state="fault")
        for frame in (render(state, status=False), render(state)[:-1], b"P6\n1 1\n255\n\0\0\0",
                      render(dict(state, state="rejected")).replace(bytes.fromhex("ff836e"), bytes.fromhex("60e6ad")),
                      render(state).replace(bytes.fromhex("61ddeb"), bytes.fromhex("60e6ad"))):
            with self.assertRaises(ValueError):
                x86_link.read_screen(frame)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(shutil.which("qemu-system-x86_64") and
                     all((x86_boot.OVMF / f"OVMF_{n}_4M.fd").is_file() for n in ("CODE", "VARS")) and
                     (build_x86.OUTPUT / "link/manifest.json").is_file() and
                     (build_x86.OUTPUT / "manifest.json").is_file(), "Build x86-uefi and x86-link and install OVMF")
class Live(unittest.TestCase):
    def test_real_image_passes_behaviour_and_storage(self):
        report = x86_writes.trial("tcg")
        self.assertEqual(x86_writes.verdict(report), [], report["behaviour"]["failure"] or report["storage"]["failure"])
        steps = report["behaviour"]["steps"]
        self.assertEqual([s["check"] for s in steps].count("command"), len(x86_writes.ACTIONS))
        self.assertEqual(steps[-1]["check"], "terminal")


if __name__ == "__main__":
    unittest.main()
