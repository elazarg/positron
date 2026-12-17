"""Check the host scene against the resident's keyboard, pointer and display layout."""

import json
import struct
import unittest
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from unittest.mock import Mock

from harness.cockpit import render, scene


class MapTests(unittest.TestCase):
    def setUp(self):
        self.previous = json.loads(
            Path("bench/results/x86-touch/physical10.json").read_text()
        )["state"]
        self.state = dict(self.previous, generation=11)

    def test_generation_ten_wire_image_is_unchanged(self):
        header, raw = render.template(self.previous)
        self.assertEqual(
            sha256(header + raw).hexdigest(),
            "bbcdedaeae3b0c56d682307224c124813ec04f5ae8427484227d4d656f2b8ecc",
        )

    def test_shortcuts_and_names_match_native_hit_areas(self):
        c = Mock(spec=render.Canvas)
        scene.draw(c, self.state)
        names = (
            "BLUETOOTH",
            "PROCESSOR",
            "USB HOST",
            "KEYBOARD",
            "DISPLAY",
            "WI-FI",
            "I2C HOST",
            "TOUCHPAD",
        )
        labels = {call.args[:2]: call.args[2] for call in c.text.call_args_list}
        for i, name in enumerate(names):
            x, y = (23 if i < 4 else 487), 108 + 51 * (i % 4)
            c.rect.assert_any_call(x, y, 133, 44, scene.BORDER)
            self.assertEqual(labels[x + 6, y + 8], str(i + 1))
            self.assertEqual(labels[x + 17, y + 8], name)

    def test_witness_and_local_trace_space_are_preserved(self):
        c = Mock(spec=render.Canvas)
        scene.draw(c, self.state)
        c.text.assert_any_call(29, 68, "PREDATOR", scene.TEXT, 2)
        c.text.assert_any_call(39, 346, "ACTIVE", scene.SUB)
        c.text.assert_any_call(29, 396, "EVENT LOG", scene.TEXT, 2)
        c.text.assert_any_call(493, 387, "LOCAL TRACE", scene.SUB)
        c.rect.assert_any_call(446, 399, 160, 92, scene.PANEL)
        for call in c.text.call_args_list:
            x, y, text, _, *scale = call.args
            k = scale[0] if scale else 1
            # Both the plot and the counters below it belong to the resident.
            if y < 503 and y + 7 * k > 399:
                self.assertTrue(x >= 606 or x + len(text) * 6 * k <= 446, text)

    def test_focus_and_private_fields_do_not_change_any_packet(self):
        annotated = dict(
            self.state,
            focus="cpu",
            session="PRIVATE",
            typed="PRIVATE",
            hardware=[dict(node, raw="PRIVATE") for node in self.state["hardware"]],
        )
        self.assertEqual(render.template(annotated), render.template(self.state))

    def test_maximum_public_fields_fit_scene_and_header(self):
        maximum = dict(
            self.state,
            generation=0xFFFFFFFF,
            tables=0xFFFFFFFF,
            now="N" * 88,
            next="X" * 88,
            detail="D" * 44,
            operator="O" * 14,
            link="L" * 17,
            transport="T" * 17,
            model="M" * 30,
            target="P" * 19,
            hardware=[
                dict(node, name="H" * 18, detail="D" * 40)
                for node in self.state["hardware"]
            ],
            beliefs=[{"state": "fault", "title": "T" * 44, "detail": "D" * 44}] * 3,
            events=[{"text": "E" * 52, "at": 0}] * 4,
        )
        canvas = render.Canvas()
        recorder = Mock(wraps=canvas)
        scene.draw(recorder, maximum)
        recorder.text.assert_any_call(281, 21, "DASHBOARD", scene.TEXT)
        recorder.text.assert_any_call(
            351, 21, "1-8 PIN  0 CLEAR  TAB VIEW  ESC PAD", scene.CYAN
        )
        # The shortcuts must fit even with a full-length operator label.
        spans = sorted(
            (x, x + len(s) * 6 * (scale[0] if scale else 1))
            for (x, y, s, _, *scale), _ in recorder.text.call_args_list
            if y < 40
        )
        for (_, end), (start, _) in pairwise(spans):
            self.assertLess(end, start)
        header, raw = render.template(maximum)
        commands = b"".join(canvas.commands)
        self.assertEqual(
            struct.unpack("<HHH", header),
            (len(commands), len(canvas.commands), len(raw)),
        )
        self.assertLessEqual(len(raw), 5504)
        chunks = list(render.blocks(raw))
        self.assertTrue(all(0 < len(chunk) <= 128 for chunk in chunks))
        self.assertEqual(b"".join(chunks), raw)
